"""Tests for SmartPoolRouter 3-mode concurrency, failover, recovery, and HTTP adapters."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import CredentialEncryptor
from app.db.models import (
    Account,
    AccountPool,
    AccountPoolMember,
    AccountStatus,
    AuthType,
    PoolStrategy,
    ProviderType,
    utc_now,
)
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderRequest,
    ProviderResponse,
    TokenUsage,
)
from app.providers.exceptions import (
    PoolExhaustedError,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTransientError,
)
from app.providers.gemini import GeminiProvider
from app.providers.openai_compatible import OpenAICompatibleProvider
from app.providers.registry import ProviderRegistry
from app.providers.router import SmartPoolRouter


class _ConcurrencyProbeProvider(BaseProvider):
    """Instrument peak simultaneous `generate()` calls to verify Mode 1 / Mode 2 semantics."""

    def __init__(self, account_id: str, label: str, probe: dict[str, Any], delay: float) -> None:
        self._account_id = account_id
        self._label = label
        self._probe = probe
        self._delay = delay

    @property
    def provider_name(self) -> str:
        return "mock"

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        self._probe["active"] += 1
        self._probe["peak"] = max(self._probe["peak"], self._probe["active"])
        self._probe["seen"].append(self._label)
        try:
            await asyncio.sleep(self._delay)
            return ProviderResponse(
                content=f"ok from {self._label}",
                model="mock-probe",
                provider="mock",
                account_id=self._account_id,
                usage=TokenUsage(total_tokens=10),
            )
        finally:
            self._probe["active"] -= 1

    async def health_check(self) -> bool:
        return True


class _ProbeRegistry(ProviderRegistry):
    def __init__(self, probe: dict[str, Any], delay: float = 0.08) -> None:
        super().__init__()
        self._probe = probe
        self._delay = delay

    def create(self, account: Account, credentials: dict[str, Any] | None = None) -> BaseProvider:
        return _ConcurrencyProbeProvider(account.id, account.label, self._probe, self._delay)


def _sample_request(text: str = "hello") -> ProviderRequest:
    return ProviderRequest(messages=[ProviderMessage(role="user", content=text)])


@pytest.mark.asyncio
async def test_mode_1_single_account_queues_parallel_requests(
    app_instance: FastAPI,
    db_session: AsyncSession,
) -> None:
    """Mode 1: 1 account with max_concurrency=1 serves 3 concurrent calls with peak == 1."""
    encryptor: CredentialEncryptor = app_instance.state.encryptor
    pool = await db_session.get(AccountPool, (await _get_pool_id(db_session, "default")))
    assert pool is not None

    account = Account(
        label="single-acc",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        max_concurrency=1,
        encrypted_credentials=encryptor.encrypt_dict({"mock_mode": "slow"}),
    )
    db_session.add(account)
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=account.id, pool_id=pool.id, priority=1))
    await db_session.commit()

    probe: dict[str, Any] = {"active": 0, "peak": 0, "seen": []}
    router = SmartPoolRouter(
        session_factory=app_instance.state.session_factory,
        encryptor=encryptor,
        registry=_ProbeRegistry(probe, delay=0.05),
    )

    results = await asyncio.gather(
        router.complete("default", _sample_request("1")),
        router.complete("default", _sample_request("2")),
        router.complete("default", _sample_request("3")),
    )
    assert len(results) == 3
    assert probe["peak"] == 1
    assert all(r.used_account_label == "single-acc" for r in results)
    assert router.get_in_flight(account.id) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("strategy", [PoolStrategy.LEAST_BUSY, PoolStrategy.ROUND_ROBIN])
async def test_mode_2_multi_account_distributes_concurrent_requests(
    app_instance: FastAPI,
    db_session: AsyncSession,
    strategy: PoolStrategy,
) -> None:
    """Mode 2: 3 accounts distribute 3 concurrent requests across 3 distinct accounts."""
    encryptor: CredentialEncryptor = app_instance.state.encryptor
    pool = AccountPool(name=f"pool-{strategy.value}", strategy=strategy)
    db_session.add(pool)
    await db_session.flush()

    for idx in range(1, 4):
        acc = Account(
            label=f"acc-{idx}",
            provider=ProviderType.MOCK,
            auth_type=AuthType.LOCAL_GATEWAY,
            max_concurrency=2,
            encrypted_credentials=encryptor.encrypt_dict({"mock_mode": "slow"}),
        )
        db_session.add(acc)
        await db_session.flush()
        db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=idx * 10))
    await db_session.commit()

    probe: dict[str, Any] = {"active": 0, "peak": 0, "seen": []}
    router = SmartPoolRouter(
        session_factory=app_instance.state.session_factory,
        encryptor=encryptor,
        registry=_ProbeRegistry(probe, delay=0.06),
    )

    results = await asyncio.gather(
        router.complete(pool.name, _sample_request("a")),
        router.complete(pool.name, _sample_request("b")),
        router.complete(pool.name, _sample_request("c")),
    )
    assert {r.used_account_label for r in results} == {"acc-1", "acc-2", "acc-3"}
    assert probe["peak"] == 3


@pytest.mark.asyncio
async def test_auto_failover_on_429_sets_cooldown_and_retries(
    app_instance: FastAPI,
    db_session: AsyncSession,
) -> None:
    """HTTP 429 moves account 1 to cooldown and transparently completes on account 2."""
    encryptor: CredentialEncryptor = app_instance.state.encryptor
    pool = AccountPool(name="rl-pool", strategy=PoolStrategy.FAILOVER)
    db_session.add(pool)
    await db_session.flush()

    acc1 = Account(
        label="acc-limited",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=encryptor.encrypt_dict(
            {"mock_mode": "rate_limit", "retry_after": 45}
        ),
    )
    acc2 = Account(
        label="acc-healthy",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add_all([acc1, acc2])
    await db_session.flush()
    db_session.add_all(
        [
            AccountPoolMember(account_id=acc1.id, pool_id=pool.id, priority=10),
            AccountPoolMember(account_id=acc2.id, pool_id=pool.id, priority=20),
        ]
    )
    await db_session.commit()

    router: SmartPoolRouter = app_instance.state.pool_router
    routed = await router.complete("rl-pool", _sample_request("failover test"))

    assert routed.used_account_label == "acc-healthy"
    assert routed.attempts == 2
    assert any(ev.event == "rate_limit_failover" for ev in routed.failover_trace)

    await db_session.refresh(acc1)
    assert acc1.status == AccountStatus.COOLDOWN
    assert acc1.cooldown_until is not None


@pytest.mark.asyncio
async def test_auto_failover_on_401_marks_expired(
    app_instance: FastAPI,
    db_session: AsyncSession,
) -> None:
    """HTTP 401 marks account 1 expired and succeeds seamlessly via account 2."""
    encryptor: CredentialEncryptor = app_instance.state.encryptor
    pool = AccountPool(name="auth-pool", strategy=PoolStrategy.FAILOVER)
    db_session.add(pool)
    await db_session.flush()

    acc1 = Account(
        label="acc-bad-key",
        provider=ProviderType.MOCK,
        auth_type=AuthType.API_KEY,
        encrypted_credentials=encryptor.encrypt_dict({"mock_mode": "auth_error"}),
    )
    acc2 = Account(
        label="acc-good-key",
        provider=ProviderType.MOCK,
        auth_type=AuthType.API_KEY,
        encrypted_credentials=encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add_all([acc1, acc2])
    await db_session.flush()
    db_session.add_all(
        [
            AccountPoolMember(account_id=acc1.id, pool_id=pool.id, priority=1),
            AccountPoolMember(account_id=acc2.id, pool_id=pool.id, priority=2),
        ]
    )
    await db_session.commit()

    router: SmartPoolRouter = app_instance.state.pool_router
    routed = await router.complete("auth-pool", _sample_request("auth failover"))

    assert routed.used_account_label == "acc-good-key"
    assert any(ev.event == "auth_expired_failover" for ev in routed.failover_trace)

    await db_session.refresh(acc1)
    assert acc1.status == AccountStatus.EXPIRED


@pytest.mark.asyncio
async def test_cooldown_auto_recovery(
    app_instance: FastAPI,
    db_session: AsyncSession,
) -> None:
    """An account whose cooldown_until is in the past auto-recovers to active."""
    encryptor: CredentialEncryptor = app_instance.state.encryptor
    pool = AccountPool(name="recover-pool", strategy=PoolStrategy.LEAST_BUSY)
    db_session.add(pool)
    await db_session.flush()

    acc = Account(
        label="acc-recovered",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        status=AccountStatus.COOLDOWN,
        cooldown_until=utc_now() - timedelta(seconds=10),
        encrypted_credentials=encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add(acc)
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=1))
    await db_session.commit()

    router: SmartPoolRouter = app_instance.state.pool_router
    routed = await router.complete("recover-pool", _sample_request("welcome back"))

    assert routed.used_account_label == "acc-recovered"
    assert any(ev.event == "cooldown_recovered" for ev in routed.failover_trace)

    await db_session.refresh(acc)
    assert acc.status == AccountStatus.ACTIVE
    assert acc.cooldown_until is None


@pytest.mark.asyncio
async def test_fallback_pool_chaining_and_cycle_guard(
    app_instance: FastAPI,
    db_session: AsyncSession,
) -> None:
    """Exhausted primary pool routes to fallback; circular fallback raises PoolExhaustedError."""
    encryptor: CredentialEncryptor = app_instance.state.encryptor
    pool_fallback = AccountPool(name="fallback-ok", strategy=PoolStrategy.LEAST_BUSY)
    pool_primary = AccountPool(
        name="primary-empty",
        strategy=PoolStrategy.LEAST_BUSY,
        fallback_pool_name="fallback-ok",
    )
    pool_a = AccountPool(name="cycle-a", fallback_pool_name="cycle-b")
    pool_b = AccountPool(name="cycle-b", fallback_pool_name="cycle-a")
    db_session.add_all([pool_fallback, pool_primary, pool_a, pool_b])
    await db_session.flush()

    fb_acc = Account(
        label="fb-worker",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add(fb_acc)
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=fb_acc.id, pool_id=pool_fallback.id, priority=1))
    await db_session.commit()

    router: SmartPoolRouter = app_instance.state.pool_router
    routed = await router.complete("primary-empty", _sample_request("fallback please"))
    assert routed.used_pool_name == "fallback-ok"
    assert routed.used_account_label == "fb-worker"

    with pytest.raises(PoolExhaustedError) as exc_info:
        await router.complete("cycle-a", _sample_request("should stop"))
    assert any(ev["event"] == "cycle_detected" for ev in exc_info.value.failover_trace)


@pytest.mark.asyncio
async def test_openai_compatible_provider_error_mapping() -> None:
    """Verify OpenAICompatibleProvider handles success, 429, 401, 500, and health check."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-4o-mini"}]})
        auth = req.headers.get("authorization", "")
        if "rate-limit" in auth:
            return httpx.Response(
                429,
                headers={"retry-after": "12"},
                json={"error": {"message": "Too many requests"}},
            )
        if "bad-key" in auth:
            return httpx.Response(401, json={"error": {"message": "Invalid key"}})
        if "boom" in auth:
            return httpx.Response(503, json={"error": {"message": "Unavailable"}})
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [{"message": {"content": "hello world"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
            },
        )

    transport = httpx.MockTransport(handler)
    ok_provider = OpenAICompatibleProvider(
        base_url="http://127.0.0.1:20128/v1",
        credentials={"api_key": "sk-good-key"},
        transport=transport,
    )
    resp = await ok_provider.generate(_sample_request())
    assert resp.content == "hello world"
    assert resp.usage.total_tokens == 7
    assert (await ok_provider.detailed_health_check()).ok is True

    with pytest.raises(ProviderRateLimitError) as rl:
        await OpenAICompatibleProvider(
            credentials={"api_key": "sk-rate-limit"}, transport=transport
        ).generate(_sample_request())
    assert rl.value.retry_after == 12.0

    with pytest.raises(ProviderAuthError):
        await OpenAICompatibleProvider(
            credentials={"api_key": "sk-bad-key"}, transport=transport
        ).generate(_sample_request())

    with pytest.raises(ProviderTransientError):
        await OpenAICompatibleProvider(
            credentials={"api_key": "sk-boom"}, transport=transport
        ).generate(_sample_request())


@pytest.mark.asyncio
async def test_gemini_provider_api_key_oauth_and_errors() -> None:
    """Verify GeminiProvider uses x-goog-api-key or Bearer auth and maps quota/auth errors."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"models": [{"name": "models/gemini-2.0-flash"}]})
        api_key = req.headers.get("x-goog-api-key", "")
        auth = req.headers.get("authorization", "")
        if api_key == "quota":
            return httpx.Response(
                429,
                json={"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota hit"}},
            )
        if auth == "Bearer expired":
            return httpx.Response(
                401,
                json={"error": {"status": "UNAUTHENTICATED", "message": "Token expired"}},
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"parts": [{"text": "gemini ok"}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 4,
                    "candidatesTokenCount": 2,
                    "totalTokenCount": 6,
                },
            },
        )

    transport = httpx.MockTransport(handler)
    gemini_ok = GeminiProvider(
        credentials={"api_key": "AIzaValid"},
        auth_type="api_key",
        transport=transport,
    )
    resp = await gemini_ok.generate(_sample_request())
    assert resp.content == "gemini ok"
    assert resp.usage.total_tokens == 6
    assert (await gemini_ok.detailed_health_check()).ok is True

    with pytest.raises(ProviderRateLimitError):
        await GeminiProvider(
            credentials={"api_key": "quota"},
            auth_type="api_key",
            transport=transport,
        ).generate(_sample_request())

    with pytest.raises(ProviderAuthError):
        await GeminiProvider(
            credentials={"oauth_token": "expired"},
            auth_type="oauth",
            transport=transport,
        ).generate(_sample_request())


async def _get_pool_id(session: AsyncSession, name: str) -> str:
    from sqlalchemy import select

    pool_id = await session.scalar(select(AccountPool.id).where(AccountPool.name == name))
    assert pool_id is not None
    return pool_id
