"""Safe async subprocess adapter for local authenticated CLI provider bridges."""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path
from typing import Any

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
    r"(401|403|unauthorized|unauthenticated|token expired|auth(?:entication)? expired|"
    r"not logged in|login required|invalid api key|permission denied)",
    re.IGNORECASE,
)


def _format_prompt(request: ProviderRequest) -> str:
    """Flatten normalized chat messages into a clean CLI prompt string."""
    if len(request.messages) == 1:
        return request.messages[0].content
    return "\n\n".join(f"[{msg.role.upper()}]\n{msg.content}" for msg in request.messages)


class CLIBridgeProvider(BaseProvider):
    """Execute local CLI tools safely via `asyncio.create_subprocess_exec` (never shell=True)."""

    def __init__(
        self,
        *,
        provider: str = "cli_bridge",
        account_id: str | None = None,
        credentials: dict[str, Any] | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._provider = provider
        self._account_id = account_id
        self._credentials = credentials or {}
        self._timeout = float(self._credentials.get("timeout_seconds") or timeout)

    @property
    def provider_name(self) -> str:
        return self._provider

    def _build_env(self) -> dict[str, str]:
        profile_dir_raw = self._credentials.get("profile_dir")
        if isinstance(profile_dir_raw, str) and profile_dir_raw.strip():
            env = build_isolated_env(Path(profile_dir_raw))
        else:
            env = dict(os.environ)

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
        # Resolve against host PATH BEFORE switching HOME to the identity profile dir.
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
            argv.append(prompt)
            return argv, None
        return argv, prompt.encode("utf-8")

    def _classify_failure(self, returncode: int, stderr_text: str, stdout_text: str) -> None:
        combined = f"{stderr_text}\n{stdout_text}".strip()
        snippet = combined[:400] if combined else f"CLI exited with status {returncode}."
        if _RATE_LIMIT_RE.search(combined):
            raise ProviderRateLimitError(
                f"CLI rate limited (exit {returncode}): {snippet}",
                provider=self._provider,
            )
        if _AUTH_ERROR_RE.search(combined):
            raise ProviderAuthError(
                f"CLI authentication error (exit {returncode}): {snippet}",
                provider=self._provider,
            )
        raise ProviderError(
            f"CLI execution failed (exit {returncode}): {snippet}",
            provider=self._provider,
            status_code=502,
            retryable=False,
        )

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        prompt = _format_prompt(request)
        argv, stdin_bytes = self._command_argv(prompt=prompt)
        env = self._build_env()

        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else None,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
        except OSError as exc:
            raise ProviderError(
                f"Failed to launch CLI executable: {exc}",
                provider=self._provider,
            ) from exc

        try:
            stdout_raw, stderr_raw = await asyncio.wait_for(
                proc.communicate(input=stdin_bytes),
                timeout=self._timeout,
            )
        except TimeoutError as exc:
            proc.kill()
            await proc.communicate()
            raise ProviderTransientError(
                f"CLI command timed out after {self._timeout:.1f}s.",
                provider=self._provider,
            ) from exc

        stdout_text = strip_ansi(stdout_raw.decode("utf-8", errors="replace")).strip()
        stderr_text = strip_ansi(stderr_raw.decode("utf-8", errors="replace")).strip()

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
                detail=f"Executable '{executable}' not found in PATH.",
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
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._build_env(),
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
