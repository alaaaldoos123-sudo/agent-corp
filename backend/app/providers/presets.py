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

from app.db.models import ProviderType

ServiceName = Literal["gemini", "codex", "copilot"]

_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_SINGLE_RE = re.compile(r"\x1b[@-Z\\-_]")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9]+")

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

_PROFILE_SUBDIRS = ("home", "config", "data", "cache", "codex", "gh", "gemini")


@dataclass(frozen=True, slots=True)
class ServicePreset:
    """Default CLI login/completion configuration for an account-authenticated service."""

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
    "gemini": ServicePreset(
        service="gemini",
        display_name="Gemini CLI",
        provider_type=ProviderType.GEMINI,
        default_pool="gemini-pool",
        default_login_cmd=("gemini",),
        default_completion_cmd=("gemini", "-p"),
        default_prompt_mode="arg",
        binary_candidates=("gemini",),
        install_hint="npm install -g @google/gemini-cli",
    ),
    "codex": ServicePreset(
        service="codex",
        display_name="Codex CLI (ChatGPT)",
        provider_type=ProviderType.CODEX,
        default_pool="codex-pool",
        default_login_cmd=("codex", "login", "--device-auth"),
        default_completion_cmd=("codex", "exec"),
        default_prompt_mode="arg",
        binary_candidates=("codex",),
        install_hint="npm install -g @openai/codex",
    ),
    "copilot": ServicePreset(
        service="copilot",
        display_name="GitHub / Copilot CLI",
        provider_type=ProviderType.COPILOT,
        default_pool="copilot-pool",
        default_login_cmd=("gh", "auth", "login", "--web", "--git-protocol", "https"),
        default_completion_cmd=("copilot", "-p"),
        default_prompt_mode="arg",
        binary_candidates=("copilot", "gh"),
        install_hint="sudo apt install gh  # or: npm install -g @github/copilot",
    ),
}

DEFAULT_POOLS: tuple[tuple[str, str], ...] = (
    ("default", "Default pool seeded automatically on startup."),
    ("gemini-pool", "Pool for Gemini CLI / API accounts."),
    ("codex-pool", "Pool for ChatGPT / Codex accounts."),
    ("copilot-pool", "Pool for GitHub Copilot accounts."),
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


def _host_search_path() -> str:
    """Return host PATH augmented with common user-local CLI bin directories."""
    existing = os.environ.get("PATH", "")
    parts = [p for p in existing.split(os.pathsep) if p]
    home = Path.home()
    extras = [
        str(home / ".local" / "bin"),
        str(home / ".npm-global" / "bin"),
    ]
    for extra in reversed(extras):
        if extra not in parts and Path(extra).is_dir():
            parts.insert(0, extra)
    return os.pathsep.join(parts)


def resolve_host_binary(executable: str) -> str | None:
    """Resolve an executable against host PATH BEFORE switching to an isolated HOME."""
    candidate = Path(executable)
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return shutil.which(executable, path=_host_search_path())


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
) -> dict[str, str]:
    """Build a strictly isolated subprocess environment for one AccountIdentity.

    Never inherits host API keys/tokens; keeps only safe locale/PATH/TLS/proxy variables
    and forces `BROWSER=echo` so WSL CLIs print OAuth URLs instead of hanging on xdg-open.
    """
    dirs = ensure_profile_dirs(profile_dir)
    source = base_env if base_env is not None else os.environ

    env: dict[str, str] = {}
    for key in _SAFE_HOST_ENV_KEYS:
        val = source.get(key)
        if val is not None:
            env[key] = str(val)

    # Ensure host user-local CLI bins remain resolvable under isolated HOME.
    if base_env is None:
        env["PATH"] = _host_search_path()

    env["HOME"] = str(dirs["home"])
    env["XDG_CONFIG_HOME"] = str(dirs["config"])
    env["XDG_DATA_HOME"] = str(dirs["data"])
    env["XDG_CACHE_HOME"] = str(dirs["cache"])
    env["CODEX_HOME"] = str(dirs["codex"])
    env["GH_CONFIG_DIR"] = str(dirs["gh"])
    env["GEMINI_CLI_HOME"] = str(dirs["gemini"])
    env["BROWSER"] = "echo"
    env["NO_COLOR"] = "1"
    env["CI"] = "0"
    return env


def inspect_cli_status() -> list[dict[str, Any]]:
    """Inspect installed CLI binaries for all supported interactive identity services."""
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
