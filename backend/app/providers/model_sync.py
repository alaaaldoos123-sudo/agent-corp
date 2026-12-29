"""Subscription-aware account plan, model discovery, and reasoning-effort validation."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from pydantic import BaseModel, Field

from app.core.config import REPO_ROOT
from app.core.network import NetworkConfig, detect_windows_host_ip, get_httpx_client_kwargs
from app.db.models import Account, AuthType, ProviderType, utc_now
from app.providers.presets import build_isolated_env, resolve_host_binary, strip_ansi

logger = logging.getLogger(__name__)

ALLOWED_EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh")
MODEL_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/ -]{0,119}$")

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_BLOCKED_METADATA_HOSTS = {"metadata.google.internal", "metadata.goog"}
_SECRET_SNIPPET_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-]+|sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z\-_]{12,})",
    re.IGNORECASE,
)

PLAN_TIERS_BY_PROVIDER: dict[str, tuple[str, ...]] = {
    "antigravity": ("Free", "Google AI Pro", "Google AI Ultra"),
    "codex": ("ChatGPT Free", "ChatGPT Plus", "ChatGPT Pro"),
    "copilot": ("Copilot Free", "Copilot Pro", "Copilot Pro+", "Copilot Enterprise"),
}


class ModelOption(BaseModel):
    """Normalized model capability record unlocked for an account or pool."""

    id: str
    label: str
    family: str = "Other"
    effort_levels: list[str] = Field(default_factory=list)
    default_effort: str | None = None
    is_default: bool = False
    badge: str | None = None
    source: str = "plan_catalog"


class SyncCapabilitiesResult(BaseModel):
    """Result returned by `sync_account_capabilities()`."""

    ok: bool
    plan_tier: str | None = None
    plan_source: str = "plan_catalog"
    models: list[ModelOption] = Field(default_factory=list)
    usage_snapshot: dict[str, Any] | None = None
    detail: str = ""


def validate_model_id(value: str | None) -> str | None:
    """Strictly validate a model identifier to prevent CLI option/argument injection."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.startswith("-") or not MODEL_ID_RE.match(cleaned):
        raise ValueError(
            "Invalid model identifier. Use alphanumeric characters and '.', '_', ':', '/', '-', "
            "or spaces (max 120 chars, must not start with '-')."
        )
    return cleaned


def validate_effort_level(value: str | None) -> str | None:
    """Validate optional reasoning effort level against the safe allow-list."""
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned not in ALLOWED_EFFORT_LEVELS:
        allowed = ", ".join(ALLOWED_EFFORT_LEVELS)
        raise ValueError(f"Invalid reasoning effort '{value}'. Allowed: {allowed}.")
    return cleaned


def sanitize_outbound_error(message: str) -> str:
    """Redact potential bearer/API key fragments and truncate outbound HTTP error messages."""
    cleaned = _SECRET_SNIPPET_RE.sub("[REDACTED]", message.strip())
    return cleaned[:260]


def validate_gateway_url(raw_url: str) -> str:
    """Validate gateway `base_url` against SSRF while permitting local WSL/Windows dev hosts."""
    parsed = urlparse(raw_url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http:// and https:// gateway URLs are allowed.")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("Gateway URL must include a valid hostname.")
    if hostname in _BLOCKED_METADATA_HOSTS:
        raise ValueError("Access to cloud metadata hosts is blocked.")
    port = parsed.port
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Gateway URL port must be between 1 and 65535.")
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return raw_url.rstrip("/")
    if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        raise ValueError(f"Blocked gateway IP address: {hostname}.")
    return raw_url.rstrip("/")


def infer_model_family(model_id: str) -> str:
    """Map a model ID to a clean display family group."""
    lower = model_id.lower()
    if "gemini" in lower:
        return "Gemini"
    if "claude" in lower or "sonnet" in lower or "opus" in lower or "haiku" in lower:
        return "Claude"
    if any(tok in lower for tok in ("gpt", "codex", "o1", "o3", "o4")):
        return "OpenAI / Codex"
    if "qwen" in lower:
        return "Qwen"
    if "llama" in lower:
        return "Llama"
    if "deepseek" in lower:
        return "DeepSeek"
    if "mock" in lower:
        return "Mock"
    return "Other"


def _infer_efforts_for_model(model_id: str) -> tuple[list[str], str | None]:
    lower = model_id.lower()
    if any(tok in lower for tok in ("codex", "gpt-5", "gpt-6", "o1", "o3", "o4", "reasoning")):
        return ["low", "medium", "high", "xhigh"], "medium"
    if any(tok in lower for tok in ("gemini-2.5-pro", "gemini-3", "gemini-neon", "opus", "sonnet")):
        return ["low", "medium", "high"], "medium"
    if "r1" in lower or "thinking" in lower:
        return ["low", "medium", "high"], "medium"
    return [], None


def _pretty_label(model_id: str) -> str:
    cleaned = model_id.removeprefix("models/").split("/")[-1]
    return cleaned


def normalize_model_option(
    model_id: str,
    *,
    source: str,
    label: str | None = None,
    effort_levels: list[str] | None = None,
    default_effort: str | None = None,
    is_default: bool = False,
    badge: str | None = None,
) -> ModelOption:
    """Normalize a raw model ID and optional metadata into a `ModelOption`."""
    clean_id = model_id.strip().removeprefix("models/")
    if effort_levels is None:
        efforts, inferred_default = _infer_efforts_for_model(clean_id)
    else:
        efforts = [e for e in effort_levels if e in ALLOWED_EFFORT_LEVELS]
        inferred_default = default_effort if default_effort in efforts else (
            efforts[0] if efforts else None
        )
    resolved_default = (
        default_effort if default_effort in efforts else inferred_default
    )
    return ModelOption(
        id=clean_id,
        label=(label or _pretty_label(clean_id)).strip(),
        family=infer_model_family(clean_id),
        effort_levels=efforts,
        default_effort=resolved_default,
        is_default=is_default,
        badge=badge,
        source=source,
    )


def get_plan_catalog(provider: str, plan_tier: str | None = None) -> tuple[str, list[ModelOption]]:
    """Return strictly tier-scoped fallback models for CLI providers without live list APIs."""
    prov = provider.lower()
    if prov == "antigravity":
        tier = (plan_tier or "Free").strip()
        if "ultra" in tier.lower():
            resolved = "Google AI Ultra"
            models = [
                normalize_model_option(
                    "gemini-2.5-flash", label="Gemini 2.5 Flash", source="plan_catalog"
                ),
                normalize_model_option(
                    "gemini-2.5-pro",
                    label="Gemini 2.5 Pro",
                    effort_levels=["low", "medium", "high"],
                    default_effort="medium",
                    is_default=True,
                    source="plan_catalog",
                ),
                normalize_model_option(
                    "gemini-3-pro",
                    label="Gemini 3 Pro",
                    effort_levels=["low", "medium", "high", "xhigh"],
                    default_effort="high",
                    badge="Ultra",
                    source="plan_catalog",
                ),
                normalize_model_option(
                    "claude-sonnet-4-5",
                    label="Claude Sonnet 4.5",
                    effort_levels=["low", "medium", "high"],
                    default_effort="medium",
                    badge="Ultra",
                    source="plan_catalog",
                ),
            ]
            return resolved, models
        if "pro" in tier.lower():
            resolved = "Google AI Pro"
            models = [
                normalize_model_option(
                    "gemini-2.5-flash", label="Gemini 2.5 Flash", source="plan_catalog"
                ),
                normalize_model_option(
                    "gemini-2.5-pro",
                    label="Gemini 2.5 Pro",
                    effort_levels=["low", "medium", "high"],
                    default_effort="medium",
                    is_default=True,
                    badge="Pro",
                    source="plan_catalog",
                ),
            ]
            return resolved, models
        return "Free", [
            normalize_model_option(
                "gemini-2.5-flash",
                label="Gemini 2.5 Flash",
                is_default=True,
                badge="Free",
                source="plan_catalog",
            ),
        ]

    if prov == "codex":
        tier = (plan_tier or "ChatGPT Free").strip()
        if "pro" in tier.lower():
            return "ChatGPT Pro", [
                normalize_model_option(
                    "gpt-5-codex-mini",
                    label="GPT-5 Codex Mini",
                    effort_levels=["low", "medium", "high"],
                    default_effort="medium",
                    source="plan_catalog",
                ),
                normalize_model_option(
                    "gpt-5-codex",
                    label="GPT-5 Codex",
                    effort_levels=["low", "medium", "high", "xhigh"],
                    default_effort="medium",
                    is_default=True,
                    source="plan_catalog",
                ),
                normalize_model_option(
                    "gpt-5-pro",
                    label="GPT-5 Pro",
                    effort_levels=["medium", "high", "xhigh"],
                    default_effort="high",
                    badge="Pro",
                    source="plan_catalog",
                ),
            ]
        if "plus" in tier.lower():
            return "ChatGPT Plus", [
                normalize_model_option(
                    "gpt-5-codex-mini",
                    label="GPT-5 Codex Mini",
                    effort_levels=["low", "medium", "high"],
                    default_effort="medium",
                    source="plan_catalog",
                ),
                normalize_model_option(
                    "gpt-5-codex",
                    label="GPT-5 Codex",
                    effort_levels=["low", "medium", "high", "xhigh"],
                    default_effort="medium",
                    is_default=True,
                    badge="Plus",
                    source="plan_catalog",
                ),
            ]
        return "ChatGPT Free", [
            normalize_model_option(
                "gpt-5-codex-mini",
                label="GPT-5 Codex Mini",
                effort_levels=["low", "medium"],
                default_effort="low",
                is_default=True,
                badge="Free",
                source="plan_catalog",
            ),
        ]

    if prov == "copilot":
        tier = (plan_tier or "Copilot Free").strip()
        lower_tier = tier.lower()
        base = [
            normalize_model_option(
                "auto",
                label="Auto (Copilot)",
                is_default=True,
                source="plan_catalog",
            ),
            normalize_model_option(
                "gpt-4.1",
                label="GPT-4.1",
                source="plan_catalog",
            ),
        ]
        if "enterprise" in lower_tier or "pro+" in lower_tier:
            resolved = "Copilot Enterprise" if "enterprise" in lower_tier else "Copilot Pro+"
            return resolved, [
                *base,
                normalize_model_option(
                    "gpt-5",
                    label="GPT-5",
                    effort_levels=["low", "medium", "high", "xhigh"],
                    default_effort="medium",
                    badge=resolved.replace("Copilot ", ""),
                    source="plan_catalog",
                ),
                normalize_model_option(
                    "claude-sonnet-4-5",
                    label="Claude Sonnet 4.5",
                    effort_levels=["low", "medium", "high"],
                    default_effort="medium",
                    badge=resolved.replace("Copilot ", ""),
                    source="plan_catalog",
                ),
                normalize_model_option(
                    "claude-opus-4-1",
                    label="Claude Opus 4.1",
                    effort_levels=["medium", "high", "xhigh"],
                    default_effort="high",
                    badge=resolved.replace("Copilot ", ""),
                    source="plan_catalog",
                ),
            ]
        if "pro" in lower_tier:
            return "Copilot Pro", [
                *base,
                normalize_model_option(
                    "gpt-5",
                    label="GPT-5",
                    effort_levels=["low", "medium", "high"],
                    default_effort="medium",
                    badge="Pro",
                    source="plan_catalog",
                ),
                normalize_model_option(
                    "claude-sonnet-4-5",
                    label="Claude Sonnet 4.5",
                    effort_levels=["low", "medium", "high"],
                    default_effort="medium",
                    badge="Pro",
                    source="plan_catalog",
                ),
            ]
        return "Copilot Free", base

    if prov == "mock":
        return "Local Mock", [
            ModelOption(
                id="mock-fast",
                label="Mock Fast",
                family="Mock",
                effort_levels=[],
                default_effort=None,
                is_default=True,
                badge="Fast",
                source="live_api",
            ),
            ModelOption(
                id="mock-reasoning",
                label="Mock Reasoning",
                family="Mock",
                effort_levels=["low", "medium", "high"],
                default_effort="medium",
                is_default=False,
                badge="Reasoning",
                source="live_api",
            ),
        ]

    return plan_tier or "Standard", []


def parse_stored_models(raw_json: str | None) -> list[ModelOption]:
    """Safely deserialize stored `available_models_json` into `ModelOption` objects."""
    if not raw_json:
        return []
    try:
        data = json.loads(raw_json)
        if not isinstance(data, list):
            return []
        return [ModelOption.model_validate(item) for item in data]
    except Exception:
        return []


def parse_stored_usage(raw_json: str | None) -> dict[str, Any] | None:
    """Safely deserialize stored `usage_snapshot_json`."""
    if not raw_json:
        return None
    try:
        data = json.loads(raw_json)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def parse_codex_models_cache(cache_path: Path) -> list[ModelOption]:
    """Parse Codex's non-secret `models_cache.json` inside an isolated profile directory."""
    if not cache_path.is_file() or cache_path.stat().st_size == 0:
        return []
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    raw_models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw_models, list):
        return []

    visible = [
        item
        for item in raw_models
        if isinstance(item, dict)
        and str(item.get("visibility") or "list").lower() != "hide"
        and (item.get("slug") or item.get("id"))
    ]
    visible.sort(key=lambda item: int(item.get("priority") or 100))

    options: list[ModelOption] = []
    for idx, item in enumerate(visible):
        model_id = str(item.get("slug") or item.get("id")).strip()
        raw_levels = item.get("supported_reasoning_levels") or []
        efforts: list[str] = []
        for entry in raw_levels:
            lvl = entry.get("effort") if isinstance(entry, dict) else entry
            if isinstance(lvl, str) and lvl.lower() in ALLOWED_EFFORT_LEVELS:
                if lvl.lower() not in efforts:
                    efforts.append(lvl.lower())
        default_effort = item.get("default_reasoning_level")
        if isinstance(default_effort, str):
            default_effort = default_effort.lower()
        else:
            default_effort = None

        options.append(
            normalize_model_option(
                model_id,
                label=str(item.get("display_name") or model_id),
                effort_levels=efforts,
                default_effort=default_effort,
                is_default=(idx == 0),
                source="profile_cache",
            )
        )
    return options


def parse_agy_models_output(stdout: str) -> list[ModelOption]:
    """Parse stdout from `agy models` (JSON array/object or plain-text lines)."""
    cleaned = strip_ansi(stdout).strip()
    if not cleaned:
        return []

    # Try JSON format first.
    if cleaned.startswith("{") or cleaned.startswith("["):
        try:
            data = json.loads(cleaned)
            raw_list = data.get("models") if isinstance(data, dict) else data
            if isinstance(raw_list, list):
                results: list[ModelOption] = []
                for idx, item in enumerate(raw_list):
                    if isinstance(item, str) and item.strip():
                        results.append(
                            normalize_model_option(
                                item.strip(),
                                is_default=(idx == 0),
                                source="cli_probe",
                            )
                        )
                    elif isinstance(item, dict) and (item.get("id") or item.get("slug")):
                        mid = str(item.get("id") or item.get("slug")).strip()
                        results.append(
                            normalize_model_option(
                                mid,
                                label=str(item.get("label") or item.get("name") or mid),
                                effort_levels=item.get("effort_levels"),
                                default_effort=item.get("default_effort"),
                                is_default=bool(item.get("is_default", idx == 0)),
                                badge=item.get("badge"),
                                source="cli_probe",
                            )
                        )
                if results:
                    return results
        except Exception:
            pass

    # Fallback: parse clean non-header lines (`model-id   Display Name`).
    options: list[ModelOption] = []
    seen: set[str] = set()
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("Available", "Usage:", "-", "=", "#")):
            continue
        parts = re.split(r"\s{2,}|\t+", stripped, maxsplit=1)
        token = parts[0].lstrip("*• ").strip().split()[0]
        if not token or token.lower() in ("model", "id", "name", "error", "warning"):
            continue
        if token.startswith("-") or not MODEL_ID_RE.match(token):
            continue
        if token in seen:
            continue
        seen.add(token)
        label = parts[1].strip() if len(parts) > 1 else None
        options.append(
            normalize_model_option(
                token,
                label=label,
                is_default=(len(options) == 0),
                source="cli_probe",
            )
        )
    return options


def parse_copilot_profile_cache(profile_dir: Path) -> tuple[str | None, list[ModelOption]]:
    """Safely inspect non-secret Copilot profile cache files without failing on empty JSON."""
    plan_tier: str | None = None
    models: list[ModelOption] = []

    candidates = [
        profile_dir / "cache" / "copilot-user-cache.json",
        profile_dir / "copilot" / "config.json",
    ]
    for path in candidates:
        if not path.is_file() or path.stat().st_size == 0:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue

        for key in ("plan_tier", "sku", "plan", "copilot_plan", "tier"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                plan_tier = val.strip()
                break

        raw_models = data.get("models") or data.get("available_models")
        if isinstance(raw_models, list):
            for idx, item in enumerate(raw_models):
                if isinstance(item, str) and item.strip():
                    models.append(
                        normalize_model_option(
                            item.strip(),
                            is_default=(idx == 0),
                            source="profile_cache",
                        )
                    )
                elif isinstance(item, dict) and (item.get("id") or item.get("slug")):
                    mid = str(item.get("id") or item.get("slug")).strip()
                    models.append(
                        normalize_model_option(
                            mid,
                            label=str(item.get("name") or item.get("label") or mid),
                            is_default=(idx == 0),
                            source="profile_cache",
                        )
                    )
    return plan_tier, models


def _rewrite_host(base_url: str, new_host: str) -> str:
    parsed = urlparse(base_url)
    netloc = f"{new_host}:{parsed.port}" if parsed.port else new_host
    return urlunparse((parsed.scheme, netloc, parsed.path, "", "", "")).rstrip("/")


def _infer_gateway_tier(provider: str, base_url: str) -> str:
    lower = base_url.lower()
    if "openrouter.ai" in lower:
        return "OpenRouter"
    if provider == "gemini" or "generativelanguage.googleapis.com" in lower:
        return "Google Gemini API"
    if "api.openai.com" in lower:
        return "OpenAI API"
    if any(host in lower for host in ("127.0.0.1", "localhost", ":20128", ":11434", ":4000")):
        return "Local Gateway"
    return "API Gateway"


async def _run_cli_probe(
    argv: list[str],
    *,
    profile_dir: Path | None,
    network_config: NetworkConfig,
    timeout: float = 12.0,
) -> tuple[int, str, str]:
    resolved = resolve_host_binary(argv[0])
    if resolved is None:
        return 127, "", f"Executable '{argv[0]}' not found."
    exec_argv = [resolved, *argv[1:]]
    if profile_dir is not None:
        env = build_isolated_env(profile_dir, network_config=network_config)
        cwd = profile_dir / "sandbox_cwd"
    else:
        env = dict(os.environ)
        cwd = REPO_ROOT / "data" / "cli_sandbox_cwd"
    cwd.mkdir(parents=True, exist_ok=True)

    proc = await asyncio.create_subprocess_exec(
        *exec_argv,
        cwd=str(cwd),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        out_raw, err_raw = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return (
            int(proc.returncode or 0),
            out_raw.decode("utf-8", errors="replace"),
            err_raw.decode("utf-8", errors="replace"),
        )
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        return -1, "", f"CLI probe timed out after {timeout:.0f}s."


async def _sync_http_account(
    account: Account,
    credentials: dict[str, Any],
    *,
    network_config: NetworkConfig,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SyncCapabilitiesResult:
    provider = account.provider.value
    default_url = (
        "https://generativelanguage.googleapis.com/v1beta"
        if account.provider == ProviderType.GEMINI
        else "https://api.openai.com/v1"
    )
    raw_base = (account.base_url or default_url).rstrip("/")
    try:
        base_url = validate_gateway_url(raw_base)
    except ValueError as exc:
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=account.plan_tier,
            plan_source="live_api",
            detail=str(exc),
        )

    headers = {"Accept": "application/json"}
    secret = (
        credentials.get("api_key")
        or credentials.get("oauth_token")
        or credentials.get("token")
        or credentials.get("access_token")
    )
    if isinstance(secret, str) and secret.strip():
        if account.provider == ProviderType.GEMINI:
            headers["x-goog-api-key"] = secret.strip()
        else:
            headers["Authorization"] = f"Bearer {secret.strip()}"

    kwargs = get_httpx_client_kwargs(network_config)
    kwargs["timeout"] = 8.0
    kwargs["follow_redirects"] = False
    if transport is not None:
        kwargs.pop("proxy", None)
        kwargs["transport"] = transport

    async def _fetch(target_base: str) -> tuple[bool, httpx.Response | None, str | None, bool]:
        url = f"{target_base.rstrip('/')}/models"
        try:
            async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
                resp = await client.get(url, headers=headers)
                return True, resp, None, False
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            return False, None, sanitize_outbound_error(str(exc)), True
        except httpx.RequestError as exc:
            return False, None, sanitize_outbound_error(str(exc)), False

    ok, response, error, is_connect_err = await _fetch(base_url)
    resolved_base = base_url
    if not ok and is_connect_err:
        parsed = urlparse(base_url)
        if (parsed.hostname or "").lower() in _LOCAL_HOSTS:
            windows_ip = detect_windows_host_ip()
            if windows_ip:
                win_base = _rewrite_host(base_url, windows_ip)
                try:
                    win_base = validate_gateway_url(win_base)
                    fb_ok, fb_resp, fb_err, _ = await _fetch(win_base)
                    if fb_ok:
                        ok, response, error = True, fb_resp, None
                        resolved_base = win_base
                    elif fb_err:
                        error = f"{error} (Windows host fallback: {fb_err})"
                except ValueError:
                    pass

    if not ok or response is None:
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=account.plan_tier or _infer_gateway_tier(provider, resolved_base),
            plan_source="live_api",
            detail=f"Failed fetching /models: {error or 'connection error'}",
        )

    if response.status_code >= 400:
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=account.plan_tier or _infer_gateway_tier(provider, resolved_base),
            plan_source="live_api",
            detail=(
                f"HTTP {response.status_code}: "
                f"{sanitize_outbound_error(response.text or response.reason_phrase)}"
            ),
        )

    try:
        data = response.json()
    except Exception:
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=account.plan_tier or _infer_gateway_tier(provider, resolved_base),
            plan_source="live_api",
            detail="Invalid JSON returned by /models endpoint.",
        )

    raw_items: list[Any] = []
    if isinstance(data, dict):
        if isinstance(data.get("data"), list):
            raw_items = data["data"]
        elif isinstance(data.get("models"), list):
            raw_items = data["models"]

    seen: set[str] = set()
    models: list[ModelOption] = []
    for item in raw_items:
        mid = ""
        label: str | None = None
        if isinstance(item, dict):
            mid = str(item.get("id") or item.get("name") or "").strip().removeprefix("models/")
            raw_label = item.get("displayName") or item.get("display_name")
            if isinstance(raw_label, str) and raw_label.strip():
                label = raw_label.strip()
        elif isinstance(item, str):
            mid = item.strip().removeprefix("models/")
        if not mid or mid in seen:
            continue
        seen.add(mid)
        models.append(
            normalize_model_option(
                mid,
                label=label,
                is_default=(mid == credentials.get("default_model")),
                source="live_api",
            )
        )

    if models and not any(m.is_default for m in models):
        models[0] = models[0].model_copy(update={"is_default": True})

    tier = account.plan_tier or _infer_gateway_tier(provider, resolved_base)
    return SyncCapabilitiesResult(
        ok=True,
        plan_tier=tier,
        plan_source="live_api",
        models=models,
        usage_snapshot={
            "plan_label": tier,
            "endpoint": resolved_base,
            "model_count": len(models),
            "checked_at": utc_now().isoformat(),
        },
        detail=f"Synced {len(models)} live model(s) from {resolved_base}.",
    )


async def sync_account_capabilities(
    account: Account,
    credentials: dict[str, Any],
    *,
    network_config: NetworkConfig,
    transport: httpx.AsyncBaseTransport | None = None,
    plan_tier_override: str | None = None,
) -> SyncCapabilitiesResult:
    """Discover real models, plan tier, and optional quota metadata for one Account."""
    provider = account.provider.value
    if account.provider == ProviderType.MOCK:
        tier, models = get_plan_catalog("mock")
        return SyncCapabilitiesResult(
            ok=True,
            plan_tier=tier,
            plan_source="live_api",
            models=models,
            usage_snapshot={"plan_label": tier, "checked_at": utc_now().isoformat()},
            detail=f"Loaded {len(models)} deterministic mock models.",
        )

    if account.auth_type != AuthType.CLI_BRIDGE:
        return await _sync_http_account(
            account,
            credentials,
            network_config=network_config,
            transport=transport,
        )

    profile_raw = credentials.get("profile_dir")
    profile_dir = (
        Path(profile_raw)
        if isinstance(profile_raw, str) and profile_raw.strip()
        else None
    )
    effective_tier = plan_tier_override or account.plan_tier
    usage_snapshot: dict[str, Any] = {
        "checked_at": utc_now().isoformat(),
    }

    # Priority 1: Live CLI probe for Antigravity (`agy models` + `agy usage --json`)
    if provider == "antigravity":
        rc, out, err = await _run_cli_probe(
            ["agy", "models"],
            profile_dir=profile_dir,
            network_config=network_config,
        )
        if rc == 0:
            parsed_models = parse_agy_models_output(out)
            usage_rc, usage_out, _ = await _run_cli_probe(
                ["agy", "usage", "--json"],
                profile_dir=profile_dir,
                network_config=network_config,
                timeout=8.0,
            )
            if usage_rc == 0 and usage_out.strip():
                try:
                    usage_json = json.loads(strip_ansi(usage_out))
                    if isinstance(usage_json, dict):
                        usage_snapshot.update(usage_json)
                        for key in ("plan_tier", "plan", "tier", "plan_label"):
                            val = usage_json.get(key)
                            if isinstance(val, str) and val.strip():
                                effective_tier = effective_tier or val.strip()
                                break
                except Exception:
                    pass
            if parsed_models:
                tier = effective_tier or "Google AI Pro"
                usage_snapshot["plan_label"] = tier
                return SyncCapabilitiesResult(
                    ok=True,
                    plan_tier=tier,
                    plan_source="cli_probe",
                    models=parsed_models,
                    usage_snapshot=usage_snapshot,
                    detail=f"Synced {len(parsed_models)} model(s) via `agy models`.",
                )
        else:
            usage_snapshot["note"] = sanitize_outbound_error(err or "agy models unavailable")

    # Priority 2: Isolated profile local cache inspection
    if provider == "codex" and profile_dir is not None:
        cached = parse_codex_models_cache(profile_dir / "codex" / "models_cache.json")
        if cached:
            tier = effective_tier or "ChatGPT Plus"
            usage_snapshot["plan_label"] = tier
            usage_snapshot["source_file"] = "codex/models_cache.json"
            return SyncCapabilitiesResult(
                ok=True,
                plan_tier=tier,
                plan_source="profile_cache",
                models=cached,
                usage_snapshot=usage_snapshot,
                detail=f"Synced {len(cached)} model(s) from Codex profile cache.",
            )

    if provider == "copilot" and profile_dir is not None:
        detected_tier, cached = parse_copilot_profile_cache(profile_dir)
        effective_tier = effective_tier or detected_tier
        if cached:
            tier = effective_tier or "Copilot Pro"
            usage_snapshot["plan_label"] = tier
            return SyncCapabilitiesResult(
                ok=True,
                plan_tier=tier,
                plan_source="profile_cache",
                models=cached,
                usage_snapshot=usage_snapshot,
                detail=f"Synced {len(cached)} model(s) from Copilot profile cache.",
            )

    # Priority 3: Plan-scoped verified fallback catalog
    resolved_tier, catalog_models = get_plan_catalog(provider, effective_tier)
    usage_snapshot["plan_label"] = resolved_tier
    usage_snapshot.setdefault(
        "note",
        "Using plan-scoped catalog; adjust Plan Tier if your subscription differs.",
    )
    return SyncCapabilitiesResult(
        ok=bool(catalog_models),
        plan_tier=resolved_tier,
        plan_source="plan_catalog",
        models=catalog_models,
        usage_snapshot=usage_snapshot,
        detail=(
            f"Loaded {len(catalog_models)} model(s) from '{resolved_tier}' plan catalog."
            if catalog_models
            else f"No catalog available for provider '{provider}'."
        ),
    )
