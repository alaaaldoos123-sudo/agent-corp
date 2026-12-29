"""Strictly automatic account plan, unlocked model, and reasoning-effort discovery."""

from __future__ import annotations

import asyncio
import base64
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

ALLOWED_EFFORT_LEVELS: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
MODEL_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/ -]{0,119}$")

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_BLOCKED_METADATA_HOSTS = {"metadata.google.internal", "metadata.goog"}
_LEGACY_FAKE_SOURCES = frozenset({"plan_catalog", "manual"})
_SENSITIVE_KEY_PARTS = (
    "token",
    "secret",
    "email",
    "cookie",
    "auth",
    "password",
    "key",
    "login",
    "user_id",
    "account_id",
    "sub",
)
_SECRET_SNIPPET_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-]+|token\s+[A-Za-z0-9._\-]+|"
    r"sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z\-_]{12,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})",
    re.IGNORECASE,
)

_CODEX_PLAN_LABELS: dict[str, str] = {
    "free": "ChatGPT Free",
    "go": "ChatGPT Go",
    "plus": "ChatGPT Plus",
    "pro": "ChatGPT Pro",
    "team": "ChatGPT Team",
    "business": "ChatGPT Business",
    "enterprise": "ChatGPT Enterprise",
    "edu": "ChatGPT Edu",
}

_COPILOT_USER_URL = "https://api.github.com/copilot_internal/user"
_COPILOT_DEFAULT_API_BASE = "https://api.githubcopilot.com"


class ModelOption(BaseModel):
    """Normalized model capability record genuinely unlocked for an account or pool."""

    id: str
    label: str
    family: str = "Other"
    effort_levels: list[str] = Field(default_factory=list)
    default_effort: str | None = None
    is_default: bool = False
    badge: str | None = None
    source: str = "live_api"


class SyncCapabilitiesResult(BaseModel):
    """Result returned by `sync_account_capabilities()`."""

    ok: bool
    plan_tier: str | None = None
    plan_source: str = "unverified"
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
    """Redact potential bearer/OAuth/API key fragments and truncate outbound errors."""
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


def _strip_jsonc(text: str) -> str:
    """Strip leading `//` comment lines used by Copilot CLI JSONC config/cache files."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))


def _is_official_copilot_host(url: str) -> bool:
    """Restrict Copilot API calls strictly to HTTPS official `*.githubcopilot.com` hosts."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    hostname = (parsed.hostname or "").strip().lower()
    return hostname == "api.githubcopilot.com" or hostname.endswith(".githubcopilot.com")


def infer_model_family(model_id: str) -> str:
    """Map a model ID to a clean display family group."""
    lower = model_id.lower()
    if "gemini" in lower:
        return "Gemini"
    if "claude" in lower or "sonnet" in lower or "opus" in lower or "haiku" in lower:
        return "Claude"
    if any(tok in lower for tok in ("gpt", "codex", "o1", "o3", "o4")):
        return "OpenAI / Codex"
    if "mai" in lower:
        return "Microsoft / MAI"
    if "kimi" in lower:
        return "Kimi"
    if "qwen" in lower:
        return "Qwen"
    if "llama" in lower:
        return "Llama"
    if "deepseek" in lower:
        return "DeepSeek"
    if "mock" in lower:
        return "Mock"
    return "Other"


def _pretty_label(model_id: str) -> str:
    return model_id.removeprefix("models/").split("/")[-1]


def _extract_efforts(raw_levels: Any) -> list[str]:
    """Normalize reasoning effort lists without fabricating unsupported levels."""
    if not isinstance(raw_levels, list):
        return []
    efforts: list[str] = []
    for entry in raw_levels:
        lvl = entry.get("effort") if isinstance(entry, dict) else entry
        if isinstance(lvl, str):
            norm = lvl.strip().lower()
            if norm in ALLOWED_EFFORT_LEVELS and norm not in efforts:
                efforts.append(norm)
    return efforts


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
    """Normalize a raw model ID and verified metadata into a `ModelOption`."""
    clean_id = model_id.strip().removeprefix("models/")
    efforts = _extract_efforts(effort_levels) if effort_levels is not None else []
    resolved_default = (
        default_effort.lower()
        if isinstance(default_effort, str) and default_effort.lower() in efforts
        else (efforts[0] if efforts else None)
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


def _mock_models() -> tuple[str, list[ModelOption]]:
    """Deterministic mock models used strictly for `ProviderType.MOCK` local testing."""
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


def parse_stored_models(raw_json: str | None) -> list[ModelOption]:
    """Deserialize stored `available_models_json`, skipping legacy fake-catalog entries."""
    if not raw_json:
        return []
    try:
        data = json.loads(raw_json)
        if not isinstance(data, list):
            return []
        result: list[ModelOption] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            if str(item.get("source") or "").lower() in _LEGACY_FAKE_SOURCES:
                continue
            result.append(ModelOption.model_validate(item))
        return result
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


def _decode_jwt_payload(raw_token: str) -> dict[str, Any] | None:
    """Decode JWT payload segment strictly in-memory without logging or persisting tokens."""
    if raw_token.count(".") != 2:
        return None
    segment = raw_token.split(".")[1]
    padded = segment + "=" * (-len(segment) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
        return payload if isinstance(payload, dict) else None
    except Exception:
        return None


def extract_codex_plan_from_auth(auth_path: Path) -> tuple[bool, str | None, dict[str, Any]]:
    """Inspect Codex `auth.json` in-memory for non-secret subscription tier metadata only."""
    if not auth_path.is_file() or auth_path.stat().st_size == 0:
        return False, None, {}
    try:
        data = json.loads(auth_path.read_text(encoding="utf-8"))
    except Exception:
        return False, None, {}
    if not isinstance(data, dict):
        return False, None, {}

    auth_mode = str(data.get("auth_mode") or "").strip().lower()
    tokens = data.get("tokens")
    api_key = data.get("OPENAI_API_KEY")

    if auth_mode == "api_key" or (
        isinstance(api_key, str) and api_key.strip() and not isinstance(tokens, dict)
    ):
        return True, "OpenAI API Key", {}

    if not isinstance(tokens, dict):
        return False, None, {}

    has_auth = any(
        isinstance(tokens.get(k), str) and str(tokens.get(k)).strip()
        for k in ("id_token", "access_token", "refresh_token")
    )
    if not has_auth:
        return False, None, {}

    plan_tier: str | None = None
    meta: dict[str, Any] = {}
    for token_key in ("id_token", "access_token"):
        raw = tokens.get(token_key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        claims = _decode_jwt_payload(raw.strip())
        if not claims:
            continue
        auth_claim = claims.get("https://api.openai.com/auth")
        if not isinstance(auth_claim, dict):
            continue
        raw_plan = auth_claim.get("chatgpt_plan_type")
        if plan_tier is None and isinstance(raw_plan, str) and raw_plan.strip():
            norm = raw_plan.strip().lower()
            plan_tier = _CODEX_PLAN_LABELS.get(norm, f"ChatGPT {norm.replace('_', ' ').title()}")
        for safe_key in (
            "chatgpt_subscription_active_until",
            "chatgpt_subscription_last_checked",
        ):
            val = auth_claim.get(safe_key)
            if val is not None and safe_key not in meta:
                meta[safe_key] = val
    return True, plan_tier, meta


def parse_codex_models_cache(
    cache_path: Path,
    *,
    source: str = "profile_cache",
) -> list[ModelOption]:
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
        efforts = _extract_efforts(item.get("supported_reasoning_levels"))
        default_effort = item.get("default_reasoning_level")
        options.append(
            normalize_model_option(
                model_id,
                label=str(item.get("display_name") or model_id),
                effort_levels=efforts,
                default_effort=default_effort if isinstance(default_effort, str) else None,
                is_default=(idx == 0),
                source=source,
            )
        )
    return options


def _sanitize_usage_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Drop potentially sensitive keys from CLI JSON usage output."""
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        kl = str(key).lower()
        if any(part in kl for part in _SENSITIVE_KEY_PARTS):
            continue
        if isinstance(value, dict):
            cleaned[key] = _sanitize_usage_dict(value)
        elif isinstance(value, list):
            cleaned[key] = [
                _sanitize_usage_dict(item) if isinstance(item, dict) else item for item in value
            ]
        else:
            cleaned[key] = value
    return cleaned


def parse_agy_usage_json(stdout: str) -> tuple[str | None, dict[str, Any]]:
    """Extract real subscription tier & non-secret usage fields from `agy usage --json`."""
    cleaned = strip_ansi(stdout).strip()
    if not cleaned:
        return None, {}
    try:
        raw = json.loads(cleaned)
    except Exception:
        return None, {}
    if not isinstance(raw, dict):
        return None, {}

    plan_tier: str | None = None
    containers: list[dict[str, Any]] = [raw]
    for nested_key in ("account", "subscription", "user_tier", "tier"):
        nested = raw.get(nested_key)
        if isinstance(nested, dict):
            containers.append(nested)

    for container in containers:
        for key in ("plan_tier", "plan", "tier", "plan_label", "subscription_tier", "name"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                plan_tier = val.strip()
                break
        if plan_tier:
            break

    return plan_tier, _sanitize_usage_dict(raw)


def parse_agy_models_output(stdout: str) -> list[ModelOption]:
    """Parse stdout from `agy models` without fabricating unsupported effort levels."""
    cleaned = strip_ansi(stdout).strip()
    if not cleaned:
        return []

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
                                effort_levels=[],
                                is_default=(idx == 0),
                                source="cli_probe",
                            )
                        )
                    elif isinstance(item, dict) and (item.get("id") or item.get("slug")):
                        mid = str(item.get("id") or item.get("slug")).strip()
                        raw_eff = (
                            item.get("effort_levels")
                            or item.get("supported_efforts")
                            or item.get("supported_reasoning_levels")
                            or item.get("reasoning_efforts")
                            or []
                        )
                        results.append(
                            normalize_model_option(
                                mid,
                                label=str(item.get("label") or item.get("name") or mid),
                                effort_levels=_extract_efforts(raw_eff),
                                default_effort=(
                                    item.get("default_effort")
                                    if isinstance(item.get("default_effort"), str)
                                    else None
                                ),
                                is_default=bool(item.get("is_default", idx == 0)),
                                badge=(
                                    str(item.get("badge")).strip()
                                    if item.get("badge")
                                    else None
                                ),
                                source="cli_probe",
                            )
                        )
                if results:
                    return results
        except Exception:
            pass

    options: list[ModelOption] = []
    seen: set[str] = set()
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("Available", "Usage:", "-", "=", "#")):
            continue
        parts = re.split(r"\s{2,}|\t+", stripped, maxsplit=1)
        token = parts[0].lstrip("*• ").strip().split()[0]
        if not token or token.lower() in ("model", "id", "name", "error", "warning", "fetching"):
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
                effort_levels=[],
                is_default=(len(options) == 0),
                source="cli_probe",
            )
        )
    return options


def map_copilot_plan_tier(
    access_type_sku: str | None,
    copilot_plan: str | None,
) -> tuple[str | None, str | None]:
    """Map GitHub Copilot `access_type_sku` / `copilot_plan` to `(display_label, plan_key)`."""
    sku = (access_type_sku or "").strip().lower()
    plan = (copilot_plan or "").strip().lower()
    if "free" in sku or plan == "free":
        return "Copilot Free", "free"
    if "enterprise" in sku or plan == "enterprise":
        return "Copilot Enterprise", "enterprise"
    if "business" in sku or plan == "business":
        return "Copilot Business", "business"
    if "pro_plus" in sku or "plus" in sku or plan in ("pro_plus", "individual_pro_plus"):
        return "Copilot Pro+", "pro_plus"
    if "edu" in sku or "student" in sku or plan == "edu":
        return "Copilot Pro (Edu)", "edu"
    if "trial" in sku:
        return "Copilot Pro (Trial)", "individual_trial"
    if "max" in sku or plan == "max":
        return "Copilot Max", "max"
    if plan == "individual" or "subscriber" in sku or "pro" in sku:
        return "Copilot Pro", "pro"
    if plan:
        return f"Copilot {plan.replace('_', ' ').title()}", plan
    return None, None


def extract_copilot_github_token(profile_dir: Path) -> str | None:
    """Extract Copilot CLI's GitHub OAuth token strictly in-memory from JSONC `config.json`."""
    cfg_path = profile_dir / "copilot" / "config.json"
    if not cfg_path.is_file() or cfg_path.stat().st_size == 0:
        return None
    try:
        data = json.loads(_strip_jsonc(cfg_path.read_text(encoding="utf-8")))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None

    auth_tokens = data.get("authTokens")
    if not isinstance(auth_tokens, dict):
        return None

    def _pick_token(entry: Any) -> str | None:
        if isinstance(entry, str) and entry.strip():
            return entry.strip()
        if isinstance(entry, dict):
            for key in ("token", "oauth_token", "access_token", "githubToken"):
                val = entry.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        return None

    last_user = data.get("lastLoggedInUser")
    if isinstance(last_user, dict):
        host = str(last_user.get("host") or "").strip().rstrip("/")
        login = str(last_user.get("login") or "").strip()
        if host and login:
            preferred = _pick_token(auth_tokens.get(f"{host}:{login}"))
            if preferred:
                return preferred

    for entry in auth_tokens.values():
        tok = _pick_token(entry)
        if tok:
            return tok
    return None


def parse_copilot_user_entitlement(
    user_data: dict[str, Any],
) -> tuple[str | None, str | None, str, dict[str, Any]]:
    """Extract non-secret plan tier, plan key, validated API base, and quota summary."""
    raw_sku = user_data.get("access_type_sku")
    raw_plan = user_data.get("copilot_plan")
    plan_tier, plan_key = map_copilot_plan_tier(
        raw_sku if isinstance(raw_sku, str) else None,
        raw_plan if isinstance(raw_plan, str) else None,
    )

    api_base = _COPILOT_DEFAULT_API_BASE
    endpoints = user_data.get("endpoints")
    if isinstance(endpoints, dict):
        candidate = endpoints.get("api")
        if isinstance(candidate, str) and _is_official_copilot_host(candidate.strip()):
            api_base = candidate.strip().rstrip("/")

    safe_quota: dict[str, Any] = {}
    if isinstance(user_data.get("chat_enabled"), bool):
        safe_quota["chat_enabled"] = user_data["chat_enabled"]
    if isinstance(user_data.get("quota_reset_date"), str):
        safe_quota["quota_reset_date"] = user_data["quota_reset_date"]
    raw_snapshots = user_data.get("quota_snapshots")
    if isinstance(raw_snapshots, dict):
        quotas: dict[str, dict[str, Any]] = {}
        for qname, qval in raw_snapshots.items():
            if not isinstance(qval, dict):
                continue
            quotas[str(qname)] = {
                k: qval[k]
                for k in ("remaining", "entitlement", "percent_remaining", "unlimited")
                if k in qval
            }
        if quotas:
            safe_quota["quotas"] = quotas

    return plan_tier, plan_key, api_base, safe_quota


def parse_copilot_profile_cache(
    profile_dir: Path,
) -> tuple[str | None, str | None, str, dict[str, Any]]:
    """Safely parse Copilot's JSONC `cache/copilot-user-cache.json` for entitlement metadata."""
    cache_path = profile_dir / "cache" / "copilot-user-cache.json"
    if not cache_path.is_file() or cache_path.stat().st_size == 0:
        return None, None, _COPILOT_DEFAULT_API_BASE, {}
    try:
        data = json.loads(_strip_jsonc(cache_path.read_text(encoding="utf-8")))
    except Exception:
        return None, None, _COPILOT_DEFAULT_API_BASE, {}
    if not isinstance(data, dict):
        return None, None, _COPILOT_DEFAULT_API_BASE, {}

    user_cache = data.get("copilotUserCache")
    if not isinstance(user_cache, dict):
        return None, None, _COPILOT_DEFAULT_API_BASE, {}

    for entry in user_cache.values():
        if isinstance(entry, dict) and isinstance(entry.get("response"), dict):
            return parse_copilot_user_entitlement(entry["response"])
    return None, None, _COPILOT_DEFAULT_API_BASE, {}


def parse_copilot_models_payload(
    payload: Any,
    *,
    plan_key: str | None = None,
    source: str = "live_api",
) -> list[ModelOption]:
    """Parse live Copilot `/models` payload keeping only chat models unlocked for `plan_key`."""
    raw_items = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(raw_items, list):
        return []

    seen: set[str] = set()
    options: list[ModelOption] = []
    norm_plan_key = plan_key.lower() if isinstance(plan_key, str) and plan_key.strip() else None

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid or mid in seen or mid.endswith("-free-auto"):
            continue

        caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
        cap_type = caps.get("type")
        if cap_type is not None and str(cap_type).lower() != "chat":
            continue

        category = item.get("model_picker_category")
        if not bool(item.get("model_picker_enabled")) and not bool(category):
            continue

        policy = item.get("policy") if isinstance(item.get("policy"), dict) else {}
        if str(policy.get("state") or "").lower() == "disabled":
            continue

        billing = item.get("billing") if isinstance(item.get("billing"), dict) else {}
        restricted = billing.get("restricted_to")
        if isinstance(restricted, list) and restricted and norm_plan_key is not None:
            allowed_plans = {str(x).strip().lower() for x in restricted}
            if norm_plan_key not in allowed_plans:
                continue

        supports = caps.get("supports") if isinstance(caps.get("supports"), dict) else {}
        raw_efforts = supports.get("reasoning_effort") or item.get("supported_reasoning_efforts")
        efforts = _extract_efforts(raw_efforts)
        default_effort = (
            "medium" if "medium" in efforts else (efforts[0] if efforts else None)
        )
        badge = str(category).strip().title() if isinstance(category, str) and category else None

        seen.add(mid)
        options.append(
            normalize_model_option(
                mid,
                label=str(item.get("name") or mid),
                effort_levels=efforts,
                default_effort=default_effort,
                is_default=bool(item.get("is_chat_default")),
                badge=badge,
                source=source,
            )
        )
    return options


async def _sync_copilot_account(
    profile_dir: Path,
    *,
    network_config: NetworkConfig,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SyncCapabilitiesResult:
    """Live-sync GitHub Copilot subscription tier & unlocked chat models from official APIs."""
    plan_tier, plan_key, api_base, safe_quota = parse_copilot_profile_cache(profile_dir)
    usage_snapshot: dict[str, Any] = {
        "checked_at": utc_now().isoformat(),
        **safe_quota,
    }
    gh_token = extract_copilot_github_token(profile_dir)
    if not gh_token:
        usage_snapshot["note"] = (
            "No Copilot session found in profile. Sign in with Copilot CLI and click Sync."
        )
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=plan_tier,
            plan_source="unverified",
            models=[],
            usage_snapshot=usage_snapshot,
            detail=usage_snapshot["note"],
        )

    kwargs = get_httpx_client_kwargs(network_config)
    kwargs["timeout"] = 10.0
    kwargs["follow_redirects"] = False
    if transport is not None:
        kwargs.pop("proxy", None)
        kwargs["transport"] = transport

    try:
        async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
            user_resp = await client.get(
                _COPILOT_USER_URL,
                headers={
                    "Authorization": f"token {gh_token}",
                    "Accept": "application/json",
                    "User-Agent": "GithubCopilot/1.0",
                    "Editor-Version": "copilot-cli/1.0.109",
                },
            )
            if user_resp.status_code == 200:
                user_json = user_resp.json()
                if isinstance(user_json, dict):
                    (
                        live_tier,
                        live_key,
                        live_api_base,
                        live_quota,
                    ) = parse_copilot_user_entitlement(user_json)
                    plan_tier = live_tier or plan_tier
                    plan_key = live_key or plan_key
                    api_base = live_api_base or api_base
                    usage_snapshot.update(live_quota)
            elif user_resp.status_code in (401, 403):
                note = f"Copilot session rejected by GitHub (HTTP {user_resp.status_code})."
                usage_snapshot["note"] = note
                return SyncCapabilitiesResult(
                    ok=False,
                    plan_tier=plan_tier,
                    plan_source="unverified",
                    models=[],
                    usage_snapshot=usage_snapshot,
                    detail=note,
                )

            if not _is_official_copilot_host(api_base):
                note = "Blocked non-official Copilot API host."
                usage_snapshot["note"] = note
                return SyncCapabilitiesResult(
                    ok=False,
                    plan_tier=plan_tier,
                    plan_source="unverified",
                    models=[],
                    usage_snapshot=usage_snapshot,
                    detail=note,
                )

            models_resp = await client.get(
                f"{api_base.rstrip('/')}/models",
                headers={
                    "Authorization": f"Bearer {gh_token}",
                    "Accept": "application/json",
                    "X-GitHub-Api-Version": "2025-05-01",
                    "Copilot-Integration-Id": "copilot-developer-cli",
                    "Editor-Version": "copilot-cli/1.0.109",
                    "User-Agent": "GithubCopilot/1.0",
                },
            )
            if models_resp.status_code >= 400:
                note = (
                    f"Copilot /models returned HTTP {models_resp.status_code}: "
                    f"{sanitize_outbound_error(models_resp.reason_phrase or 'error')}"
                )
                usage_snapshot["note"] = note
                return SyncCapabilitiesResult(
                    ok=False,
                    plan_tier=plan_tier,
                    plan_source="unverified",
                    models=[],
                    usage_snapshot=usage_snapshot,
                    detail=note,
                )

            models_payload = models_resp.json()
            models = parse_copilot_models_payload(
                models_payload,
                plan_key=plan_key,
                source="live_api",
            )
    except Exception as exc:
        note = f"Copilot live sync failed: {sanitize_outbound_error(str(exc))}"
        usage_snapshot["note"] = note
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=plan_tier,
            plan_source="unverified",
            models=[],
            usage_snapshot=usage_snapshot,
            detail=note,
        )

    if plan_tier:
        usage_snapshot["plan_label"] = plan_tier
    if not models:
        note = "Copilot API returned no unlocked chat models for this subscription."
        usage_snapshot["note"] = note
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=plan_tier,
            plan_source="unverified",
            models=[],
            usage_snapshot=usage_snapshot,
            detail=note,
        )

    return SyncCapabilitiesResult(
        ok=True,
        plan_tier=plan_tier,
        plan_source="live_api",
        models=models,
        usage_snapshot=usage_snapshot,
        detail=(
            f"Synced {len(models)} live unlocked model(s) from GitHub Copilot"
            f"{f' ({plan_tier})' if plan_tier else ''}."
        ),
    )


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
    timeout: float = 15.0,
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
            plan_tier=None,
            plan_source="unverified",
            models=[],
            usage_snapshot={"checked_at": utc_now().isoformat(), "note": str(exc)},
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
        detail = f"Failed fetching /models: {error or 'connection error'}"
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=_infer_gateway_tier(provider, resolved_base),
            plan_source="unverified",
            models=[],
            usage_snapshot={"checked_at": utc_now().isoformat(), "note": detail},
            detail=detail,
        )

    if response.status_code >= 400:
        detail = (
            f"HTTP {response.status_code}: "
            f"{sanitize_outbound_error(response.text or response.reason_phrase)}"
        )
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=_infer_gateway_tier(provider, resolved_base),
            plan_source="unverified",
            models=[],
            usage_snapshot={"checked_at": utc_now().isoformat(), "note": detail},
            detail=detail,
        )

    try:
        data = response.json()
    except Exception:
        detail = "Invalid JSON returned by /models endpoint."
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=_infer_gateway_tier(provider, resolved_base),
            plan_source="unverified",
            models=[],
            usage_snapshot={"checked_at": utc_now().isoformat(), "note": detail},
            detail=detail,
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
        efforts: list[str] = []
        if isinstance(item, dict):
            mid = str(item.get("id") or item.get("name") or "").strip().removeprefix("models/")
            raw_label = item.get("displayName") or item.get("display_name")
            if isinstance(raw_label, str) and raw_label.strip():
                label = raw_label.strip()
            efforts = _extract_efforts(
                item.get("supported_reasoning_efforts") or item.get("effort_levels")
            )
        elif isinstance(item, str):
            mid = item.strip().removeprefix("models/")
        if not mid or mid in seen:
            continue
        seen.add(mid)
        models.append(
            normalize_model_option(
                mid,
                label=label,
                effort_levels=efforts,
                is_default=(mid == credentials.get("default_model")),
                source="live_api",
            )
        )

    if models and not any(m.is_default for m in models):
        models[0] = models[0].model_copy(update={"is_default": True})

    tier = _infer_gateway_tier(provider, resolved_base)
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
) -> SyncCapabilitiesResult:
    """Strictly auto-detect real plan tier, unlocked models, and efforts for one Account."""
    provider = account.provider.value
    if account.provider == ProviderType.MOCK:
        tier, models = _mock_models()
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
    usage_snapshot: dict[str, Any] = {"checked_at": utc_now().isoformat()}

    # 1. Antigravity (`agy models` + `agy usage --json`)
    if provider == "antigravity":
        rc, out, err = await _run_cli_probe(
            ["agy", "models"],
            profile_dir=profile_dir,
            network_config=network_config,
        )
        detected_tier: str | None = None
        if rc == 0:
            parsed_models = parse_agy_models_output(out)
            usage_rc, usage_out, _ = await _run_cli_probe(
                ["agy", "usage", "--json"],
                profile_dir=profile_dir,
                network_config=network_config,
                timeout=10.0,
            )
            if usage_rc == 0 and usage_out.strip():
                detected_tier, safe_usage = parse_agy_usage_json(usage_out)
                usage_snapshot.update(safe_usage)
            if parsed_models:
                if detected_tier:
                    usage_snapshot["plan_label"] = detected_tier
                return SyncCapabilitiesResult(
                    ok=True,
                    plan_tier=detected_tier,
                    plan_source="cli_probe",
                    models=parsed_models,
                    usage_snapshot=usage_snapshot,
                    detail=f"Synced {len(parsed_models)} live model(s) via `agy models`.",
                )
            note = "Run Sync after signing in to Antigravity to fetch live models."
        else:
            note = sanitize_outbound_error(err or "agy models unavailable")
        usage_snapshot["note"] = note
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=detected_tier,
            plan_source="unverified",
            models=[],
            usage_snapshot=usage_snapshot,
            detail=note,
        )

    # 2. Codex (`auth.json` non-secret plan claim + authenticated cache refresh + cache file)
    if provider == "codex" and profile_dir is not None:
        auth_path = profile_dir / "codex" / "auth.json"
        cache_path = profile_dir / "codex" / "models_cache.json"
        has_auth, detected_tier, auth_meta = extract_codex_plan_from_auth(auth_path)
        usage_snapshot.update(auth_meta)

        if not has_auth:
            note = "Run Sync after signing in to Codex to fetch live models from this account."
            usage_snapshot["note"] = note
            return SyncCapabilitiesResult(
                ok=False,
                plan_tier=None,
                plan_source="unverified",
                models=[],
                usage_snapshot=usage_snapshot,
                detail=note,
            )

        prev_mtime = cache_path.stat().st_mtime if cache_path.is_file() else 0.0
        probe_rc, _, _ = await _run_cli_probe(
            ["codex", "debug", "models"],
            profile_dir=profile_dir,
            network_config=network_config,
        )
        new_mtime = cache_path.stat().st_mtime if cache_path.is_file() else 0.0
        refreshed_live = probe_rc == 0 and new_mtime > prev_mtime

        # ALWAYS read `models_cache.json`, never raw stdout (unauth stdout leaks bundled catalog).
        source = "cli_probe" if refreshed_live else "profile_cache"
        cached = parse_codex_models_cache(cache_path, source=source)
        if cached:
            if detected_tier:
                usage_snapshot["plan_label"] = detected_tier
            usage_snapshot["source_file"] = "codex/models_cache.json"
            return SyncCapabilitiesResult(
                ok=True,
                plan_tier=detected_tier,
                plan_source=source,
                models=cached,
                usage_snapshot=usage_snapshot,
                detail=(
                    f"Synced {len(cached)} unlocked model(s) from Codex"
                    f"{f' ({detected_tier})' if detected_tier else ''}."
                ),
            )

        note = "No Codex model cache found yet. Run Sync after completing Codex login."
        usage_snapshot["note"] = note
        return SyncCapabilitiesResult(
            ok=False,
            plan_tier=detected_tier,
            plan_source="unverified",
            models=[],
            usage_snapshot=usage_snapshot,
            detail=note,
        )

    # 3. GitHub Copilot (live entitlement + official /models endpoint using isolated profile token)
    if provider == "copilot" and profile_dir is not None:
        return await _sync_copilot_account(
            profile_dir,
            network_config=network_config,
            transport=transport,
        )

    note = (
        "Live model discovery is not available for this CLI provider; "
        "execution uses the CLI default model."
    )
    usage_snapshot["note"] = note
    return SyncCapabilitiesResult(
        ok=False,
        plan_tier=None,
        plan_source="unverified",
        models=[],
        usage_snapshot=usage_snapshot,
        detail=note,
    )
