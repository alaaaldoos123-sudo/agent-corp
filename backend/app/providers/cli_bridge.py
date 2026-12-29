"""Safe async subprocess adapter for local authenticated CLI provider bridges."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from app.core.config import REPO_ROOT
from app.core.network import NetworkConfig, apply_network_env
from app.providers.base import (
    BaseProvider,
    HealthCheckResult,
    ProviderRequest,
    ProviderResponse,
    TokenUsage,
)
from app.providers.exceptions import (
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTransientError,
)
from app.providers.model_sync import validate_effort_level, validate_model_id
from app.providers.presets import build_isolated_env, resolve_host_binary, strip_ansi

logger = logging.getLogger(__name__)


def inject_cli_model_and_effort_flags(
    argv: list[str],
    *,
    provider: str,
    model: str | None,
    effort: str | None,
    force_flags: bool = False,
) -> list[str]:
    """Safely insert verified model/effort flags for `agy`, `codex`, and `copilot`.

    Flags verified from installed WSL CLI `--help` output:
    - `agy`: `--model <m> --effort <lvl>` BEFORE `-p` / `--print` / `--prompt`.
    - `codex exec`: `--model <m> --effort <lvl>` after exec flags, before trailing prompt / `-`.
    - `copilot`: `--model <m> --reasoning-effort <lvl>` BEFORE `-p` / `--prompt`.
    """
    safe_model = validate_model_id(model)
    safe_effort = validate_effort_level(effort)
    if not safe_model and not safe_effort:
        return list(argv)

    bin_name = Path(argv[0]).name.lower() if argv else ""
    prov_lower = provider.lower()
    is_agy = bin_name == "agy" or (force_flags and prov_lower == "antigravity")
    is_codex = bin_name == "codex" or (force_flags and prov_lower == "codex")
    is_copilot = bin_name == "copilot" or (force_flags and prov_lower == "copilot")

    if not (is_agy or is_codex or is_copilot):
        if safe_model or safe_effort:
            logger.debug(
                "Skipping CLI model/effort flags for custom binary '%s' (provider=%s).",
                bin_name,
                provider,
            )
        return list(argv)

    out = list(argv)
    flags_to_add: list[str] = []
    has_model_flag = any(tok in ("-m", "--model") or tok.startswith("--model=") for tok in out)
    has_effort_flag = any(
        tok in ("--effort", "--reasoning-effort")
        or tok.startswith("--effort=")
        or tok.startswith("--reasoning-effort=")
        for tok in out
    )

    if safe_model and not has_model_flag:
        flags_to_add.extend(["--model", safe_model])

    if safe_effort and not has_effort_flag:
        effort_flag = "--reasoning-effort" if is_copilot else "--effort"
        flags_to_add.extend([effort_flag, safe_effort])

    if not flags_to_add:
        return out

    if is_agy or is_copilot:
        for idx, token in enumerate(out):
            if token in ("-p", "--print", "--prompt"):
                return [*out[:idx], *flags_to_add, *out[idx:]]
    return [*out, *flags_to_add]

_RATE_LIMIT_RE = re.compile(
    r"(429|rate[_\s-]?limit|too many requests|quota exceeded|resource_exhausted|try again later)",
    re.IGNORECASE,
)
_AUTH_ERROR_RE = re.compile(
    r"(401|403|unauthorized|unauthenticated|authentication required|"
    r"please visit the url to log in|no authentication information found|"
    r"token expired|auth(?:entication)? expired|not logged in|run [`']?codex login|"
    r"login required|invalid api key|permission denied)",
    re.IGNORECASE,
)

# Only CLIs that genuinely block/hang awaiting interactive login get mid-stream abort.
# `codex` exits immediately with non-zero status on real auth failures and echoes prompts.
_EARLY_ABORT_PATTERNS: dict[str, re.Pattern[str]] = {
    "antigravity": re.compile(
        r"^\s*(?:error:\s*)?authentication required\.?\s*please visit the url to log in",
        re.IGNORECASE,
    ),
    "copilot": re.compile(
        r"^\s*error:\s*no authentication information found\.?",
        re.IGNORECASE,
    ),
}


def _filter_non_echoed_lines(text: str, prompt: str) -> str:
    """Drop stderr/stdout lines already present in the outgoing prompt (echo immunity)."""
    if not text:
        return ""
    if not prompt:
        return text
    prompt_lower = prompt.lower()
    kept: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        unquoted = stripped.lstrip(">| ").strip()
        if len(stripped) >= 6 and stripped.lower() in prompt_lower:
            continue
        if len(unquoted) >= 6 and unquoted.lower() in prompt_lower:
            continue
        kept.append(line)
    return "\n".join(kept)


def _matches_early_abort(provider: str, stderr_text: str, prompt: str) -> bool:
    """Return True only when a hanging CLI prints its anchored auth-required line un-echoed."""
    pattern = _EARLY_ABORT_PATTERNS.get(provider)
    if pattern is None:
        return False
    filtered = _filter_non_echoed_lines(stderr_text, prompt)
    if not filtered:
        return False
    return any(pattern.search(line) for line in filtered.splitlines())


def _format_prompt(request: ProviderRequest) -> str:
    """Format single- or multi-turn conversation messages cleanly for plain-text CLIs."""
    if len(request.messages) == 1:
        return request.messages[0].content
    sections = [
        f"### {msg.role.upper()}\n{msg.content}"
        for msg in request.messages
    ]
    return "\n\n".join(sections) + "\n\n### ASSISTANT\n"


class CLIBridgeProvider(BaseProvider):
    """Execute local CLI tools safely via `asyncio.create_subprocess_exec` (never shell=True)."""

    def __init__(
        self,
        *,
        provider: str = "cli_bridge",
        account_id: str | None = None,
        credentials: dict[str, Any] | None = None,
        timeout: float = 60.0,
        network_config: NetworkConfig | None = None,
    ) -> None:
        self._provider = provider
        self._account_id = account_id
        self._credentials = credentials or {}
        self._timeout = float(self._credentials.get("timeout_seconds") or timeout)
        self._network_config = network_config or NetworkConfig(mode="direct")

    @property
    def provider_name(self) -> str:
        return self._provider

    def _neutral_cwd(self) -> Path:
        """Return an empty sandbox directory so agentic CLIs cannot touch the host repo directly."""
        profile_dir_raw = self._credentials.get("profile_dir")
        if isinstance(profile_dir_raw, str) and profile_dir_raw.strip():
            cwd = Path(profile_dir_raw) / "sandbox_cwd"
        else:
            cwd = REPO_ROOT / "data" / "cli_sandbox_cwd"
        cwd.mkdir(parents=True, exist_ok=True)
        return cwd

    def _build_env(self) -> dict[str, str]:
        profile_dir_raw = self._credentials.get("profile_dir")
        if isinstance(profile_dir_raw, str) and profile_dir_raw.strip():
            env = build_isolated_env(
                Path(profile_dir_raw),
                network_config=self._network_config,
            )
        else:
            env = apply_network_env(dict(os.environ), self._network_config)

        extra_env = self._credentials.get("env")
        if isinstance(extra_env, dict):
            for key, value in extra_env.items():
                if isinstance(key, str) and value is not None:
                    env[key] = str(value)
        return env

    def _command_argv(
        self,
        prompt: str | None = None,
        *,
        model: str | None = None,
        effort: str | None = None,
    ) -> tuple[list[str], bytes | None]:
        raw_cmd = self._credentials.get("cli_command")
        if not isinstance(raw_cmd, list) or not raw_cmd:
            raise ProviderAuthError(
                "CLI bridge account is missing a non-empty `cli_command` list.",
                provider=self._provider,
            )

        argv = [str(part) for part in raw_cmd]
        # Resolve against host PATH + ~/.local/bin + ~/.npm-global/bin before isolating HOME.
        resolved = resolve_host_binary(argv[0])
        if resolved is None:
            raise ProviderAuthError(
                f"CLI executable '{argv[0]}' was not found or is not executable.",
                provider=self._provider,
            )
        argv[0] = resolved

        if prompt is None:
            return argv, None

        effective_model = model or (
            str(self._credentials["default_model"])
            if self._credentials.get("default_model")
            else None
        )
        try:
            argv = inject_cli_model_and_effort_flags(
                argv,
                provider=self._provider,
                model=effective_model,
                effort=effort,
            )
        except ValueError as exc:
            raise ProviderError(
                str(exc),
                provider=self._provider,
                status_code=400,
                retryable=False,
            ) from exc

        prompt_mode = str(self._credentials.get("prompt_mode") or "stdin").lower()
        if any("{prompt}" in part for part in argv):
            argv = [part.replace("{prompt}", prompt) for part in argv]
            return argv, None
        if prompt_mode == "arg":
            encoded_prompt = prompt.encode("utf-8")
            # Avoid Linux E2BIG when multi-step agent transcripts grow large on `codex exec`.
            if len(encoded_prompt) > 64_000 and Path(argv[0]).name == "codex":
                argv.append("-")
                return argv, encoded_prompt
            argv.append(prompt)
            return argv, None
        return argv, prompt.encode("utf-8")

    def _classify_failure(
        self,
        returncode: int,
        stderr_text: str,
        stdout_text: str,
        prompt: str = "",
    ) -> None:
        non_echoed_err = _filter_non_echoed_lines(stderr_text, prompt).strip()
        non_echoed_out = _filter_non_echoed_lines(stdout_text, prompt).strip()
        check_target = non_echoed_err if non_echoed_err else non_echoed_out
        snippet_source = non_echoed_err or non_echoed_out or stderr_text.strip() or stdout_text
        snippet = (
            snippet_source.strip()[:400]
            if snippet_source.strip()
            else f"CLI exited with status {returncode}."
        )
        if check_target and _AUTH_ERROR_RE.search(check_target):
            raise ProviderAuthError(
                f"CLI authentication error (exit {returncode}): {snippet}",
                provider=self._provider,
            )
        if check_target and _RATE_LIMIT_RE.search(check_target):
            raise ProviderRateLimitError(
                f"CLI rate limited (exit {returncode}): {snippet}",
                provider=self._provider,
            )
        raise ProviderError(
            f"CLI execution failed (exit {returncode}): {snippet}",
            provider=self._provider,
            status_code=502,
            retryable=False,
        )

    async def _kill_process(self, proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=2.0)

    async def _read_streams_with_auth_abort(
        self,
        proc: asyncio.subprocess.Process,
        stdin_bytes: bytes | None,
        prompt: str = "",
    ) -> tuple[str, str]:
        """Read stdout/stderr concurrently; abort early only for known hanging auth prompts."""
        if stdin_bytes is not None and proc.stdin is not None:
            proc.stdin.write(stdin_bytes)
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                await proc.stdin.drain()
            proc.stdin.close()

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        auth_abort_event = asyncio.Event()
        watch_early_abort = self._provider in _EARLY_ABORT_PATTERNS

        async def _pump_stdout() -> None:
            assert proc.stdout is not None
            while True:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                stdout_chunks.append(chunk)

        async def _pump_stderr() -> None:
            assert proc.stderr is not None
            while True:
                chunk = await proc.stderr.read(4096)
                if not chunk:
                    break
                stderr_chunks.append(chunk)
                if watch_early_abort:
                    cleaned_err = strip_ansi(
                        b"".join(stderr_chunks).decode("utf-8", errors="replace")
                    )
                    if _matches_early_abort(self._provider, cleaned_err, prompt):
                        auth_abort_event.set()
                        break

        stdout_task = asyncio.create_task(_pump_stdout())
        stderr_task = asyncio.create_task(_pump_stderr())
        wait_task = asyncio.create_task(proc.wait())
        abort_task = asyncio.create_task(auth_abort_event.wait())

        try:
            done, _pending = await asyncio.wait(
                [wait_task, abort_task],
                return_when=asyncio.FIRST_COMPLETED,
                timeout=self._timeout,
            )

            if auth_abort_event.is_set():
                await self._kill_process(proc)
                stderr_text = strip_ansi(
                    b"".join(stderr_chunks).decode("utf-8", errors="replace")
                ).strip()
                filtered_err = _filter_non_echoed_lines(stderr_text, prompt).strip() or stderr_text
                raise ProviderAuthError(
                    f"CLI authentication required: {filtered_err[:400]}",
                    provider=self._provider,
                )

            if not done:
                await self._kill_process(proc)
                stderr_text = strip_ansi(
                    b"".join(stderr_chunks).decode("utf-8", errors="replace")
                ).strip()
                non_echoed_err = _filter_non_echoed_lines(stderr_text, prompt).strip()
                if non_echoed_err and _AUTH_ERROR_RE.search(non_echoed_err):
                    raise ProviderAuthError(
                        f"CLI authentication required: {non_echoed_err[:400]}",
                        provider=self._provider,
                    )
                if non_echoed_err and _RATE_LIMIT_RE.search(non_echoed_err):
                    raise ProviderRateLimitError(
                        f"CLI rate limited before timeout: {non_echoed_err[:400]}",
                        provider=self._provider,
                    )
                raise ProviderTransientError(
                    f"CLI command timed out after {self._timeout:.1f}s.",
                    provider=self._provider,
                )

            abort_task.cancel()
            with contextlib.suppress(TimeoutError, Exception):
                await asyncio.wait_for(
                    asyncio.gather(stdout_task, stderr_task, return_exceptions=True),
                    timeout=2.0,
                )
        finally:
            for task in (stdout_task, stderr_task, wait_task, abort_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(
                stdout_task, stderr_task, wait_task, abort_task, return_exceptions=True
            )

        stdout_text = strip_ansi(b"".join(stdout_chunks).decode("utf-8", errors="replace")).strip()
        stderr_text = strip_ansi(b"".join(stderr_chunks).decode("utf-8", errors="replace")).strip()
        return stdout_text, stderr_text

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        prompt = _format_prompt(request)
        argv, stdin_bytes = self._command_argv(
            prompt=prompt,
            model=request.model,
            effort=request.effort,
        )
        env = self._build_env()

        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                # Use DEVNULL in arg mode so `codex exec` never blocks waiting on stdin EOF.
                stdin=(
                    asyncio.subprocess.PIPE
                    if stdin_bytes is not None
                    else asyncio.subprocess.DEVNULL
                ),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=str(self._neutral_cwd()),
            )
        except OSError as exc:
            raise ProviderError(
                f"Failed to launch CLI executable: {exc}",
                provider=self._provider,
            ) from exc

        stdout_text, stderr_text = await self._read_streams_with_auth_abort(
            proc, stdin_bytes, prompt
        )

        if proc.returncode != 0:
            self._classify_failure(proc.returncode or 1, stderr_text, stdout_text, prompt)

        return ProviderResponse(
            content=stdout_text,
            model=request.model or str(self._credentials.get("default_model") or "cli"),
            provider=self._provider,
            account_id=self._account_id,
            usage=TokenUsage(),
            raw_metadata={"executable": Path(argv[0]).name, "returncode": proc.returncode},
        )

    async def detailed_health_check(self) -> HealthCheckResult:
        start = time.perf_counter()
        raw_cmd = self._credentials.get("health_command") or self._credentials.get("cli_command")
        if not isinstance(raw_cmd, list) or not raw_cmd:
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail="Missing `cli_command` configuration.",
            )

        executable = str(raw_cmd[0])
        resolved = resolve_host_binary(executable)
        if resolved is None:
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail=f"Executable '{executable}' not found in PATH or ~/.local/bin.",
            )

        health_cmd = self._credentials.get("health_command")
        if not (isinstance(health_cmd, list) and health_cmd):
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(
                ok=True,
                latency_ms=elapsed,
                detail=f"Executable available at {resolved}.",
            )

        argv = [resolved, *[str(part) for part in health_cmd[1:]]]
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._build_env(),
                cwd=str(self._neutral_cwd()),
            )
            stdout_raw, stderr_raw = await asyncio.wait_for(
                proc.communicate(),
                timeout=min(self._timeout, 10.0),
            )
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail="Health command timed out.",
            )
        except OSError as exc:
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail=f"Failed to execute health command: {exc}",
            )

        elapsed = round((time.perf_counter() - start) * 1000, 2)
        stdout_clean = strip_ansi(stdout_raw.decode("utf-8", errors="replace")).strip()
        stderr_clean = strip_ansi(stderr_raw.decode("utf-8", errors="replace")).strip()
        if proc.returncode != 0:
            detail = stderr_clean or stdout_clean or f"Exited with status {proc.returncode}"
            return HealthCheckResult(ok=False, latency_ms=elapsed, detail=detail[:250])

        version_line = stdout_clean.splitlines()
        detail = version_line[0][:200] if version_line else f"Executable healthy ({resolved})."
        return HealthCheckResult(ok=True, latency_ms=elapsed, detail=detail)

    async def health_check(self) -> bool:
        result = await self.detailed_health_check()
        return result.ok
