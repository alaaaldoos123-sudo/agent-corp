"""REST API routes for managing provider accounts and encrypted credentials."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import CredentialEncryptor, safe_credential_hint
from app.db.models import Account, AccountPool, AccountPoolMember, AccountStatus
from app.db.session import get_db_session
from app.providers.router import SmartPoolRouter
from app.schemas.account import (
    AccountCreate,
    AccountRead,
    AccountTestResponse,
    AccountUpdate,
)

router = APIRouter(prefix="/accounts", tags=["accounts"])


def _serialize_account(
    account: Account,
    encryptor: CredentialEncryptor,
    pool_router: SmartPoolRouter,
) -> AccountRead:
    has_creds, hint = safe_credential_hint(encryptor, account.encrypted_credentials)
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
        status=account.status,
        cooldown_until=account.cooldown_until,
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
        existing_memberships = list(account.pool_memberships)
        for membership in existing_memberships:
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

    encrypted_blob = (
        encryptor.encrypt_dict(payload.credentials) if payload.credentials is not None else None
    )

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
    if "credentials" in fields_set:
        account.encrypted_credentials = (
            encryptor.encrypt_dict(payload.credentials)
            if payload.credentials is not None
            else None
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
    await session.commit()

    encryptor: CredentialEncryptor = request.app.state.encryptor
    pool_router: SmartPoolRouter = request.app.state.pool_router
    reloaded = await _load_account(session, account_id)
    return _serialize_account(reloaded, encryptor, pool_router)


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
