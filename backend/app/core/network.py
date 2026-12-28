"""Network & WSL proxy manager eliminating dead localhost proxy inheritance."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import struct
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse, urlunparse

import httpx
from pydantic import BaseModel, field_validator

NetworkMode = Literal["direct", "system_env", "custom"]

PROXY_ENV_KEYS: tuple[str, ...] = (
    "http_proxy",
    "https_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "all_proxy",
    "ALL_PROXY",
    "no_proxy",
    "NO_PROXY",
)

_LOCAL_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}
_ALLOWED_PROXY_SCHEMES = {"http", "https", "socks5", "socks5h"}


class NetworkConfig(BaseModel):
    """Persisted outbound network & proxy policy for CLIs and HTTP providers."""

    mode: NetworkMode = "direct"
    custom_proxy_url: str | None = None

    @field_validator("custom_proxy_url", mode="before")
    @classmethod
    def _normalize_proxy_url(cls, value: Any) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip()
        if not cleaned:
            return None
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in _ALLOWED_PROXY_SCHEMES or not parsed.hostname:
            raise ValueError(
                "Proxy URL must start with http://, https://, or socks5:// and include a host."
            )
        return cleaned


class NetworkDiagnostics(BaseModel):
    """Live outbound network diagnostics and actionable WSL proxy recommendations."""

    config: NetworkConfig
    windows_host_ip: str | None = None
    detected_env_proxy: str | None = None
    env_proxy_is_localhost: bool = False
    suggested_windows_proxy: str | None = None
    direct_google_ok: bool = False
    direct_github_ok: bool = False
    active_mode_ok: bool = False
    warning: str | None = None


def detect_windows_host_ip() -> str | None:
    """Detect the WSL2 Windows host gateway IP from `/proc/net/route`."""
    route_file = Path("/proc/net/route")
    if not route_file.exists():
        return None
    try:
        lines = route_file.read_text(encoding="utf-8").splitlines()[1:]
        for line in lines:
            parts = line.split()
            if len(parts) < 4:
                continue
            destination, gateway_hex, flags_hex = parts[1], parts[2], parts[3]
            flags = int(flags_hex, 16)
            if destination == "00000000" and (flags & 0x2):
                gateway_int = int(gateway_hex, 16)
                ip_bytes = struct.pack("<L", gateway_int)
                return socket.inet_ntoa(ip_bytes)
    except Exception:
        return None
    return None


def detect_env_proxy(env: Mapping[str, str] | None = None) -> tuple[str | None, bool]:
    """Return `(proxy_url, is_localhost)` for the first proxy variable found in env."""
    source = env if env is not None else os.environ
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        raw = source.get(key)
        if raw and raw.strip():
            proxy_url = raw.strip()
            parsed = urlparse(proxy_url if "://" in proxy_url else f"http://{proxy_url}")
            host = (parsed.hostname or "").lower()
            return proxy_url, host in _LOCAL_HOSTNAMES
    return None, False


def build_suggested_windows_proxy(
    detected_proxy: str | None,
    windows_host_ip: str | None,
) -> str | None:
    """Rewrite a WSL localhost proxy (`127.0.0.1:<port>`) to the Windows host IP."""
    if not detected_proxy or not windows_host_ip:
        return None
    parsed = urlparse(detected_proxy if "://" in detected_proxy else f"http://{detected_proxy}")
    host = (parsed.hostname or "").lower()
    if host not in _LOCAL_HOSTNAMES or not parsed.port:
        return None
    scheme = parsed.scheme or "http"
    return urlunparse((scheme, f"{windows_host_ip}:{parsed.port}", "", "", "", ""))


def apply_network_env(
    env: dict[str, str],
    net_cfg: NetworkConfig,
    host_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Apply the configured proxy policy cleanly to a subprocess environment dict."""
    if net_cfg.mode == "direct":
        for key in PROXY_ENV_KEYS:
            env.pop(key, None)
        return env

    if net_cfg.mode == "custom" and net_cfg.custom_proxy_url:
        for key in PROXY_ENV_KEYS:
            env.pop(key, None)
        proxy = net_cfg.custom_proxy_url
        env["HTTP_PROXY"] = proxy
        env["HTTPS_PROXY"] = proxy
        env["http_proxy"] = proxy
        env["https_proxy"] = proxy
        env["NO_PROXY"] = "localhost,127.0.0.1"
        env["no_proxy"] = "localhost,127.0.0.1"
        return env

    # `system_env` mode preserves proxy variables from host_env / os.environ.
    source = host_env if host_env is not None else os.environ
    for key in PROXY_ENV_KEYS:
        val = source.get(key)
        if val is not None:
            env[key] = str(val)
    return env


def get_httpx_proxy(net_cfg: NetworkConfig) -> str | None:
    """Return explicit proxy URL for `httpx.AsyncClient`, or None."""
    if net_cfg.mode == "custom" and net_cfg.custom_proxy_url:
        return net_cfg.custom_proxy_url
    return None


def get_httpx_client_kwargs(net_cfg: NetworkConfig) -> dict[str, Any]:
    """Build `httpx.AsyncClient` kwargs enforcing the active NetworkConfig."""
    if net_cfg.mode == "direct":
        return {"trust_env": False}
    if net_cfg.mode == "custom" and net_cfg.custom_proxy_url:
        return {"trust_env": False, "proxy": net_cfg.custom_proxy_url}
    return {"trust_env": True}


async def _probe_url(
    url: str,
    client_kwargs: dict[str, Any],
    timeout: float = 3.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bool:
    try:
        kwargs = dict(client_kwargs)
        if transport is not None:
            kwargs.pop("proxy", None)
            kwargs["transport"] = transport
        async with httpx.AsyncClient(timeout=timeout, **kwargs) as client:
            resp = await client.get(url)
            # Any HTTP response (even 404 on oauth2 root) proves TLS + TCP reachability.
            return resp.status_code < 600
    except Exception:
        return False


async def detect_network_diagnostics(
    net_cfg: NetworkConfig,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    env: Mapping[str, str] | None = None,
) -> NetworkDiagnostics:
    """Run fast 3s diagnostics for Google/GitHub reachability and WSL proxy traps."""
    windows_host_ip = detect_windows_host_ip()
    detected_proxy, is_local = detect_env_proxy(env)
    suggested_proxy = build_suggested_windows_proxy(detected_proxy, windows_host_ip)

    direct_kwargs = {"trust_env": False}
    active_kwargs = get_httpx_client_kwargs(net_cfg)

    direct_google, direct_github = await asyncio.gather(
        _probe_url("https://oauth2.googleapis.com", direct_kwargs, transport=transport),
        _probe_url("https://api.github.com", direct_kwargs, transport=transport),
    )

    if net_cfg.mode == "direct":
        active_ok = direct_google or direct_github
    else:
        active_google, active_github = await asyncio.gather(
            _probe_url("https://oauth2.googleapis.com", active_kwargs, transport=transport),
            _probe_url("https://api.github.com", active_kwargs, transport=transport),
        )
        active_ok = active_google or active_github

    warning: str | None = None
    if net_cfg.mode == "system_env" and is_local and not active_ok:
        warning = (
            f"Host proxy '{detected_proxy}' points to localhost inside WSL2 and failed to connect."
            + (f" Try switching to Direct or '{suggested_proxy}'." if suggested_proxy else "")
        )
    elif net_cfg.mode == "custom" and not active_ok:
        warning = (
            f"Custom proxy '{net_cfg.custom_proxy_url}' could not reach Google or GitHub."
        )
    elif net_cfg.mode == "direct" and is_local:
        warning = (
            f"Ignored host localhost proxy '{detected_proxy}' (Direct mode is active)."
        )

    return NetworkDiagnostics(
        config=net_cfg,
        windows_host_ip=windows_host_ip,
        detected_env_proxy=detected_proxy,
        env_proxy_is_localhost=is_local,
        suggested_windows_proxy=suggested_proxy,
        direct_google_ok=direct_google,
        direct_github_ok=direct_github,
        active_mode_ok=active_ok,
        warning=warning,
    )


class NetworkManager:
    """In-memory + JSON-persisted manager for the active NetworkConfig."""

    def __init__(self, settings_file: Path) -> None:
        self._settings_file = settings_file
        self._config = self._load()

    def _load(self) -> NetworkConfig:
        if not self._settings_file.exists():
            return NetworkConfig(mode="direct")
        try:
            raw = json.loads(self._settings_file.read_text(encoding="utf-8"))
            return NetworkConfig.model_validate(raw)
        except Exception:
            return NetworkConfig(mode="direct")

    def get_config(self) -> NetworkConfig:
        return self._config.model_copy()

    def update(self, mode: NetworkMode, custom_proxy_url: str | None = None) -> NetworkConfig:
        if mode == "custom" and not (custom_proxy_url and custom_proxy_url.strip()):
            raise ValueError("custom_proxy_url is required when mode is 'custom'.")
        new_cfg = NetworkConfig(mode=mode, custom_proxy_url=custom_proxy_url)
        self._settings_file.parent.mkdir(parents=True, exist_ok=True)
        self._settings_file.write_text(
            json.dumps(new_cfg.model_dump(), indent=2) + "\n",
            encoding="utf-8",
        )
        self._config = new_cfg
        return new_cfg.model_copy()
