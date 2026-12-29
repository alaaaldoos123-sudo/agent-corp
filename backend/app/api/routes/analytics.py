"""Analytics API endpoints exposing routing telemetry and load-balancing metrics."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, AccountStatus, AccountUsageLog, utc_now
from app.db.session import get_db_session
from app.schemas.analytics import (
    AccountAnalyticsItem,
    AgentAnalyticsItem,
    AnalyticsOverviewResponse,
    AnalyticsSummary,
    AnalyticsWindow,
    PoolAccountShare,
    PoolAnalyticsItem,
    UsageEventRead,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])

_FAILOVER_OUTCOMES = frozenset({"rate_limited", "auth_expired"})


@router.get("/overview", response_model=AnalyticsOverviewResponse)
async def get_analytics_overview(
    window: AnalyticsWindow = Query(default="24h"),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AnalyticsOverviewResponse:
    """Aggregate usage, failover, and load-balancing metrics across the requested window."""
    stmt = select(AccountUsageLog).order_by(AccountUsageLog.created_at.desc())
    if window == "24h":
        stmt = stmt.where(AccountUsageLog.created_at >= utc_now() - timedelta(hours=24))
    elif window == "7d":
        stmt = stmt.where(AccountUsageLog.created_at >= utc_now() - timedelta(days=7))

    logs = (await session.execute(stmt)).scalars().all()
    accounts = (await session.execute(select(Account))).scalars().all()
    accounts_by_id = {a.id: a for a in accounts}

    active_accounts = sum(1 for a in accounts if a.status == AccountStatus.ACTIVE)
    cooldown_accounts = sum(1 for a in accounts if a.status == AccountStatus.COOLDOWN)
    expired_accounts = sum(1 for a in accounts if a.status == AccountStatus.EXPIRED)

    total_requests = len(logs)
    success_count = sum(1 for row in logs if row.outcome == "success")
    failure_count = total_requests - success_count
    failover_count = sum(1 for row in logs if row.outcome in _FAILOVER_OUTCOMES)
    success_rate = round((success_count / total_requests) * 100, 1) if total_requests else 0.0
    avg_latency = (
        round(sum(row.latency_ms for row in logs) / total_requests, 1) if total_requests else 0.0
    )
    total_prompt_chars = sum(row.prompt_chars for row in logs)
    total_response_chars = sum(row.response_chars for row in logs)

    # Group by account
    acc_groups: dict[tuple[str | None, str], list[AccountUsageLog]] = defaultdict(list)
    for row in logs:
        acc_groups[(row.account_id, row.account_label)].append(row)

    by_account: list[AccountAnalyticsItem] = []
    for (acc_id, label), rows in acc_groups.items():
        acc_obj = accounts_by_id.get(acc_id) if acc_id else None
        count = len(rows)
        ok = sum(1 for r in rows if r.outcome == "success")
        by_account.append(
            AccountAnalyticsItem(
                account_id=acc_id,
                account_label=label,
                provider=rows[0].provider,
                status=acc_obj.status.value if acc_obj else "removed",
                total_requests=count,
                success_count=ok,
                failure_count=count - ok,
                load_share_pct=round((count / total_requests) * 100, 1) if total_requests else 0.0,
                avg_latency_ms=round(sum(r.latency_ms for r in rows) / count, 1),
                last_used_at=max(r.created_at for r in rows),
            )
        )
    by_account.sort(key=lambda item: (-item.total_requests, item.account_label.lower()))

    # Group by pool
    pool_groups: dict[str, list[AccountUsageLog]] = defaultdict(list)
    for row in logs:
        pool_groups[row.pool_name or "unassigned"].append(row)

    by_pool: list[PoolAnalyticsItem] = []
    for pool_name, rows in pool_groups.items():
        count = len(rows)
        ok = sum(1 for r in rows if r.outcome == "success")
        failovers = sum(1 for r in rows if r.outcome in _FAILOVER_OUTCOMES)
        label_counts = Counter(r.account_label for r in rows)
        breakdown = [
            PoolAccountShare(
                account_label=lbl,
                requests=req_cnt,
                share_pct=round((req_cnt / count) * 100, 1),
            )
            for lbl, req_cnt in label_counts.most_common()
        ]
        by_pool.append(
            PoolAnalyticsItem(
                pool_name=pool_name,
                total_requests=count,
                success_count=ok,
                failover_count=failovers,
                avg_latency_ms=round(sum(r.latency_ms for r in rows) / count, 1),
                accounts_breakdown=breakdown,
            )
        )
    by_pool.sort(key=lambda item: (-item.total_requests, item.pool_name.lower()))

    # Group by agent
    agent_groups: dict[str, list[AccountUsageLog]] = defaultdict(list)
    for row in logs:
        if row.agent_id:
            agent_groups[row.agent_id].append(row)

    by_agent: list[AgentAnalyticsItem] = []
    for agent_id, rows in agent_groups.items():
        count = len(rows)
        ok = sum(1 for r in rows if r.outcome == "success")
        by_agent.append(
            AgentAnalyticsItem(
                agent_id=agent_id,
                total_requests=count,
                success_count=ok,
                failure_count=count - ok,
                avg_latency_ms=round(sum(r.latency_ms for r in rows) / count, 1),
            )
        )
    by_agent.sort(key=lambda item: (-item.total_requests, item.agent_id.lower()))

    recent = [
        UsageEventRead(
            id=row.id,
            account_id=row.account_id,
            account_label=row.account_label,
            provider=row.provider,
            pool_name=row.pool_name,
            agent_id=row.agent_id,
            source=row.source,
            model_used=row.model_used,
            outcome=row.outcome,
            latency_ms=row.latency_ms,
            prompt_chars=row.prompt_chars,
            response_chars=row.response_chars,
            error_excerpt=row.error_excerpt,
            created_at=row.created_at,
        )
        for row in logs[:25]
    ]

    return AnalyticsOverviewResponse(
        window=window,
        summary=AnalyticsSummary(
            total_requests=total_requests,
            success_count=success_count,
            failure_count=failure_count,
            failover_count=failover_count,
            success_rate_pct=success_rate,
            avg_latency_ms=avg_latency,
            total_prompt_chars=total_prompt_chars,
            total_response_chars=total_response_chars,
            active_accounts=active_accounts,
            cooldown_accounts=cooldown_accounts,
            expired_accounts=expired_accounts,
        ),
        by_account=by_account,
        by_pool=by_pool,
        by_agent=by_agent,
        recent_events=recent,
    )


@router.delete("/logs")
async def clear_analytics_logs(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict[str, int]:
    """Clear stored routing telemetry logs without affecting accounts or missions."""
    result = await session.execute(delete(AccountUsageLog))
    await session.commit()
    return {"deleted": int(result.rowcount or 0)}
