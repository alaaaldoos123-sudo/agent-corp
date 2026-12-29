"""Smart multi-mode account pool router with concurrency limiting and auto-failover."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.security import CredentialEncryptor
from app.db.models import (
    Account,
    AccountPool,
    AccountPoolMember,
    AccountStatus,
    AccountUsageLog,
    PoolStrategy,
    utc_now,
)
from app.providers.base import (
    BasePoolRouter,
    FailoverTraceEvent,
    HealthCheckResult,
    ProviderRequest,
    RoutedResponse,
)
from app.providers.exceptions import (
    PoolExhaustedError,
    PoolNotFoundError,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTransientError,
)
from app.providers.model_sync import parse_stored_models
from app.providers.registry import ProviderRegistry

logger = logging.getLogger(__name__)


def _as_utc(dt: datetime | None) -> datetime | None:
    """Normalize naive SQLite datetimes to timezone-aware UTC before comparisons."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _truncate_error(message: str | None) -> str | None:
    if message is None:
        return None
    cleaned = message.strip()
    return cleaned[:500] if cleaned else None


def _summarize_failover_trace(trace: list[FailoverTraceEvent]) -> str:
    """Build a concise human-readable root-cause summary from failover trace events."""
    if not trace:
        return ""
    failure_events = [ev for ev in trace if ev.account_label]
    last = failure_events[-1] if failure_events else trace[-1]
    if last.account_label:
        prov = f" ({last.provider})" if last.provider else ""
        return f"Last attempt: {last.account_label}{prov} -> {last.detail}"
    return f"Reason: {last.detail}"


@dataclass(slots=True)
class _AccountSlot:
    """In-memory candidate snapshot decoupled from any active SQLAlchemy session."""

    account_id: str
    label: str
    provider: str
    max_concurrency: int
    last_used_at: datetime | None
    priority: int
    added_at: datetime
    account_obj: Account
    credentials: dict[str, Any]
    available_model_ids: set[str]


@dataclass(slots=True)
class _PoolSnapshot:
    """In-memory snapshot of a pool and its eligible active candidates."""

    name: str
    strategy: PoolStrategy
    fallback_pool_name: str | None
    candidates: list[_AccountSlot]


class SmartPoolRouter(BasePoolRouter):
    """Routes inference requests across AccountPools supporting all 3 operating modes.

    - Mode 1 (Single Account, Parallel): per-account `asyncio.Semaphore(max_concurrency)`
      queues concurrent calls cleanly without dropping or overwhelming upstream providers.
    - Mode 2 (Multi-Account, Single Provider): distributes work via `round_robin`,
      `least_busy`, or `failover`/`priority` with automatic jittered cooldown failover.
    - Mode 3 (Multi-Account, Multi-Provider): chains across `fallback_pool_name` with
      cycle detection when a primary role pool is exhausted.
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        encryptor: CredentialEncryptor,
        registry: ProviderRegistry,
        default_cooldown_seconds: int = 60,
        default_timeout_seconds: float = 60.0,
    ) -> None:
        self._session_factory = session_factory
        self._encryptor = encryptor
        self._registry = registry
        self._default_cooldown_seconds = max(1, default_cooldown_seconds)
        self._default_timeout_seconds = default_timeout_seconds

        self._state_lock = asyncio.Lock()
        self._in_flight: dict[str, int] = {}
        self._semaphores: dict[str, tuple[int, asyncio.Semaphore]] = {}
        self._rr_cursors: dict[str, int] = {}

    def get_in_flight(self, account_id: str) -> int:
        """Return live count of requests currently assigned to or executing on an account."""
        return self._in_flight.get(account_id, 0)

    def sync_account_limit(self, account_id: str, max_concurrency: int) -> None:
        """Refresh an account's concurrency semaphore after configuration updates."""
        limit = max(1, max_concurrency)
        existing = self._semaphores.get(account_id)
        if existing is None or existing[0] != limit:
            self._semaphores[account_id] = (limit, asyncio.Semaphore(limit))

    def _get_semaphore(self, account_id: str, max_concurrency: int) -> asyncio.Semaphore:
        limit = max(1, max_concurrency)
        existing = self._semaphores.get(account_id)
        if existing is None or existing[0] != limit:
            sem = asyncio.Semaphore(limit)
            self._semaphores[account_id] = (limit, sem)
            return sem
        return existing[1]

    def _decrypt_credentials(self, encrypted_credentials: str | None) -> dict[str, Any]:
        if not encrypted_credentials:
            return {}
        return self._encryptor.decrypt_dict(encrypted_credentials)

    async def _load_pool_snapshot(
        self,
        pool_name: str,
        trace: list[FailoverTraceEvent],
    ) -> _PoolSnapshot:
        """Load a pool, auto-recover expired cooldowns, and detach eligible account snapshots."""
        now = utc_now()
        recovered = False

        async with self._session_factory() as session:
            pool = await session.scalar(
                select(AccountPool)
                .options(
                    selectinload(AccountPool.memberships).selectinload(AccountPoolMember.account)
                )
                .where(AccountPool.name == pool_name)
            )
            if pool is None:
                raise PoolNotFoundError(pool_name)

            eligible: list[_AccountSlot] = []
            for membership in pool.memberships:
                account = membership.account
                if account.status == AccountStatus.COOLDOWN:
                    cooldown_until = _as_utc(account.cooldown_until)
                    if cooldown_until is not None and cooldown_until <= now:
                        account.status = AccountStatus.ACTIVE
                        account.cooldown_until = None
                        account.last_error = None
                        recovered = True
                        trace.append(
                            FailoverTraceEvent(
                                pool_name=pool.name,
                                account_id=account.id,
                                account_label=account.label,
                                provider=account.provider.value,
                                event="cooldown_recovered",
                                detail="Cooldown elapsed; account restored to active.",
                            )
                        )
                        logger.info(
                            "Auto-recovered account '%s' (%s) from cooldown.",
                            account.label,
                            account.id,
                        )

                if account.status != AccountStatus.ACTIVE:
                    continue

                try:
                    credentials = self._decrypt_credentials(account.encrypted_credentials)
                except Exception as exc:
                    trace.append(
                        FailoverTraceEvent(
                            pool_name=pool.name,
                            account_id=account.id,
                            account_label=account.label,
                            provider=account.provider.value,
                            event="decrypt_error",
                            detail=f"Could not decrypt credentials: {exc}",
                        )
                    )
                    continue

                available_model_ids = {
                    m.id for m in parse_stored_models(account.available_models_json)
                }
                eligible.append(
                    _AccountSlot(
                        account_id=account.id,
                        label=account.label,
                        provider=account.provider.value,
                        max_concurrency=max(1, account.max_concurrency),
                        last_used_at=_as_utc(account.last_used_at),
                        priority=membership.priority,
                        added_at=_as_utc(membership.added_at) or now,
                        account_obj=account,
                        credentials=credentials,
                        available_model_ids=available_model_ids,
                    )
                )

            if recovered:
                await session.commit()

            return _PoolSnapshot(
                name=pool.name,
                strategy=pool.strategy,
                fallback_pool_name=pool.fallback_pool_name,
                candidates=eligible,
            )

    def _select_candidate(
        self,
        pool_name: str,
        strategy: PoolStrategy,
        candidates: list[_AccountSlot],
        attempted_ids: set[str],
    ) -> _AccountSlot | None:
        """Pick the next eligible candidate according to pool strategy (caller holds lock)."""
        remaining = [slot for slot in candidates if slot.account_id not in attempted_ids]
        if not remaining:
            return None

        if strategy == PoolStrategy.ROUND_ROBIN:
            ordered = sorted(candidates, key=lambda s: (s.priority, s.account_id))
            total = len(ordered)
            start_idx = self._rr_cursors.get(pool_name, 0) % total
            for offset in range(total):
                idx = (start_idx + offset) % total
                slot = ordered[idx]
                if slot.account_id not in attempted_ids:
                    self._rr_cursors[pool_name] = (idx + 1) % total
                    return slot
            return None

        if strategy == PoolStrategy.LEAST_BUSY:
            epoch_min = datetime.fromtimestamp(0, tz=UTC)
            return min(
                remaining,
                key=lambda s: (
                    self._in_flight.get(s.account_id, 0),
                    s.last_used_at or epoch_min,
                    s.priority,
                    s.account_id,
                ),
            )

        # FAILOVER / PRIORITY: strictly lowest priority value, then earliest membership.
        return min(remaining, key=lambda s: (s.priority, s.added_at, s.account_id))

    async def _mark_account_used(self, account_id: str) -> None:
        async with self._session_factory() as session:
            account = await session.get(Account, account_id)
            if account is not None:
                account.last_used_at = utc_now()
                account.last_error = None
                await session.commit()

    async def _persist_last_error(self, account_id: str, last_error: str) -> None:
        async with self._session_factory() as session:
            account = await session.get(Account, account_id)
            if account is not None:
                account.last_error = _truncate_error(last_error)
                await session.commit()

    async def _persist_cooldown(
        self,
        account_id: str,
        seconds: float,
        last_error: str | None = None,
    ) -> datetime:
        cooldown_until = utc_now() + timedelta(seconds=max(0.5, seconds))
        async with self._session_factory() as session:
            account = await session.get(Account, account_id)
            if account is not None:
                account.status = AccountStatus.COOLDOWN
                account.cooldown_until = cooldown_until
                if last_error is not None:
                    account.last_error = _truncate_error(last_error)
                await session.commit()
        return cooldown_until

    async def _persist_expired(self, account_id: str, last_error: str | None = None) -> None:
        async with self._session_factory() as session:
            account = await session.get(Account, account_id)
            if account is not None:
                account.status = AccountStatus.EXPIRED
                account.cooldown_until = None
                if last_error is not None:
                    account.last_error = _truncate_error(last_error)
                await session.commit()

    async def mark_cooldown(self, account_id: str, seconds: int) -> None:
        """Temporarily place an account into cooldown."""
        await self._persist_cooldown(account_id, float(seconds))

    async def acquire_account(
        self,
        pool_name: str,
        strategy: PoolStrategy | None = None,
    ) -> str:
        """Lease an eligible account ID from the requested pool or its fallback chain."""
        trace: list[FailoverTraceEvent] = []
        visited_pools: set[str] = set()
        current_pool: str | None = pool_name

        while current_pool is not None:
            if current_pool in visited_pools:
                break
            visited_pools.add(current_pool)

            snapshot = await self._load_pool_snapshot(current_pool, trace)
            effective_strategy = strategy or snapshot.strategy
            async with self._state_lock:
                selected = self._select_candidate(
                    snapshot.name,
                    effective_strategy,
                    snapshot.candidates,
                    set(),
                )
                if selected is not None:
                    self._in_flight[selected.account_id] = (
                        self._in_flight.get(selected.account_id, 0) + 1
                    )
                    return selected.account_id

            current_pool = snapshot.fallback_pool_name

        raise PoolExhaustedError(
            f"No active accounts available in pool '{pool_name}' or its fallbacks.",
            pool_name=pool_name,
            failover_trace=[event.model_dump() for event in trace],
        )

    async def release_account(self, account_id: str) -> None:
        """Release a previously acquired in-flight slot for an account."""
        async with self._state_lock:
            current = self._in_flight.get(account_id, 0)
            if current <= 1:
                self._in_flight.pop(account_id, None)
            else:
                self._in_flight[account_id] = current - 1

    async def test_account(self, account_id: str) -> HealthCheckResult:
        """Run a live diagnostic `detailed_health_check()` for a stored account."""
        async with self._session_factory() as session:
            account = await session.get(Account, account_id)
            if account is None:
                return HealthCheckResult(
                    ok=False,
                    latency_ms=0.0,
                    detail="Account not found.",
                )
            try:
                credentials = self._decrypt_credentials(account.encrypted_credentials)
            except Exception as exc:
                return HealthCheckResult(
                    ok=False,
                    latency_ms=0.0,
                    detail=f"Failed to decrypt credentials: {exc}",
                )
            provider = self._registry.create(account, credentials)

        return await provider.detailed_health_check()

    async def _record_usage(
        self,
        *,
        account_id: str | None,
        account_label: str,
        provider: str,
        pool_name: str | None,
        agent_id: str | None,
        source: str,
        model_used: str | None,
        outcome: str,
        latency_ms: float,
        prompt_chars: int,
        response_chars: int,
        error_excerpt: str | None = None,
    ) -> None:
        """Best-effort usage telemetry insert; never fails or disrupts real routing."""
        try:
            async with self._session_factory() as session:
                session.add(
                    AccountUsageLog(
                        account_id=account_id,
                        account_label=account_label,
                        provider=provider,
                        pool_name=pool_name,
                        agent_id=agent_id,
                        source=source,
                        model_used=model_used,
                        outcome=outcome,
                        latency_ms=round(max(0.0, latency_ms), 2),
                        prompt_chars=max(0, prompt_chars),
                        response_chars=max(0, response_chars),
                        error_excerpt=_truncate_error(error_excerpt),
                    )
                )
                await session.commit()
        except Exception:
            logger.debug("Failed recording AccountUsageLog (ignored).", exc_info=True)

    async def complete_for_account(
        self,
        account_id: str,
        request: ProviderRequest,
        *,
        effort: str | None = None,
        agent_id: str | None = None,
        source: str = "gateway",
    ) -> RoutedResponse:
        """Run a completion request directly against one specific Account."""
        if effort and not request.effort:
            request = request.model_copy(update={"effort": effort})
        start_total = time.perf_counter()
        prompt_chars = sum(len(m.content) for m in request.messages)
        async with self._session_factory() as session:
            account = await session.get(Account, account_id)
            if account is None:
                raise ProviderError(
                    f"Account '{account_id}' was not found.",
                    provider="router",
                    status_code=404,
                )
            credentials = self._decrypt_credentials(account.encrypted_credentials)
            label = account.label
            prov_name = account.provider.value
            max_conc = max(1, account.max_concurrency)

        async with self._state_lock:
            self._in_flight[account_id] = self._in_flight.get(account_id, 0) + 1
            semaphore = self._get_semaphore(account_id, max_conc)

        try:
            async with semaphore:
                provider = self._registry.create(account, credentials)
                response = await provider.generate(request)
        except ProviderRateLimitError as exc:
            elapsed_ms = round((time.perf_counter() - start_total) * 1000, 2)
            await self._persist_cooldown(account_id, exc.retry_after or 30.0, exc.message)
            await self._record_usage(
                account_id=account_id,
                account_label=label,
                provider=prov_name,
                pool_name="direct-account",
                agent_id=agent_id,
                source=source,
                model_used=request.model,
                outcome="rate_limited",
                latency_ms=elapsed_ms,
                prompt_chars=prompt_chars,
                response_chars=0,
                error_excerpt=exc.message,
            )
            raise
        except ProviderAuthError as exc:
            elapsed_ms = round((time.perf_counter() - start_total) * 1000, 2)
            await self._persist_expired(account_id, exc.message)
            await self._record_usage(
                account_id=account_id,
                account_label=label,
                provider=prov_name,
                pool_name="direct-account",
                agent_id=agent_id,
                source=source,
                model_used=request.model,
                outcome="auth_expired",
                latency_ms=elapsed_ms,
                prompt_chars=prompt_chars,
                response_chars=0,
                error_excerpt=exc.message,
            )
            raise
        except ProviderError as exc:
            elapsed_ms = round((time.perf_counter() - start_total) * 1000, 2)
            await self._persist_last_error(account_id, exc.message)
            outcome = "timeout" if "timed out" in exc.message.lower() else "error"
            await self._record_usage(
                account_id=account_id,
                account_label=label,
                provider=prov_name,
                pool_name="direct-account",
                agent_id=agent_id,
                source=source,
                model_used=request.model,
                outcome=outcome,
                latency_ms=elapsed_ms,
                prompt_chars=prompt_chars,
                response_chars=0,
                error_excerpt=exc.message,
            )
            raise
        finally:
            await self.release_account(account_id)

        await self._mark_account_used(account_id)
        elapsed_ms = round((time.perf_counter() - start_total) * 1000, 2)
        await self._record_usage(
            account_id=account_id,
            account_label=label,
            provider=prov_name,
            pool_name="direct-account",
            agent_id=agent_id,
            source=source,
            model_used=response.model,
            outcome="success",
            latency_ms=elapsed_ms,
            prompt_chars=prompt_chars,
            response_chars=len(response.content),
        )
        return RoutedResponse(
            response=response,
            used_account_id=account_id,
            used_account_label=label,
            used_pool_name="direct-account",
            latency_ms=elapsed_ms,
            attempts=1,
            failover_trace=[],
        )

    async def complete(
        self,
        pool_name: str,
        request: ProviderRequest,
        strategy_override: PoolStrategy | None = None,
        *,
        effort: str | None = None,
        agent_id: str | None = None,
        source: str = "gateway",
    ) -> RoutedResponse:
        """Execute a completion request with concurrency queuing, failover, and fallback."""
        if effort and not request.effort:
            request = request.model_copy(update={"effort": effort})
        start_total = time.perf_counter()
        prompt_chars = sum(len(m.content) for m in request.messages)
        trace: list[FailoverTraceEvent] = []
        visited_pools: set[str] = set()
        current_pool_name: str | None = pool_name
        attempts = 0

        while current_pool_name is not None:
            if current_pool_name in visited_pools:
                trace.append(
                    FailoverTraceEvent(
                        pool_name=current_pool_name,
                        event="cycle_detected",
                        detail=(
                            f"Circular fallback detected pointing back to '{current_pool_name}'."
                        ),
                    )
                )
                break
            visited_pools.add(current_pool_name)

            snapshot = await self._load_pool_snapshot(current_pool_name, trace)
            effective_strategy = strategy_override or snapshot.strategy
            attempted_ids: set[str] = set()
            transient_retried_ids: set[str] = set()

            if not snapshot.candidates:
                trace.append(
                    FailoverTraceEvent(
                        pool_name=snapshot.name,
                        event="pool_empty",
                        detail=f"No active eligible accounts in pool '{snapshot.name}'.",
                    )
                )

            while snapshot.candidates:
                async with self._state_lock:
                    # Prefer synced accounts that explicitly unlock `request.model`.
                    pool_candidates = snapshot.candidates
                    if request.model:
                        matching = [
                            c
                            for c in snapshot.candidates
                            if c.account_id not in attempted_ids
                            and request.model in c.available_model_ids
                        ]
                        if matching:
                            pool_candidates = matching
                    slot = self._select_candidate(
                        snapshot.name,
                        effective_strategy,
                        pool_candidates,
                        attempted_ids,
                    )
                    if slot is None:
                        break
                    self._in_flight[slot.account_id] = (
                        self._in_flight.get(slot.account_id, 0) + 1
                    )
                    semaphore = self._get_semaphore(slot.account_id, slot.max_concurrency)

                attempts += 1
                attempt_start = time.perf_counter()
                try:
                    async with semaphore:
                        provider = self._registry.create(slot.account_obj, slot.credentials)
                        response = await provider.generate(request)
                except ProviderRateLimitError as exc:
                    attempt_ms = round((time.perf_counter() - attempt_start) * 1000, 2)
                    attempted_ids.add(slot.account_id)
                    base_cooldown = (
                        exc.retry_after
                        if exc.retry_after is not None
                        else float(self._default_cooldown_seconds)
                    )
                    jitter = random.uniform(0.25, min(5.0, max(1.0, base_cooldown * 0.15)))
                    total_cooldown = base_cooldown + jitter
                    await self._persist_cooldown(slot.account_id, total_cooldown, exc.message)
                    await self._record_usage(
                        account_id=slot.account_id,
                        account_label=slot.label,
                        provider=slot.provider,
                        pool_name=snapshot.name,
                        agent_id=agent_id,
                        source=source,
                        model_used=request.model,
                        outcome="rate_limited",
                        latency_ms=attempt_ms,
                        prompt_chars=prompt_chars,
                        response_chars=0,
                        error_excerpt=exc.message,
                    )
                    trace.append(
                        FailoverTraceEvent(
                            pool_name=snapshot.name,
                            account_id=slot.account_id,
                            account_label=slot.label,
                            provider=slot.provider,
                            event="rate_limit_failover",
                            detail=(
                                f"{exc.message} — moved to cooldown for {total_cooldown:.1f}s."
                            ),
                            retry_after=round(total_cooldown, 2),
                        )
                    )
                    logger.warning(
                        "Account '%s' rate limited; cooling down %.1fs and failing over.",
                        slot.label,
                        total_cooldown,
                    )
                    continue
                except ProviderAuthError as exc:
                    attempt_ms = round((time.perf_counter() - attempt_start) * 1000, 2)
                    attempted_ids.add(slot.account_id)
                    await self._persist_expired(slot.account_id, exc.message)
                    await self._record_usage(
                        account_id=slot.account_id,
                        account_label=slot.label,
                        provider=slot.provider,
                        pool_name=snapshot.name,
                        agent_id=agent_id,
                        source=source,
                        model_used=request.model,
                        outcome="auth_expired",
                        latency_ms=attempt_ms,
                        prompt_chars=prompt_chars,
                        response_chars=0,
                        error_excerpt=exc.message,
                    )
                    trace.append(
                        FailoverTraceEvent(
                            pool_name=snapshot.name,
                            account_id=slot.account_id,
                            account_label=slot.label,
                            provider=slot.provider,
                            event="auth_expired_failover",
                            detail=f"{exc.message} — marked account as expired.",
                        )
                    )
                    logger.warning(
                        "Account '%s' auth failed; marked expired and failing over.",
                        slot.label,
                    )
                    continue
                except ProviderTransientError as exc:
                    attempt_ms = round((time.perf_counter() - attempt_start) * 1000, 2)
                    await self._persist_last_error(slot.account_id, exc.message)
                    outcome = "timeout" if "timed out" in exc.message.lower() else "error"
                    await self._record_usage(
                        account_id=slot.account_id,
                        account_label=slot.label,
                        provider=slot.provider,
                        pool_name=snapshot.name,
                        agent_id=agent_id,
                        source=source,
                        model_used=request.model,
                        outcome=outcome,
                        latency_ms=attempt_ms,
                        prompt_chars=prompt_chars,
                        response_chars=0,
                        error_excerpt=exc.message,
                    )
                    other_available = any(
                        cand.account_id not in attempted_ids and cand.account_id != slot.account_id
                        for cand in snapshot.candidates
                    )
                    if other_available or slot.account_id in transient_retried_ids:
                        attempted_ids.add(slot.account_id)
                        trace.append(
                            FailoverTraceEvent(
                                pool_name=snapshot.name,
                                account_id=slot.account_id,
                                account_label=slot.label,
                                provider=slot.provider,
                                event="transient_failover",
                                detail=exc.message,
                            )
                        )
                    else:
                        transient_retried_ids.add(slot.account_id)
                        trace.append(
                            FailoverTraceEvent(
                                pool_name=snapshot.name,
                                account_id=slot.account_id,
                                account_label=slot.label,
                                provider=slot.provider,
                                event="transient_retry",
                                detail=f"{exc.message} — retrying once.",
                            )
                        )
                    continue
                except ProviderError as exc:
                    attempt_ms = round((time.perf_counter() - attempt_start) * 1000, 2)
                    await self._persist_last_error(slot.account_id, exc.message)
                    await self._record_usage(
                        account_id=slot.account_id,
                        account_label=slot.label,
                        provider=slot.provider,
                        pool_name=snapshot.name,
                        agent_id=agent_id,
                        source=source,
                        model_used=request.model,
                        outcome="error",
                        latency_ms=attempt_ms,
                        prompt_chars=prompt_chars,
                        response_chars=0,
                        error_excerpt=exc.message,
                    )
                    attempted_ids.add(slot.account_id)
                    trace.append(
                        FailoverTraceEvent(
                            pool_name=snapshot.name,
                            account_id=slot.account_id,
                            account_label=slot.label,
                            provider=slot.provider,
                            event="provider_error",
                            detail=exc.message,
                        )
                    )
                    continue
                else:
                    attempt_ms = round((time.perf_counter() - attempt_start) * 1000, 2)
                    await self._mark_account_used(slot.account_id)
                    await self._record_usage(
                        account_id=slot.account_id,
                        account_label=slot.label,
                        provider=slot.provider,
                        pool_name=snapshot.name,
                        agent_id=agent_id,
                        source=source,
                        model_used=response.model,
                        outcome="success",
                        latency_ms=attempt_ms,
                        prompt_chars=prompt_chars,
                        response_chars=len(response.content),
                    )
                    elapsed_ms = round((time.perf_counter() - start_total) * 1000, 2)
                    return RoutedResponse(
                        response=response,
                        used_account_id=slot.account_id,
                        used_account_label=slot.label,
                        used_pool_name=snapshot.name,
                        latency_ms=elapsed_ms,
                        attempts=attempts,
                        failover_trace=trace,
                    )
                finally:
                    await self.release_account(slot.account_id)

            if snapshot.fallback_pool_name:
                trace.append(
                    FailoverTraceEvent(
                        pool_name=snapshot.name,
                        event="fallback_pool",
                        detail=(
                            f"Pool '{snapshot.name}' exhausted; trying fallback "
                            f"'{snapshot.fallback_pool_name}'."
                        ),
                    )
                )
            current_pool_name = snapshot.fallback_pool_name

        summary = _summarize_failover_trace(trace)
        detail_msg = (
            f"All eligible accounts in pool '{pool_name}' and its fallbacks failed or were empty."
        )
        if summary:
            detail_msg = f"{detail_msg} {summary}"
        raise PoolExhaustedError(
            detail_msg,
            pool_name=pool_name,
            failover_trace=[event.model_dump() for event in trace],
        )
