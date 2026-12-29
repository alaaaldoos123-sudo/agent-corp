"""Interactive PTY login session manager for browser OAuth and device-code CLI flows."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import fcntl
import json
import logging
import os
import pty
import re
import signal
import struct
import termios
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.network import NetworkConfig, NetworkManager
from app.core.security import CredentialEncryptor
from app.db.models import (
    Account,
    AccountIdentity,
    AccountPool,
    AccountPoolMember,
    AccountStatus,
    AuthType,
    PoolStrategy,
    utc_now,
)
from app.providers.model_sync import sync_account_capabilities
from app.providers.presets import (
    SERVICE_PRESETS,
    ServiceName,
    build_isolated_env,
    resolve_host_binary,
    strip_ansi,
)
from app.providers.router import SmartPoolRouter

logger = logging.getLogger(__name__)

LoginSessionStatus = Literal[
    "starting",
    "awaiting_user",
    "authenticated",
    "failed",
    "cancelled",
]

_AUTH_URL_RE = re.compile(r"https://[^\s\"'<>)\]]+")
# Match alphanumeric device codes like ABCD-1234 or WDJB-MJHT, avoiding pure numeric dates.
_DEVICE_CODE_RE = re.compile(r"\b(?=[A-Z0-9-]*[A-Z])([A-Z0-9]{4}-[A-Z0-9]{4,5})\b")
_TRAILING_URL_PUNCT = ".,;:!?'\")]}>"

_PRIORITY_AUTH_HOSTS = (
    "accounts.google.com",
    "github.com/login/device",
    "auth.openai.com",
    "chatgpt.com/codex/device",
    "chatgpt.com/auth",
    "login.microsoftonline.com",
)
_PRIORITY_AUTH_PATHS = ("/oauth", "/device", "/login", "/authorize")
_DOCS_IGNORE_MARKERS = ("docs.github.com", "developers.openai.com", "/docs/", "/help/")


def _url_priority(url: str) -> int:
    lower = url.lower()
    if any(host in lower for host in _PRIORITY_AUTH_HOSTS):
        return 3
    if any(marker in lower for marker in _DOCS_IGNORE_MARKERS):
        return 0
    if any(token in lower for token in _PRIORITY_AUTH_PATHS):
        return 2
    return 1


def _extract_auth_url(text: str) -> tuple[str, int] | None:
    """Return the highest-priority `(clean_url, priority)` login/device URL from text."""
    best: tuple[str, int] | None = None
    for match in _AUTH_URL_RE.finditer(text):
        url = match.group(0).rstrip(_TRAILING_URL_PUNCT)
        if not url:
            continue
        score = _url_priority(url)
        if score == 0:
            # Skip documentation / help URLs so users never hit broken docs/login links.
            continue
        if best is None or score > best[1] or (score == best[1] and len(url) > len(best[0])):
            best = (url, score)
    return best


def diagnose_friendly_error(text: str) -> str | None:
    """Convert raw CLI/network failure stderr into a clear actionable user message."""
    lower = text.lower()
    if "proxyconnect" in lower or ("127.0.0.1:10808" in lower) or (
        "proxy" in lower and "connection refused" in lower
    ):
        return (
            "Connection blocked by a dead localhost proxy (e.g., 127.0.0.1:10808 inside WSL). "
            "Open Network settings in the top bar and switch to 'Direct' or 'Use Windows Proxy'."
        )
    if "connection refused" in lower:
        return (
            "Network connection was refused. Check your Network Mode in the top bar "
            "or confirm the target service is running."
        )
    if "no such host" in lower or "temporary failure in name resolution" in lower:
        return "DNS lookup failed inside WSL. Check internet access or switch Network Mode."
    if "unexpected argument" in lower:
        return (
            "The CLI rejected its arguments. Reset Advanced CLI Commands to defaults "
            "or quote arguments containing spaces."
        )
    if "timed out" in lower or "timeout" in lower:
        return "The login attempt timed out. Verify network access and try again."
    return None


def _extract_device_code(text: str) -> str | None:
    for match in _DEVICE_CODE_RE.finditer(text):
        candidate = match.group(1)
        if any(ch.isalpha() for ch in candidate):
            return candidate
    return None


@dataclass
class LoginSessionState:
    """In-memory runtime state of an active or recently finished PTY login flow."""

    session_id: str
    identity_id: str
    identity_slug: str
    identity_label: str
    profile_dir: Path
    service: ServiceName
    login_command: list[str]
    completion_command: list[str]
    prompt_mode: Literal["arg", "stdin"]
    status: LoginSessionStatus = "starting"
    auth_url: str | None = None
    auth_url_priority: int = 0
    device_code: str | None = None
    output_lines: deque[str] = field(default_factory=lambda: deque(maxlen=200))
    partial_line: str = ""
    error_message: str | None = None
    friendly_error: str | None = None
    created_account_id: str | None = None
    exit_code: int | None = None
    started_at: datetime = field(default_factory=utc_now)
    finished_at: datetime | None = None
    master_fd: int | None = None
    process: asyncio.subprocess.Process | None = None
    watcher_task: asyncio.Task[None] | None = None
    reader_task: asyncio.Task[None] | None = None
    data_queue: asyncio.Queue[bytes | None] = field(default_factory=asyncio.Queue)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    finalized_by_user: bool = False
    reader_registered: bool = False

    def append_chunk(self, chunk: str) -> None:
        cleaned = strip_ansi(chunk)
        if not cleaned:
            return
        combined = f"{self.partial_line}{cleaned}"
        parts = combined.split("\n")
        self.partial_line = parts.pop()
        for line in parts:
            stripped = line.rstrip()
            if stripped:
                self.output_lines.append(stripped)
                self._scan_tokens(stripped)
        if self.partial_line.strip():
            self._scan_tokens(self.partial_line)
        if self.status == "starting" and (
            self.auth_url or self.device_code or self.output_lines or self.partial_line.strip()
        ):
            self.status = "awaiting_user"

    def flush_partial(self) -> None:
        tail = self.partial_line.strip()
        if tail:
            self.output_lines.append(tail)
            self._scan_tokens(tail)
        self.partial_line = ""

    def _scan_tokens(self, text: str) -> None:
        found = _extract_auth_url(text)
        if found is not None:
            url, score = found
            if (
                self.auth_url is None
                or score > self.auth_url_priority
                or (
                    score == self.auth_url_priority
                    and url.startswith(self.auth_url)
                    and len(url) > len(self.auth_url)
                )
            ):
                self.auth_url = url
                self.auth_url_priority = score
        if self.device_code is None:
            code = _extract_device_code(text)
            if code:
                self.device_code = code

    def snapshot(self) -> dict[str, object]:
        lines = list(self.output_lines)
        if self.partial_line.strip():
            lines.append(self.partial_line.strip())
        return {
            "session_id": self.session_id,
            "identity_id": self.identity_id,
            "identity_label": self.identity_label,
            "service": self.service,
            "status": self.status,
            "auth_url": self.auth_url,
            "device_code": self.device_code,
            "output_lines": lines[-200:],
            "login_command": list(self.login_command),
            "completion_command": list(self.completion_command),
            "prompt_mode": self.prompt_mode,
            "created_account_id": self.created_account_id,
            "error_message": self.error_message,
            "friendly_error": self.friendly_error,
            "exit_code": self.exit_code,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class LoginSessionManager:
    """Manages interactive PTY CLI login sessions and provisions isolated Accounts."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        encryptor: CredentialEncryptor,
        pool_router: SmartPoolRouter,
        network_manager: NetworkManager | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._encryptor = encryptor
        self._pool_router = pool_router
        self._network_manager = network_manager
        self._sessions: dict[str, LoginSessionState] = {}

    def get_session(self, session_id: str) -> LoginSessionState | None:
        return self._sessions.get(session_id)

    async def start_session(
        self,
        *,
        identity_id: str,
        service: ServiceName,
        login_command: list[str] | None = None,
        completion_command: list[str] | None = None,
        prompt_mode: Literal["arg", "stdin"] | None = None,
    ) -> LoginSessionState:
        """Spawn a PTY-backed login CLI inside the identity's isolated environment."""
        preset = SERVICE_PRESETS[service]

        async with self._session_factory() as db:
            identity = await db.get(AccountIdentity, identity_id)
            if identity is None:
                raise LookupError(f"Identity '{identity_id}' was not found.")
            identity_slug = identity.slug
            identity_label = identity.label
            profile_dir = Path(identity.profile_dir)

        raw_login_cmd = (
            [str(part) for part in login_command if str(part).strip()]
            if login_command
            else list(preset.default_login_cmd)
        )
        if not raw_login_cmd:
            raise ValueError("Login command must be a non-empty list.")

        raw_completion_cmd = (
            [str(part) for part in completion_command if str(part).strip()]
            if completion_command
            else list(preset.default_completion_cmd)
        )
        effective_prompt_mode: Literal["arg", "stdin"] = (
            prompt_mode or preset.default_prompt_mode
        )

        # Resolve binary strictly from host PATH before isolating HOME.
        resolved_binary = resolve_host_binary(raw_login_cmd[0])
        if resolved_binary is None:
            raise ValueError(
                f"Executable '{raw_login_cmd[0]}' was not found. "
                f"Install hint: {preset.install_hint}"
            )
        exec_argv = [resolved_binary, *raw_login_cmd[1:]]
        net_cfg = (
            self._network_manager.get_config()
            if self._network_manager is not None
            else NetworkConfig(mode="direct")
        )
        isolated_env = build_isolated_env(profile_dir, network_config=net_cfg)

        master_fd, slave_fd = pty.openpty()
        # Use a wide PTY so long Google/OpenAI OAuth URLs never hard-wrap mid-URL.
        with contextlib.suppress(OSError):
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 4096, 0, 0))
        flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
        fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

        try:
            proc = await asyncio.create_subprocess_exec(
                *exec_argv,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=isolated_env,
                start_new_session=True,
                close_fds=True,
            )
        except Exception:
            os.close(slave_fd)
            os.close(master_fd)
            raise
        else:
            # Parent closes slave side immediately so child exit delivers EIO to master.
            os.close(slave_fd)

        session_id = str(uuid.uuid4())
        state = LoginSessionState(
            session_id=session_id,
            identity_id=identity_id,
            identity_slug=identity_slug,
            identity_label=identity_label,
            profile_dir=profile_dir,
            service=service,
            login_command=raw_login_cmd,
            completion_command=raw_completion_cmd,
            prompt_mode=effective_prompt_mode,
            master_fd=master_fd,
            process=proc,
        )
        self._sessions[session_id] = state

        loop = asyncio.get_running_loop()

        def _on_pty_readable() -> None:
            if state.master_fd is None:
                return
            try:
                data = os.read(state.master_fd, 4096)
            except BlockingIOError:
                return
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EBADF):
                    self._unregister_reader(state)
                    state.data_queue.put_nowait(None)
                    return
                self._unregister_reader(state)
                state.data_queue.put_nowait(None)
                return

            if not data:
                self._unregister_reader(state)
                state.data_queue.put_nowait(None)
                return
            state.data_queue.put_nowait(data)

        loop.add_reader(master_fd, _on_pty_readable)
        state.reader_registered = True
        state.reader_task = asyncio.create_task(self._consume_output(state))
        state.watcher_task = asyncio.create_task(self._watch_process(state))
        return state

    def _unregister_reader(self, state: LoginSessionState) -> None:
        if state.reader_registered and state.master_fd is not None:
            with contextlib.suppress(Exception):
                asyncio.get_running_loop().remove_reader(state.master_fd)
            state.reader_registered = False

    def _close_master_fd(self, state: LoginSessionState) -> None:
        self._unregister_reader(state)
        if state.master_fd is not None:
            fd = state.master_fd
            state.master_fd = None
            with contextlib.suppress(OSError):
                os.close(fd)

    async def _consume_output(self, state: LoginSessionState) -> None:
        while True:
            chunk = await state.data_queue.get()
            if chunk is None:
                state.flush_partial()
                break
            decoded = chunk.decode("utf-8", errors="replace")
            state.append_chunk(decoded)

    async def _terminate_process(self, state: LoginSessionState) -> None:
        proc = state.process
        if proc is None or proc.returncode is not None:
            self._close_master_fd(state)
            return

        with contextlib.suppress(ProcessLookupError, OSError):
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)

        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError, OSError):
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
        finally:
            self._close_master_fd(state)

    async def _watch_process(self, state: LoginSessionState) -> None:
        proc = state.process
        if proc is None:
            return
        returncode = await proc.wait()
        state.exit_code = returncode

        # Give reader task a moment to drain trailing PTY output.
        if state.reader_task is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(state.reader_task), timeout=0.4)
        self._close_master_fd(state)

        async with state.lock:
            if state.finalized_by_user or state.status in ("authenticated", "cancelled"):
                return
            state.flush_partial()
            if returncode == 0:
                account_id = await self._provision_account(state)
                state.created_account_id = account_id
                state.status = "authenticated"
                state.finished_at = utc_now()
                logger.info(
                    "Login session %s succeeded for identity '%s' (%s) -> account %s.",
                    state.session_id,
                    state.identity_slug,
                    state.service,
                    account_id,
                )
            else:
                state.status = "failed"
                state.finished_at = utc_now()
                last_lines = list(state.output_lines)[-4:]
                joined = " | ".join(last_lines)
                state.error_message = (
                    joined
                    if joined
                    else f"Login CLI exited with status {returncode}."
                )
                state.friendly_error = diagnose_friendly_error("\n".join(state.output_lines))

    async def send_input(
        self,
        session_id: str,
        text: str,
        *,
        append_newline: bool = True,
    ) -> LoginSessionState:
        """Write user input (e.g., verification code or Enter) into the live PTY."""
        state = self._sessions.get(session_id)
        if state is None:
            raise LookupError(f"Login session '{session_id}' was not found.")
        if state.status in ("authenticated", "cancelled", "failed") or state.master_fd is None:
            raise RuntimeError(f"Login session '{session_id}' is no longer active.")

        payload = f"{text}\n" if append_newline else text
        os.write(state.master_fd, payload.encode("utf-8"))
        return state

    async def confirm(self, session_id: str) -> LoginSessionState:
        """Manually confirm login completion, close the PTY, and provision the account."""
        state = self._sessions.get(session_id)
        if state is None:
            raise LookupError(f"Login session '{session_id}' was not found.")

        async with state.lock:
            if state.status == "authenticated" and state.created_account_id:
                return state
            state.finalized_by_user = True
            await self._terminate_process(state)
            account_id = await self._provision_account(state)
            state.created_account_id = account_id
            state.status = "authenticated"
            state.error_message = None
            state.finished_at = utc_now()
            return state

    async def cancel(self, session_id: str) -> LoginSessionState:
        """Cancel and cleanly terminate an interactive login session."""
        state = self._sessions.get(session_id)
        if state is None:
            raise LookupError(f"Login session '{session_id}' was not found.")

        async with state.lock:
            state.finalized_by_user = True
            if state.status not in ("authenticated", "failed"):
                state.status = "cancelled"
                state.finished_at = utc_now()
            await self._terminate_process(state)
            return state

    async def close_all(self) -> None:
        """Terminate all running PTY login sessions cleanly on application shutdown."""
        for state in list(self._sessions.values()):
            with contextlib.suppress(Exception):
                state.finalized_by_user = True
                await self._terminate_process(state)
            if state.watcher_task and not state.watcher_task.done():
                state.watcher_task.cancel()
            if state.reader_task and not state.reader_task.done():
                state.reader_task.cancel()

    async def _provision_account(self, state: LoginSessionState) -> str:
        """Create or reactivate the isolated CLI Bridge Account and attach default pools."""
        preset = SERVICE_PRESETS[state.service]
        creds_payload = {
            "cli_command": list(state.completion_command),
            "prompt_mode": state.prompt_mode,
            "profile_dir": str(state.profile_dir),
            "identity_slug": state.identity_slug,
        }
        encrypted = self._encryptor.encrypt_dict(creds_payload)

        async with self._session_factory() as db:
            account = await db.scalar(
                select(Account)
                .options(selectinload(Account.pool_memberships))
                .where(
                    Account.identity_id == state.identity_id,
                    Account.provider == preset.provider_type,
                )
            )
            if account is None:
                account = Account(
                    identity_id=state.identity_id,
                    label=f"{state.identity_label} ({state.service})",
                    provider=preset.provider_type,
                    auth_type=AuthType.CLI_BRIDGE,
                    encrypted_credentials=encrypted,
                    status=AccountStatus.ACTIVE,
                    cooldown_until=None,
                    max_concurrency=1,
                )
                db.add(account)
                await db.flush()
                await db.refresh(account, attribute_names=["pool_memberships"])
            else:
                account.auth_type = AuthType.CLI_BRIDGE
                account.encrypted_credentials = encrypted
                account.status = AccountStatus.ACTIVE
                account.cooldown_until = None

            target_pools = [preset.default_pool, "default"]
            existing_pool_rows = (
                await db.execute(select(AccountPool).where(AccountPool.name.in_(target_pools)))
            ).scalars().all()
            pools_by_name = {pool.name: pool for pool in existing_pool_rows}

            for pool_name in target_pools:
                if pool_name not in pools_by_name:
                    new_pool = AccountPool(
                        name=pool_name,
                        strategy=PoolStrategy.LEAST_BUSY,
                        description=f"Auto-created pool for {pool_name}.",
                    )
                    db.add(new_pool)
                    await db.flush()
                    pools_by_name[pool_name] = new_pool

            existing_member_pool_ids = {m.pool_id for m in account.pool_memberships}
            for pool_name in target_pools:
                pool = pools_by_name[pool_name]
                if pool.id not in existing_member_pool_ids:
                    db.add(
                        AccountPoolMember(
                            account_id=account.id,
                            pool_id=pool.id,
                            priority=100,
                        )
                    )

            await db.commit()
            account_id = account.id
            max_conc = account.max_concurrency

        self._pool_router.sync_account_limit(account_id, max_conc)
        # Trigger best-effort non-blocking model/plan sync right after login succeeds.
        try:
            net_cfg = (
                self._network_manager.get_config()
                if self._network_manager is not None
                else NetworkConfig(mode="direct")
            )
            asyncio.create_task(
                self._best_effort_post_login_sync(account_id, creds_payload, net_cfg)
            )
        except RuntimeError:
            pass
        return account_id

    async def _best_effort_post_login_sync(
        self,
        account_id: str,
        creds_payload: dict[str, object],
        net_cfg: NetworkConfig,
    ) -> None:
        try:
            async with self._session_factory() as db:
                acc = await db.get(Account, account_id)
                if acc is None:
                    return
                res = await sync_account_capabilities(
                    acc,
                    dict(creds_payload),
                    network_config=net_cfg,
                )
                acc.plan_tier = res.plan_tier
                acc.plan_source = res.plan_source
                acc.available_models_json = json.dumps([m.model_dump() for m in res.models])
                acc.usage_snapshot_json = (
                    json.dumps(res.usage_snapshot) if res.usage_snapshot else None
                )
                acc.models_synced_at = utc_now()
                await db.commit()
        except Exception:
            logger.debug("Post-login capability sync failed for %s.", account_id, exc_info=True)
