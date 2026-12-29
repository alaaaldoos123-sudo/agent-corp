"""REST API routes for managing provider accounts, encrypted vault, and model discovery."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import time
from urllib.parse import urlparse, urlunparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.network import (
    NetworkManager,
    detect_windows_host_ip,
    get_httpx_client_kwargs,
)
from app.core.security import CredentialEncryptor, safe_credential_summary
from app.db.models import (
    Account,
    AccountPool,
    AccountPoolMember,
    AccountStatus,
    AuthType,
    ProviderType,
    utc_now,
)
from app.db.session import get_db_session
from app.providers.model_sync import (
    get_plan_catalog,
    parse_stored_models,
    parse_stored_usage,
    sync_account_capabilities,
)
from app.providers.router import SmartPoolRouter
from app.schemas.account import (
    AccountCreate,
    AccountRead,
    AccountSyncResponse,
    AccountTestResponse,
    AccountUpdate,
    DiscoverModelsRequest,
    DiscoverModelsResponse,
    ModelOptionRead,
    SyncAllResponse,
)

router = APIRouter(prefix="/accounts", tags=["accounts"])

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_BLOCKED_METADATA_HOSTS = {"metadata.google.internal", "metadata.goog"}
_SECRET_SNIPPET_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-]+|sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z\-_]{12,})",
    re.IGNORECASE,
)


def _sanitize_discovery_error(message: str) -> str:
    """Redact potential secret tokens and cap length on outbound discovery error strings."""
    cleaned = _SECRET_SNIPPET_RE.sub("[REDACTED]", message.strip())
    return cleaned[:260]


def _validate_discovery_url(raw_url: str) -> str:
    """Validate `base_url` against SSRF while keeping local WSL/Windows dev gateways allowed."""
    parsed = urlparse(raw_url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only http:// and https:// gateway URLs are allowed.",
        )

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Gateway URL must include a valid hostname.",
        )

    if hostname in _BLOCKED_METADATA_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Access to cloud metadata hosts is blocked.",
        )

    try:
        port = parsed.port
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Gateway URL contains an invalid port.",
        ) from exc
    if port is not None and not (1 <= port <= 65535):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Gateway URL port must be between 1 and 65535.",
        )

    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return raw_url.rstrip("/")

    if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Blocked gateway IP address: {hostname}.",
        )
    # Explicitly allow loopback (127.0.0.1/::1), RFC1918 private LAN (WSL/Windows host), and public.
    return raw_url.rstrip("/")
_DEFAULT_DISCOVERY_URLS: dict[ProviderType, str] = {
    ProviderType.GEMINI: "https://generativelanguage.googleapis.com/v1beta",
    ProviderType.OPENAI_COMPATIBLE: "https://api.openai.com/v1",
    ProviderType.CODEX: "https://api.openai.com/v1",
    ProviderType.COPILOT: "https://models.inference.ai.azure.com",
    ProviderType.ANTHROPIC: "https://api.anthropic.com/v1",
}


def _serialize_account(
    account: Account,
    encryptor: CredentialEncryptor,
    pool_router: SmartPoolRouter,
) -> AccountRead:
    has_creds, hint, default_model = safe_credential_summary(
        encryptor, account.encrypted_credentials
    )
    pool_names = sorted(
        {membership.pool.name for membership in account.pool_memberships if membership.pool}
    )
    return AccountRead(
        id=account.id,
        identity_id=account.identity_id,
        label=account.label,
        provider=account.provider,
        auth_type=account.auth_type,
        base_url=account.base_url,
        default_model=default_model,
        status=account.status,
        cooldown_until=account.cooldown_until,
        last_error=account.last_error,
        plan_tier=account.plan_tier,
        plan_source=account.plan_source,
        available_models=[
            ModelOptionRead(**m.model_dump())
            for m in parse_stored_models(account.available_models_json)
        ],
        usage_snapshot=parse_stored_usage(account.usage_snapshot_json),
        models_synced_at=account.models_synced_at,
        max_concurrency=account.max_concurrency,
        in_flight=pool_router.get_in_flight(account.id),
        last_used_at=account.last_used_at,
        has_credentials=has_creds,
        credential_hint=hint,
        pool_names=pool_names,
        created_at=account.created_at,
        updated_at=account.updated_at,
    )


async def _load_account(session: AsyncSession, account_id: str) -> Account:
    account = await session.scalar(
        select(Account)
        .options(selectinload(Account.pool_memberships).selectinload(AccountPoolMember.pool))
        .execution_options(populate_existing=True)
        .where(Account.id == account_id)
    )
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Account '{account_id}' was not found.",
        )
    return account


async def _sync_pool_memberships(
    session: AsyncSession,
    account: Account,
    pool_names: list[str],
) -> None:
    requested = sorted({name.strip() for name in pool_names if name.strip()})
    if not requested:
        for membership in list(account.pool_memberships):
            await session.delete(membership)
        await session.flush()
        return

    result = await session.execute(select(AccountPool).where(AccountPool.name.in_(requested)))
    pools_by_name = {pool.name: pool for pool in result.scalars().all()}
    missing = [name for name in requested if name not in pools_by_name]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown pool(s): {', '.join(missing)}. Create pools first.",
        )

    existing_by_pool_id = {m.pool_id: m for m in account.pool_memberships}
    target_pool_ids = {pools_by_name[name].id for name in requested}

    for pool_id, membership in list(existing_by_pool_id.items()):
        if pool_id not in target_pool_ids:
            await session.delete(membership)

    for name in requested:
        pool = pools_by_name[name]
        if pool.id not in existing_by_pool_id:
            session.add(
                AccountPoolMember(
                    account_id=account.id,
                    pool_id=pool.id,
                    priority=100,
                )
            )
    await session.flush()


def _rewrite_host(base_url: str, new_host: str) -> str:
    parsed = urlparse(base_url)
    netloc = f"{new_host}:{parsed.port}" if parsed.port else new_host
    return urlunparse((parsed.scheme, netloc, parsed.path, "", "", "")).rstrip("/")


def _extract_model_ids(provider: ProviderType, data: object) -> list[str]:
    if not isinstance(data, dict):
        return []
    if provider == ProviderType.GEMINI and isinstance(data.get("models"), list):
        names = [
            str(item.get("name", "")).removeprefix("models/")
            for item in data["models"]
            if isinstance(item, dict) and item.get("name")
        ]
        return sorted({name for name in names if name})
    if isinstance(data.get("data"), list):
        ids = [
            str(item.get("id"))
            for item in data["data"]
            if isinstance(item, dict) and item.get("id")
        ]
        return sorted({mid for mid in ids if mid})
    if isinstance(data.get("models"), list):
        names = [
            str(item.get("name") or item.get("id"))
            for item in data["models"]
            if isinstance(item, dict) and (item.get("name") or item.get("id"))
        ]
        return sorted({name for name in names if name})
    return []


async def _fetch_models_once(
    *,
    base_url: str,
    provider: ProviderType,
    api_key: str | None,
    client_kwargs: dict[str, object],
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bool, list[str], str | None, bool]:
    """Attempt one `/models` fetch. Returns `(ok, models, error, is_connect_error)`."""
    headers: dict[str, str] = {"Accept": "application/json"}
    if api_key and api_key.strip():
        if provider == ProviderType.GEMINI:
            headers["x-goog-api-key"] = api_key.strip()
        else:
            headers["Authorization"] = f"Bearer {api_key.strip()}"

    url = f"{base_url.rstrip('/')}/models"
    kwargs = dict(client_kwargs)
    kwargs["timeout"] = 5.0
    kwargs["follow_redirects"] = False
    if transport is not None:
        kwargs.pop("proxy", None)
        kwargs["transport"] = transport

    try:
        async with httpx.AsyncClient(**kwargs) as client:  # type: ignore[arg-type]
            response = await client.get(url, headers=headers)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        return False, [], _sanitize_discovery_error(f"Could not connect to {url}: {exc}"), True
    except httpx.RequestError as exc:
        return False, [], _sanitize_discovery_error(f"Request failed for {url}: {exc}"), False

    if response.status_code >= 400:
        reason = response.reason_phrase or f"HTTP {response.status_code}"
        detail = _sanitize_discovery_error(response.text or reason)
        return False, [], f"HTTP {response.status_code} ({reason}): {detail}", False

    try:
        data = response.json()
    except Exception:
        return False, [], f"Endpoint returned invalid JSON for {url}.", False

    return True, _extract_model_ids(provider, data), None, False


@router.post("/discover-models", response_model=DiscoverModelsResponse)
async def discover_models(
    payload: DiscoverModelsRequest,
    request: Request,
) -> DiscoverModelsResponse:
    """Test a gateway/API endpoint and discover models (with WSL Windows-host fallback)."""
    raw_url = (
        payload.base_url.strip()
        if payload.base_url and payload.base_url.strip()
        else _DEFAULT_DISCOVERY_URLS.get(payload.provider, "https://api.openai.com/v1")
    ).rstrip("/")

    raw_url = _validate_discovery_url(raw_url)

    network_manager: NetworkManager = request.app.state.network_manager
    client_kwargs = get_httpx_client_kwargs(network_manager.get_config())
    transport = getattr(request.app.state, "discovery_transport", None)

    start = time.perf_counter()
    ok, models, error, is_connect_err = await _fetch_models_once(
        base_url=raw_url,
        provider=payload.provider,
        api_key=payload.api_key,
        client_kwargs=client_kwargs,
        transport=transport,
    )
    resolved_url = raw_url
    used_fallback = False

    if not ok and is_connect_err and payload.probe_windows_host:
        parsed = urlparse(raw_url)
        if (parsed.hostname or "").lower() in _LOCAL_HOSTS:
            windows_ip = detect_windows_host_ip()
            if windows_ip:
                win_url = _validate_discovery_url(_rewrite_host(raw_url, windows_ip))
                fb_ok, fb_models, fb_error, _ = await _fetch_models_once(
                    base_url=win_url,
                    provider=payload.provider,
                    api_key=payload.api_key,
                    client_kwargs=client_kwargs,
                    transport=transport,
                )
                if fb_ok:
                    ok, models, error = True, fb_models, None
                    resolved_url = win_url
                    used_fallback = True
                elif fb_error:
                    error = (
                        f"{error} (Also tried Windows host {win_url}: {fb_error})"
                    )

    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
    return DiscoverModelsResponse(
        ok=ok,
        resolved_base_url=resolved_url,
        models=models,
        latency_ms=elapsed_ms,
        used_windows_host_fallback=used_fallback,
        error=error,
    )


@router.get("", response_model=list[AccountRead])
async def list_accounts(
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[AccountRead]:
    """List all provider accounts with masked credential hints and live concurrency stats."""
    result = await session.execute(
        select(Account)
        .options(selectinload(Account.pool_memberships).selectinload(AccountPoolMember.pool))
        .order_by(Account.created_at.asc())
    )
    accounts = result.scalars().all()
    encryptor: CredentialEncryptor = request.app.state.encryptor
    pool_router: SmartPoolRouter = request.app.state.pool_router
    return [_serialize_account(acc, encryptor, pool_router) for acc in accounts]


@router.post("", response_model=AccountRead, status_code=status.HTTP_201_CREATED)
async def create_account(
    payload: AccountCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountRead:
    """Create a provider account, encrypt its credentials, and attach it to initial pools."""
    encryptor: CredentialEncryptor = request.app.state.encryptor
    pool_router: SmartPoolRouter = request.app.state.pool_router

    creds = dict(payload.credentials) if payload.credentials is not None else {}
    if payload.default_model and payload.default_model.strip():
        creds["default_model"] = payload.default_model.strip()

    encrypted_blob = encryptor.encrypt_dict(creds) if creds else None

    account = Account(
        label=payload.label.strip(),
        provider=payload.provider,
        auth_type=payload.auth_type,
        base_url=payload.base_url.strip() if payload.base_url else None,
        max_concurrency=payload.max_concurrency,
        encrypted_credentials=encrypted_blob,
        status=AccountStatus.ACTIVE,
    )
    session.add(account)
    await session.flush()

    await session.refresh(account, attribute_names=["pool_memberships"])
    await _sync_pool_memberships(session, account, payload.pool_names)
    await session.commit()

    pool_router.sync_account_limit(account.id, account.max_concurrency)
    reloaded = await _load_account(session, account.id)
    return _serialize_account(reloaded, encryptor, pool_router)


@router.get("/{account_id}", response_model=AccountRead)
async def get_account(
    account_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountRead:
    """Return safe account details without exposing raw or encrypted credentials."""
    account = await _load_account(session, account_id)
    encryptor: CredentialEncryptor = request.app.state.encryptor
    pool_router: SmartPoolRouter = request.app.state.pool_router
    return _serialize_account(account, encryptor, pool_router)


@router.patch("/{account_id}", response_model=AccountRead)
async def update_account(
    account_id: str,
    payload: AccountUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountRead:
    """Partially update an account, rotate credentials, or modify pool memberships."""
    account = await _load_account(session, account_id)
    encryptor: CredentialEncryptor = request.app.state.encryptor
    pool_router: SmartPoolRouter = request.app.state.pool_router

    fields_set = payload.model_fields_set
    if "label" in fields_set and payload.label is not None:
        account.label = payload.label.strip()
    if "base_url" in fields_set:
        account.base_url = payload.base_url.strip() if payload.base_url else None
    if "max_concurrency" in fields_set and payload.max_concurrency is not None:
        account.max_concurrency = payload.max_concurrency
    if "status" in fields_set and payload.status is not None:
        account.status = payload.status
        if payload.status == AccountStatus.ACTIVE:
            account.cooldown_until = None
            account.last_error = None
    if "plan_tier" in fields_set:
        account.plan_tier = payload.plan_tier.strip() if payload.plan_tier else None
        if (
            account.auth_type == AuthType.CLI_BRIDGE
            and account.plan_source in (None, "plan_catalog", "manual")
        ):
            resolved_tier, catalog_models = get_plan_catalog(
                account.provider.value, account.plan_tier
            )
            account.plan_tier = resolved_tier
            account.plan_source = "manual"
            account.available_models_json = json.dumps([m.model_dump() for m in catalog_models])
            account.models_synced_at = utc_now()

    if "credentials" in fields_set or "default_model" in fields_set:
        existing_creds: dict[str, object] = {}
        if "credentials" in fields_set:
            existing_creds = dict(payload.credentials) if payload.credentials is not None else {}
        elif account.encrypted_credentials:
            try:
                existing_creds = encryptor.decrypt_dict(account.encrypted_credentials)
            except Exception:
                existing_creds = {}

        if "default_model" in fields_set:
            if payload.default_model and payload.default_model.strip():
                existing_creds["default_model"] = payload.default_model.strip()
            else:
                existing_creds.pop("default_model", None)

        account.encrypted_credentials = (
            encryptor.encrypt_dict(existing_creds) if existing_creds else None
        )

    if "pool_names" in fields_set and payload.pool_names is not None:
        await _sync_pool_memberships(session, account, payload.pool_names)

    await session.commit()
    pool_router.sync_account_limit(account.id, account.max_concurrency)
    reloaded = await _load_account(session, account_id)
    return _serialize_account(reloaded, encryptor, pool_router)


@router.post("/{account_id}/reset-status", response_model=AccountRead)
async def reset_account_status(
    account_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountRead:
    """Manually clear cooldown or expired state and restore an account to active."""
    account = await _load_account(session, account_id)
    account.status = AccountStatus.ACTIVE
    account.cooldown_until = None
    account.last_error = None
    await session.commit()

    encryptor: CredentialEncryptor = request.app.state.encryptor
    pool_router: SmartPoolRouter = request.app.state.pool_router
    reloaded = await _load_account(session, account_id)
    return _serialize_account(reloaded, encryptor, pool_router)


@router.post("/sync-all", response_model=SyncAllResponse)
async def sync_all_account_models(
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> SyncAllResponse:
    """Best-effort concurrent capability sync across all active accounts."""
    encryptor: CredentialEncryptor = request.app.state.encryptor
    pool_router: SmartPoolRouter = request.app.state.pool_router
    network_manager: NetworkManager = request.app.state.network_manager
    transport = getattr(request.app.state, "discovery_transport", None)
    net_cfg = network_manager.get_config()

    result = await session.execute(
        select(Account)
        .options(selectinload(Account.pool_memberships).selectinload(AccountPoolMember.pool))
        .where(Account.status == AccountStatus.ACTIVE)
        .order_by(Account.created_at.asc())
    )
    active_accounts = result.scalars().all()
    sem = asyncio.Semaphore(4)

    async def _sync_one(acc: Account) -> tuple[Account, bool, str]:
        async with sem:
            try:
                creds = (
                    encryptor.decrypt_dict(acc.encrypted_credentials)
                    if acc.encrypted_credentials
                    else {}
                )
            except Exception:
                return acc, False, "Could not decrypt account credentials."
            res = await sync_account_capabilities(
                acc,
                creds,
                network_config=net_cfg,
                transport=transport,
            )
            acc.plan_tier = res.plan_tier
            acc.plan_source = res.plan_source
            if res.models or res.ok:
                acc.available_models_json = json.dumps([m.model_dump() for m in res.models])
            if res.usage_snapshot is not None:
                acc.usage_snapshot_json = json.dumps(res.usage_snapshot)
            acc.models_synced_at = utc_now()
            return acc, res.ok, res.detail

    outcomes = await asyncio.gather(*(_sync_one(acc) for acc in active_accounts))
    await session.commit()

    responses: list[AccountSyncResponse] = []
    succeeded = 0
    for acc, ok, detail in outcomes:
        if ok:
            succeeded += 1
        reloaded = await _load_account(session, acc.id)
        responses.append(
            AccountSyncResponse(
                ok=ok,
                detail=detail,
                account=_serialize_account(reloaded, encryptor, pool_router),
            )
        )

    return SyncAllResponse(
        total=len(responses),
        succeeded=succeeded,
        failed=len(responses) - succeeded,
        results=responses,
    )


@router.post("/{account_id}/sync-models", response_model=AccountSyncResponse)
async def sync_account_models(
    account_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountSyncResponse:
    """Discover and persist plan tier, unlocked models, and quota snapshot for one account."""
    account = await _load_account(session, account_id)
    encryptor: CredentialEncryptor = request.app.state.encryptor
    pool_router: SmartPoolRouter = request.app.state.pool_router
    network_manager: NetworkManager = request.app.state.network_manager
    transport = getattr(request.app.state, "discovery_transport", None)

    try:
        creds = (
            encryptor.decrypt_dict(account.encrypted_credentials)
            if account.encrypted_credentials
            else {}
        )
    except Exception:
        return AccountSyncResponse(
            ok=False,
            detail="Could not decrypt account credentials.",
            account=_serialize_account(account, encryptor, pool_router),
        )

    res = await sync_account_capabilities(
        account,
        creds,
        network_config=network_manager.get_config(),
        transport=transport,
    )
    account.plan_tier = res.plan_tier
    account.plan_source = res.plan_source
    if res.models or res.ok:
        account.available_models_json = json.dumps([m.model_dump() for m in res.models])
    if res.usage_snapshot is not None:
        account.usage_snapshot_json = json.dumps(res.usage_snapshot)
    account.models_synced_at = utc_now()
    await session.commit()

    reloaded = await _load_account(session, account.id)
    return AccountSyncResponse(
        ok=res.ok,
        detail=res.detail,
        account=_serialize_account(reloaded, encryptor, pool_router),
    )


@router.post("/{account_id}/test", response_model=AccountTestResponse)
async def test_account(
    account_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountTestResponse:
    """Run a live health check against the account's resolved provider adapter."""
    await _load_account(session, account_id)
    pool_router: SmartPoolRouter = request.app.state.pool_router
    result = await pool_router.test_account(account_id)
    return AccountTestResponse(
        ok=result.ok,
        latency_ms=result.latency_ms,
        detail=result.detail,
    )


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    account_id: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> Response:
    """Delete an account and cascade-remove its pool memberships."""
    account = await _load_account(session, account_id)
    await session.delete(account)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
