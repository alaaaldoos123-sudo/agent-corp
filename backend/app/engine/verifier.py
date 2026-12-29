"""Safe allow-listed workspace verification checks executed without shell=True."""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_OUTPUT_CHARS = 16_000
DEFAULT_CHECK_TIMEOUT_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class CheckSpec:
    """Declarative specification for one allow-listed verification command."""

    check_id: str
    label: str
    command_display: str


ALLOWED_CHECKS: tuple[CheckSpec, ...] = (
    CheckSpec(
        check_id="git_status",
        label="Git Status",
        command_display="git status --short --branch",
    ),
    CheckSpec(
        check_id="git_diff_stat",
        label="Git Diff Summary",
        command_display="git diff --stat",
    ),
    CheckSpec(
        check_id="backend_ruff",
        label="Backend Ruff",
        command_display="ruff check app tests",
    ),
    CheckSpec(
        check_id="backend_pytest",
        label="Backend Pytest",
        command_display="pytest -q",
    ),
    CheckSpec(
        check_id="frontend_build",
        label="Frontend Build",
        command_display="npm run build",
    ),
)

_CHECK_INDEX: dict[str, CheckSpec] = {spec.check_id: spec for spec in ALLOWED_CHECKS}


def _resolve_python_tool(backend_dir: Path, tool_name: str) -> str | None:
    venv_candidate = backend_dir / ".venv" / "bin" / tool_name
    if venv_candidate.is_file() and os.access(venv_candidate, os.X_OK):
        return str(venv_candidate)
    return shutil.which(tool_name)


def _resolve_check_execution(
    root: Path,
    check_id: str,
) -> tuple[list[str] | None, Path | None, str | None]:
    """Return `(argv, cwd, unavailable_reason)` for an allow-listed check."""
    if check_id not in _CHECK_INDEX:
        raise ValueError(f"Unknown verification check '{check_id}'.")

    if check_id == "git_status":
        if not (root / ".git").exists():
            return None, None, "No .git repository detected."
        git_bin = shutil.which("git")
        if not git_bin:
            return None, None, "git executable not found."
        return [git_bin, "status", "--short", "--branch"], root, None

    if check_id == "git_diff_stat":
        if not (root / ".git").exists():
            return None, None, "No .git repository detected."
        git_bin = shutil.which("git")
        if not git_bin:
            return None, None, "git executable not found."
        return [git_bin, "diff", "--stat"], root, None

    if check_id == "backend_ruff":
        backend_dir = root / "backend"
        if not backend_dir.is_dir():
            return None, None, "No backend/ directory detected."
        ruff_bin = _resolve_python_tool(backend_dir, "ruff")
        if not ruff_bin:
            return None, None, "ruff executable not found."
        return [ruff_bin, "check", "app", "tests"], backend_dir, None

    if check_id == "backend_pytest":
        backend_dir = root / "backend"
        if not backend_dir.is_dir():
            return None, None, "No backend/ directory detected."
        pytest_bin = _resolve_python_tool(backend_dir, "pytest")
        if not pytest_bin:
            return None, None, "pytest executable not found."
        return [pytest_bin, "-q"], backend_dir, None

    if check_id == "frontend_build":
        frontend_dir = root / "frontend"
        if not (frontend_dir / "package.json").is_file():
            return None, None, "No frontend/package.json detected."
        npm_bin = shutil.which("npm")
        if not npm_bin:
            return None, None, "npm executable not found."
        return [npm_bin, "run", "build"], frontend_dir, None

    raise ValueError(f"Unsupported verification check '{check_id}'.")


def list_available_checks(root: Path) -> list[dict[str, Any]]:
    """Return metadata and live availability for every allow-listed verification check."""
    checks: list[dict[str, Any]] = []
    for spec in ALLOWED_CHECKS:
        argv, _cwd, reason = _resolve_check_execution(root, spec.check_id)
        checks.append(
            {
                "check_id": spec.check_id,
                "label": spec.label,
                "command_display": spec.command_display,
                "available": argv is not None,
                "reason": reason,
            }
        )
    return checks


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + "\n... [output truncated]"


def _safe_env() -> dict[str, str]:
    allowed_keys = (
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "TERM",
        "USER",
        "TMPDIR",
        "VIRTUAL_ENV",
        "NODE_ENV",
    )
    env = {k: os.environ[k] for k in allowed_keys if k in os.environ}
    env.setdefault("NO_COLOR", "1")
    return env


async def run_workspace_check(
    root: Path,
    check_id: str,
    *,
    timeout: float = DEFAULT_CHECK_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Execute one allow-listed verification command safely via create_subprocess_exec."""
    spec = _CHECK_INDEX.get(check_id)
    if spec is None:
        raise ValueError(f"Unknown verification check '{check_id}'.")

    argv, cwd, reason = _resolve_check_execution(root, check_id)
    if argv is None or cwd is None:
        raise ValueError(reason or f"Check '{check_id}' is unavailable in this workspace.")

    start = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_safe_env(),
    )

    try:
        stdout_raw, stderr_raw = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        exit_code = int(proc.returncode or 0)
        stdout_text = stdout_raw.decode("utf-8", errors="replace")
        stderr_text = stderr_raw.decode("utf-8", errors="replace")
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        exit_code = -1
        stdout_text = ""
        stderr_text = f"Verification check timed out after {timeout:.0f}s."

    duration_ms = round((time.perf_counter() - start) * 1000, 2)
    return {
        "check_id": spec.check_id,
        "command_display": spec.command_display,
        "exit_code": exit_code,
        "stdout_excerpt": _truncate(stdout_text.strip()),
        "stderr_excerpt": _truncate(stderr_text.strip()),
        "duration_ms": duration_ms,
    }
