"""REST API routes for live outbound network & WSL proxy settings."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from app.core.network import (
    NetworkDiagnostics,
    NetworkManager,
    NetworkMode,
    detect_network_diagnostics,
)

router = APIRouter(prefix="/network", tags=["network"])


class NetworkSettingsUpdate(BaseModel):
    """Request body to switch outbound network mode without restarting the backend."""

    mode: NetworkMode
    custom_proxy_url: str | None = None


@router.get("/status", response_model=NetworkDiagnostics)
async def get_network_status(request: Request) -> NetworkDiagnostics:
    """Return active proxy mode, detected WSL host IP, and live reachability checks."""
    network_manager: NetworkManager = request.app.state.network_manager
    return await detect_network_diagnostics(network_manager.get_config())


@router.patch("/settings", response_model=NetworkDiagnostics)
async def update_network_settings(
    payload: NetworkSettingsUpdate,
    request: Request,
) -> NetworkDiagnostics:
    """Persist and immediately apply a new outbound network/proxy policy."""
    network_manager: NetworkManager = request.app.state.network_manager
    try:
        updated = network_manager.update(
            mode=payload.mode,
            custom_proxy_url=payload.custom_proxy_url,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return await detect_network_diagnostics(updated)
