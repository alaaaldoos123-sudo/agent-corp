"""Safe async subprocess adapter for local authenticated CLI provider bridges."""

from __future__ import annotations

import asyncio
import contextlib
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
from app.providers.presets import build_isolated_env, resolve_host_binary, strip_ansi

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

    def _command_argv(self, prompt: str | None = None) -> tuple[list[str], bytes | None]:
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

    def _classify_failure(self, returncode: int, stderr_text: str, stdout_text: str) -> None:
        combined = f"{stderr_text}\n{stdout_text}".strip()
        snippet = combined[:400] if combined else f"CLI exited with status {returncode}."
        if _AUTH_ERROR_RE.search(combined):
            raise ProviderAuthError(
                f"CLI authentication error (exit {returncode}): {snippet}",
                provider=self._provider,
            )
        if _RATE_LIMIT_RE.search(combined):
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
    ) -> tuple[str, str]:
        """Read stdout/stderr concurrently and abort immediately if auth-required appears."""
        if stdin_bytes is not None and proc.stdin is not None:
            proc.stdin.write(stdin_bytes)
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                await proc.stdin.drain()
            proc.stdin.close()

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        auth_abort_event = asyncio.Event()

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
                cleaned_err = strip_ansi(b"".join(stderr_chunks).decode("utf-8", errors="replace"))
                if _AUTH_ERROR_RE.search(cleaned_err):
                    auth_abort_event.set()
                    break

        stdout_task = asyncio.create_task(_pump_stdout())
        stderr_task = asyncio.create_task(_pump_stderr())
        wait_task = asyncio.create_task(proc.wait())
        abort_task = asyncio.create_task(auth_abort_event.wait())

        try:
            done, pending = await asyncio.wait(
                [wait_task, abort_task],
                return_when=asyncio.FIRST_COMPLETED,
                timeout=self._timeout,
            )

            if auth_abort_event.is_set():
                await self._kill_process(proc)
                stderr_text = strip_ansi(
                    b"".join(stderr_chunks).decode("utf-8", errors="replace")
                ).strip()
                raise ProviderAuthError(
                    f"CLI authentication required: {stderr_text[:400]}",
                    provider=self._provider,
                )

            if not done:
                await self._kill_process(proc)
                stderr_text = strip_ansi(
                    b"".join(stderr_chunks).decode("utf-8", errors="replace")
                ).strip()
                if _AUTH_ERROR_RE.search(stderr_text):
                    raise ProviderAuthError(
                        f"CLI authentication required: {stderr_text[:400]}",
                        provider=self._provider,
                    )
                if _RATE_LIMIT_RE.search(stderr_text):
                    raise ProviderRateLimitError(
                        f"CLI rate limited before timeout: {stderr_text[:400]}",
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
        argv, stdin_bytes = self._command_argv(prompt=prompt)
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

        stdout_text, stderr_text = await self._read_streams_with_auth_abort(proc, stdin_bytes)

        if proc.returncode != 0:
            self._classify_failure(proc.returncode or 1, stderr_text, stdout_text)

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
