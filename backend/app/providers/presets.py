"""Service presets, per-identity isolated environment builder, and CLI Doctor helpers."""

from __future__ import annotations

import os
import re
import shutil
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.core.network import NetworkConfig, apply_network_env
from app.db.models import ProviderType

ServiceName = Literal["antigravity", "codex", "copilot"]

_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_SINGLE_RE = re.compile(r"\x1b[@-Z\\-_]")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9]+")

# Safe host variables inherited into isolated identity environments.
# Host API keys, tokens, and DBUS_SESSION_BUS_ADDRESS are intentionally omitted so
# accounts never leak credentials or collide inside a shared OS keyring.
_SAFE_HOST_ENV_KEYS = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "USER",
    "LOGNAME",
    "TZ",
    "TMPDIR",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
)

_PROFILE_SUBDIRS = ("home", "config", "data", "cache", "codex", "copilot", "antigravity")


@dataclass(frozen=True, slots=True)
class ServicePreset:
    """Default CLI login/completion configuration verified against installed WSL CLIs."""

    service: ServiceName
    display_name: str
    provider_type: ProviderType
    default_pool: str
    default_login_cmd: tuple[str, ...]
    default_completion_cmd: tuple[str, ...]
    default_prompt_mode: Literal["arg", "stdin"]
    binary_candidates: tuple[str, ...]
    install_hint: str


SERVICE_PRESETS: dict[ServiceName, ServicePreset] = {
    "antigravity": ServicePreset(
        service="antigravity",
        display_name="Antigravity (agy)",
        provider_type=ProviderType.ANTIGRAVITY,
        default_pool="antigravity-pool",
        default_login_cmd=("agy", "-p", "OK"),
        default_completion_cmd=("agy", "--output-format", "text", "-p"),
        default_prompt_mode="arg",
        binary_candidates=("agy",),
        install_hint="Install Antigravity CLI into ~/.local/bin/agy",
    ),
    "codex": ServicePreset(
        service="codex",
        display_name="Codex (codex)",
        provider_type=ProviderType.CODEX,
        default_pool="codex-pool",
        default_login_cmd=("codex", "login", "--device-auth"),
        default_completion_cmd=(
            "codex",
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "--color",
            "never",
        ),
        default_prompt_mode="arg",
        binary_candidates=("codex",),
        install_hint="npm install -g @openai/codex",
    ),
    "copilot": ServicePreset(
        service="copilot",
        display_name="Copilot (copilot)",
        provider_type=ProviderType.COPILOT,
        default_pool="copilot-pool",
        default_login_cmd=("copilot", "login", "--device-code"),
        default_completion_cmd=("copilot", "--silent", "--no-auto-update", "-p"),
        default_prompt_mode="arg",
        binary_candidates=("copilot",),
        install_hint="Install standalone GitHub Copilot CLI into ~/.local/bin/copilot",
    ),
}

DEFAULT_POOLS: tuple[tuple[str, str], ...] = (
    ("default", "Default pool seeded automatically on startup."),
    ("antigravity-pool", "Pool for Antigravity CLI (agy) accounts."),
    ("codex-pool", "Pool for OpenAI Codex CLI accounts."),
    ("copilot-pool", "Pool for standalone GitHub Copilot CLI accounts."),
)


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences (OSC, CSI, single-char) from terminal output."""
    cleaned = _ANSI_OSC_RE.sub("", text)
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    cleaned = _ANSI_SINGLE_RE.sub("", cleaned)
    return cleaned.replace("\r\n", "\n").replace("\r", "\n")


def slugify_identity(label: str) -> str:
    """Convert an identity label into a safe lowercase filesystem slug."""
    slug = _SLUG_INVALID_RE.sub("-", label.strip().lower()).strip("-")
    return slug[:64] or "identity"


def _host_search_path(base_path: str | None = None) -> str:
    """Return PATH prepended with native Linux user-local CLI bin directories."""
    existing = os.environ.get("PATH", "") if base_path is None else base_path
    parts = [p for p in existing.split(os.pathsep) if p]
    home = Path.home()
    extras = [
        str(home / ".local" / "bin"),
        str(home / ".npm-global" / "bin"),
    ]
    # Place native Linux user bins ahead of existing PATH (e.g., before /mnt/c Windows shims)
    # and ensure they are found even when uvicorn runs from a non-login shell.
    deduped: list[str] = []
    for candidate in (*extras, *parts):
        if candidate not in deduped and Path(candidate).is_dir():
            deduped.append(candidate)
    return os.pathsep.join(deduped)


def resolve_host_binary(executable: str, search_path: str | None = None) -> str | None:
    """Resolve an executable using fallback user bin dirs + PATH BEFORE isolating HOME."""
    candidate = Path(executable)
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return shutil.which(executable, path=_host_search_path(search_path))


def _chmod_private_dir(path: Path) -> None:
    try:
        current_mode = stat.S_IMODE(path.stat().st_mode)
        if current_mode != 0o700:
            os.chmod(path, 0o700)
    except OSError:
        pass


def ensure_profile_dirs(profile_dir: Path) -> dict[str, Path]:
    """Create the isolated identity directory tree with strict `0700` permissions."""
    resolved = profile_dir.resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    _chmod_private_dir(resolved)

    subdirs: dict[str, Path] = {"root": resolved}
    for name in _PROFILE_SUBDIRS:
        subdir = resolved / name
        subdir.mkdir(parents=True, exist_ok=True)
        _chmod_private_dir(subdir)
        subdirs[name] = subdir
    return subdirs


def build_isolated_env(
    profile_dir: Path,
    base_env: Mapping[str, str] | None = None,
    network_config: NetworkConfig | None = None,
) -> dict[str, str]:
    """Build a strictly isolated subprocess environment for one AccountIdentity.

    Isolates `agy` (`HOME`, `XDG_CONFIG_HOME`), `codex` (`CODEX_HOME`), and standalone
    `copilot` (`COPILOT_HOME`, `COPILOT_CACHE_HOME`, no `DBUS_SESSION_BUS_ADDRESS`).
    Forces `BROWSER=echo` so WSL CLIs print OAuth URLs instead of hanging on xdg-open.
    Applies `network_config` (defaults to `direct`, stripping dead localhost proxies).
    """
    dirs = ensure_profile_dirs(profile_dir)
    source = base_env if base_env is not None else os.environ

    env: dict[str, str] = {}
    for key in _SAFE_HOST_ENV_KEYS:
        val = source.get(key)
        if val is not None:
            env[key] = str(val)

    if base_env is None:
        env["PATH"] = _host_search_path()

    env["HOME"] = str(dirs["home"])
    env["XDG_CONFIG_HOME"] = str(dirs["config"])
    env["XDG_DATA_HOME"] = str(dirs["data"])
    env["XDG_CACHE_HOME"] = str(dirs["cache"])
    env["CODEX_HOME"] = str(dirs["codex"])
    env["COPILOT_HOME"] = str(dirs["copilot"])
    env["COPILOT_CACHE_HOME"] = str(dirs["cache"])
    env["COPILOT_AUTO_UPDATE"] = "false"
    env["COPILOT_TELEMETRY_DISABLED"] = "true"
    env["BROWSER"] = "echo"
    env["NO_COLOR"] = "1"
    env["CI"] = "0"

    effective_net = network_config or NetworkConfig(mode="direct")
    return apply_network_env(env, effective_net, host_env=source)


def inspect_cli_status() -> list[dict[str, Any]]:
    """Inspect installed CLI binaries for Antigravity, Codex, and standalone Copilot."""
    statuses: list[dict[str, Any]] = []
    for preset in SERVICE_PRESETS.values():
        binary_path: str | None = None
        detected_binary: str | None = None
        for candidate in preset.binary_candidates:
            resolved = resolve_host_binary(candidate)
            if resolved is not None:
                binary_path = resolved
                detected_binary = candidate
                break

        statuses.append(
            {
                "service": preset.service,
                "display_name": preset.display_name,
                "installed": binary_path is not None,
                "detected_binary": detected_binary,
                "binary_path": binary_path,
                "default_login_cmd": list(preset.default_login_cmd),
                "default_run_cmd": list(preset.default_completion_cmd),
                "default_prompt_mode": preset.default_prompt_mode,
                "default_pool": preset.default_pool,
                "install_hint": preset.install_hint,
            }
        )
    return statuses
