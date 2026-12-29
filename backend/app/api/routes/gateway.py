"""Unified gateway test endpoint routing completion requests through SmartPoolRouter."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from app.providers.base import ProviderRequest
from app.providers.exceptions import (
    PoolExhaustedError,
    PoolNotFoundError,
    ProviderError,
)
from app.providers.router import SmartPoolRouter
from app.schemas.account import GatewayCompleteRequest, GatewayCompleteResponse

router = APIRouter(prefix="/gateway", tags=["gateway"])


@router.post("/complete", response_model=GatewayCompleteResponse)
async def gateway_complete(
    payload: GatewayCompleteRequest,
    request: Request,
) -> GatewayCompleteResponse:
    """Route a chat completion request across a pool with automatic failover telemetry."""
    pool_router: SmartPoolRouter = request.app.state.pool_router
    provider_request = ProviderRequest(
        messages=payload.messages,
        model=payload.model_override,
        effort=payload.effort,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
    )

    try:
        if payload.account_id:
            routed = await pool_router.complete_for_account(
                payload.account_id,
                provider_request,
                source="test_verify",
            )
        else:
            routed = await pool_router.complete(
                payload.pool_name,
                provider_request,
                source="test_verify",
            )
    except PoolNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.message,
        ) from exc
    except PoolExhaustedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "message": exc.message,
                "pool_name": exc.pool_name,
                "failover_trace": exc.failover_trace,
            },
        ) from exc
    except ProviderError as exc:
        raise HTTPException(
            status_code=exc.status_code if exc.status_code == 404 else status.HTTP_502_BAD_GATEWAY,
            detail=exc.message,
        ) from exc

    return GatewayCompleteResponse(
        content=routed.response.content,
        model=routed.response.model,
        provider=routed.response.provider,
        usage=routed.response.usage,
        used_account_id=routed.used_account_id,
        used_account_label=routed.used_account_label,
        used_pool_name=routed.used_pool_name,
        latency_ms=routed.latency_ms,
        attempts=routed.attempts,
        failover_trace=routed.failover_trace,
    )
