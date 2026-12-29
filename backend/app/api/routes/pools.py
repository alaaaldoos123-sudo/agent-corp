"""REST API routes for managing AccountPools and ordered many-to-many memberships."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Account, AccountPool, AccountPoolMember, AccountStatus, AuthType
from app.db.session import get_db_session
from app.providers.model_sync import parse_stored_models
from app.providers.router import SmartPoolRouter
from app.schemas.account import (
    AccountPoolCreate,
    AccountPoolRead,
    AccountPoolUpdate,
    PoolMemberInput,
    PoolMemberRead,
    PoolModelOptionRead,
    PoolModelsResponse,
)

router = APIRouter(prefix="/pools", tags=["pools"])


def _serialize_pool(pool: AccountPool, pool_router: SmartPoolRouter) -> AccountPoolRead:
    ordered_memberships = sorted(
        pool.memberships,
        key=lambda m: (m.priority, m.account_id),
    )
    members: list[PoolMemberRead] = []
    counts = {
        AccountStatus.ACTIVE: 0,
        AccountStatus.COOLDOWN: 0,
        AccountStatus.EXPIRED: 0,
        AccountStatus.DISABLED: 0,
    }
    for membership in ordered_memberships:
        acc = membership.account
        if acc is None:
            continue
        counts[acc.status] = counts.get(acc.status, 0) + 1
        members.append(
            PoolMemberRead(
                account_id=acc.id,
                label=acc.label,
                provider=acc.provider,
                auth_type=acc.auth_type,
                status=acc.status,
                priority=membership.priority,
                in_flight=pool_router.get_in_flight(acc.id),
            )
        )

    return AccountPoolRead(
        id=pool.id,
        name=pool.name,
        strategy=pool.strategy,
        fallback_pool_name=pool.fallback_pool_name,
        description=pool.description,
        members=members,
        active_count=counts[AccountStatus.ACTIVE],
        cooldown_count=counts[AccountStatus.COOLDOWN],
        expired_count=counts[AccountStatus.EXPIRED],
        disabled_count=counts[AccountStatus.DISABLED],
        created_at=pool.created_at,
        updated_at=pool.updated_at,
    )


async def _load_pool(session: AsyncSession, pool_id: str) -> AccountPool:
    pool = await session.scalar(
        select(AccountPool)
        .options(selectinload(AccountPool.memberships).selectinload(AccountPoolMember.account))
        .execution_options(populate_existing=True)
        .where(AccountPool.id == pool_id)
    )
    if pool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pool '{pool_id}' was not found.",
        )
    return pool


async def _replace_pool_members(
    session: AsyncSession,
    pool: AccountPool,
    members: list[PoolMemberInput],
) -> None:
    deduped: dict[str, int] = {}
    for entry in members:
        deduped[entry.account_id] = entry.priority

    if deduped:
        result = await session.execute(
            select(Account.id).where(Account.id.in_(list(deduped.keys())))
        )
        found_ids = set(result.scalars().all())
        missing = [acc_id for acc_id in deduped if acc_id not in found_ids]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown account ID(s): {', '.join(missing)}.",
            )

    existing_by_account_id = {m.account_id: m for m in pool.memberships}
    for acc_id, membership in list(existing_by_account_id.items()):
        if acc_id not in deduped:
            await session.delete(membership)

    for acc_id, priority in deduped.items():
        if acc_id in existing_by_account_id:
            existing_by_account_id[acc_id].priority = priority
        else:
            session.add(
                AccountPoolMember(
                    account_id=acc_id,
                    pool_id=pool.id,
                    priority=priority,
                )
            )
    await session.flush()


@router.get("", response_model=list[AccountPoolRead])
async def list_pools(
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[AccountPoolRead]:
    """List all account pools with ordered members and health summaries."""
    result = await session.execute(
        select(AccountPool)
        .options(selectinload(AccountPool.memberships).selectinload(AccountPoolMember.account))
        .order_by(AccountPool.name.asc())
    )
    pools = result.scalars().all()
    pool_router: SmartPoolRouter = request.app.state.pool_router
    return [_serialize_pool(pool, pool_router) for pool in pools]


@router.post("", response_model=AccountPoolRead, status_code=status.HTTP_201_CREATED)
async def create_pool(
    payload: AccountPoolCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountPoolRead:
    """Create a new logical account pool."""
    name = payload.name.strip()
    fallback_name = payload.fallback_pool_name.strip() if payload.fallback_pool_name else None
    if fallback_name and fallback_name == name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A pool cannot use itself as its fallback pool.",
        )

    existing = await session.scalar(select(AccountPool).where(AccountPool.name == name))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Pool '{name}' already exists.",
        )

    pool = AccountPool(
        name=name,
        strategy=payload.strategy,
        fallback_pool_name=fallback_name,
        description=payload.description,
    )
    session.add(pool)
    await session.flush()

    if payload.members:
        await session.refresh(pool, attribute_names=["memberships"])
        await _replace_pool_members(session, pool, payload.members)

    await session.commit()
    reloaded = await _load_pool(session, pool.id)
    pool_router: SmartPoolRouter = request.app.state.pool_router
    return _serialize_pool(reloaded, pool_router)


@router.patch("/{pool_id}", response_model=AccountPoolRead)
async def update_pool(
    pool_id: str,
    payload: AccountPoolUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountPoolRead:
    """Update pool strategy, description, fallback pool, or ordered member list."""
    pool = await _load_pool(session, pool_id)
    fields_set = payload.model_fields_set

    if "strategy" in fields_set and payload.strategy is not None:
        pool.strategy = payload.strategy
    if "description" in fields_set:
        pool.description = payload.description
    if "fallback_pool_name" in fields_set:
        fallback_name = payload.fallback_pool_name.strip() if payload.fallback_pool_name else None
        if fallback_name == pool.name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A pool cannot use itself as its fallback pool.",
            )
        pool.fallback_pool_name = fallback_name
    if "members" in fields_set and payload.members is not None:
        await _replace_pool_members(session, pool, payload.members)

    await session.commit()
    reloaded = await _load_pool(session, pool_id)
    pool_router: SmartPoolRouter = request.app.state.pool_router
    return _serialize_pool(reloaded, pool_router)


@router.get("/{pool_name}/models", response_model=PoolModelsResponse)
async def get_pool_models(
    pool_name: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> PoolModelsResponse:
    """Aggregate deduplicated unlocked models & coverage counts across a pool's accounts."""
    pool = await session.scalar(
        select(AccountPool)
        .options(selectinload(AccountPool.memberships).selectinload(AccountPoolMember.account))
        .where(AccountPool.name == pool_name)
    )
    if pool is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pool '{pool_name}' was not found.",
        )

    members = [m.account for m in pool.memberships if m.account is not None]
    active_members = [a for a in members if a.status == AccountStatus.ACTIVE]
    eligible = active_members or [a for a in members if a.status != AccountStatus.DISABLED]
    has_gateway_accounts = any(a.auth_type != AuthType.CLI_BRIDGE for a in eligible)

    synced_count = 0
    aggregated: dict[str, PoolModelOptionRead] = {}
    for acc in eligible:
        if acc.plan_source in ("plan_catalog", "manual"):
            continue
        models = parse_stored_models(acc.available_models_json)
        if not models:
            continue
        synced_count += 1
        for m in models:
            entry = aggregated.get(m.id)
            if entry is None:
                aggregated[m.id] = PoolModelOptionRead(
                    id=m.id,
                    label=m.label,
                    family=m.family,
                    effort_levels=list(m.effort_levels),
                    default_effort=m.default_effort,
                    is_default=m.is_default,
                    badge=m.badge,
                    source=m.source,
                    available_accounts=1,
                    account_labels=[acc.label],
                    plan_tiers=[acc.plan_tier] if acc.plan_tier else [],
                )
            else:
                if acc.label not in entry.account_labels:
                    entry.account_labels.append(acc.label)
                    entry.available_accounts = len(entry.account_labels)
                if acc.plan_tier and acc.plan_tier not in entry.plan_tiers:
                    entry.plan_tiers.append(acc.plan_tier)
                for lvl in m.effort_levels:
                    if lvl not in entry.effort_levels:
                        entry.effort_levels.append(lvl)
                if m.is_default:
                    entry.is_default = True

    sorted_models = sorted(
        aggregated.values(),
        key=lambda item: (item.family.lower(), not item.is_default, item.label.lower()),
    )
    return PoolModelsResponse(
        pool_name=pool.name,
        active_accounts=len(active_members),
        synced_accounts=synced_count,
        has_gateway_accounts=has_gateway_accounts,
        models=sorted_models,
    )


@router.delete("/{pool_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pool(
    pool_id: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> Response:
    """Delete an account pool and its membership links."""
    pool = await _load_pool(session, pool_id)
    await session.delete(pool)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
