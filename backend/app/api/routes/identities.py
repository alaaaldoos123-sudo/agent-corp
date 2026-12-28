"""REST API routes for CLI Doctor, AccountIdentities, and interactive login sessions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings
from app.db.models import Account, AccountIdentity, AccountPoolMember
from app.db.session import get_db_session
from app.providers.auth_flows import LoginSessionManager
from app.providers.presets import (
    SERVICE_PRESETS,
    ServiceName,
    ensure_profile_dirs,
    inspect_cli_status,
    slugify_identity,
)
from app.schemas.identity import (
    AccountIdentityCreate,
    AccountIdentityRead,
    CLIStatusRead,
    ConnectServiceRequest,
    IdentityServiceSlot,
    LoginSessionInputRequest,
    LoginSessionRead,
)

router = APIRouter(prefix="/identities", tags=["identities"])


def _serialize_identity(identity: AccountIdentity) -> AccountIdentityRead:
    accounts_by_provider = {account.provider: account for account in identity.accounts}
    slots: list[IdentityServiceSlot] = []
    for preset in SERVICE_PRESETS.values():
        linked = accounts_by_provider.get(preset.provider_type)
        pool_names = (
            sorted({m.pool.name for m in linked.pool_memberships if m.pool})
            if linked is not None
            else []
        )
        slots.append(
            IdentityServiceSlot(
                service=preset.service,
                display_name=preset.display_name,
                connected=linked is not None,
                account_id=linked.id if linked is not None else None,
                account_status=linked.status if linked is not None else None,
                pool_names=pool_names,
                default_pool=preset.default_pool,
            )
        )

    return AccountIdentityRead(
        id=identity.id,
        slug=identity.slug,
        label=identity.label,
        email=identity.email,
        profile_dir=identity.profile_dir,
        notes=identity.notes,
        services=slots,
        created_at=identity.created_at,
        updated_at=identity.updated_at,
    )


async def _generate_unique_slug(session: AsyncSession, label: str) -> str:
    base = slugify_identity(label)
    result = await session.execute(
        select(AccountIdentity.slug).where(AccountIdentity.slug.like(f"{base}%"))
    )
    existing = set(result.scalars().all())
    if base not in existing:
        return base
    counter = 2
    while f"{base}-{counter:02d}" in existing:
        counter += 1
    return f"{base}-{counter:02d}"


@router.get("/cli-status", response_model=list[CLIStatusRead])
async def get_cli_status() -> list[CLIStatusRead]:
    """CLI Doctor reporting installed status and hints for Gemini, Codex, and Copilot CLIs."""
    return [CLIStatusRead(**entry) for entry in inspect_cli_status()]


@router.get("", response_model=list[AccountIdentityRead])
async def list_identities(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[AccountIdentityRead]:
    """List all identities together with their linked Gemini/Codex/Copilot service slots."""
    result = await session.execute(
        select(AccountIdentity)
        .options(
            selectinload(AccountIdentity.accounts)
            .selectinload(Account.pool_memberships)
            .selectinload(AccountPoolMember.pool)
        )
        .order_by(AccountIdentity.created_at.asc())
    )
    identities = result.scalars().all()
    return [_serialize_identity(identity) for identity in identities]


@router.post("", response_model=AccountIdentityRead, status_code=status.HTTP_201_CREATED)
async def create_identity(
    payload: AccountIdentityCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AccountIdentityRead:
    """Create a new isolated AccountIdentity with private `0700` profile subdirectories."""
    settings: Settings = request.app.state.settings
    slug = await _generate_unique_slug(session, payload.label)
    profile_dir = (settings.profiles_dir / slug).resolve()
    ensure_profile_dirs(profile_dir)

    identity = AccountIdentity(
        slug=slug,
        label=payload.label.strip(),
        email=payload.email.strip() if payload.email else None,
        profile_dir=str(profile_dir),
        notes=payload.notes.strip() if payload.notes else None,
    )
    session.add(identity)
    await session.commit()

    reloaded = await session.scalar(
        select(AccountIdentity)
        .options(
            selectinload(AccountIdentity.accounts)
            .selectinload(Account.pool_memberships)
            .selectinload(AccountPoolMember.pool)
        )
        .execution_options(populate_existing=True)
        .where(AccountIdentity.id == identity.id)
    )
    assert reloaded is not None
    return _serialize_identity(reloaded)


@router.delete("/{identity_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_identity(
    identity_id: str,
    delete_accounts: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> Response:
    """Delete an identity (optionally deleting its linked service accounts too)."""
    identity = await session.scalar(
        select(AccountIdentity)
        .options(selectinload(AccountIdentity.accounts))
        .where(AccountIdentity.id == identity_id)
    )
    if identity is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Identity '{identity_id}' was not found.",
        )

    if delete_accounts:
        for account in list(identity.accounts):
            await session.delete(account)
        await session.flush()

    await session.delete(identity)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{identity_id}/connect/{service}", response_model=LoginSessionRead)
async def connect_identity_service(
    identity_id: str,
    service: ServiceName,
    request: Request,
    payload: ConnectServiceRequest | None = None,
) -> LoginSessionRead:
    """Start an interactive PTY login flow for the given identity and service."""
    login_manager: LoginSessionManager = request.app.state.login_manager
    opts = payload or ConnectServiceRequest()
    try:
        state = await login_manager.start_session(
            identity_id=identity_id,
            service=service,
            login_command=opts.login_command,
            completion_command=opts.completion_command,
            prompt_mode=opts.prompt_mode,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return LoginSessionRead(**state.snapshot())


@router.get("/login-sessions/{session_id}", response_model=LoginSessionRead)
async def get_login_session(session_id: str, request: Request) -> LoginSessionRead:
    """Poll the live state, extracted auth URL / device code, and output lines."""
    login_manager: LoginSessionManager = request.app.state.login_manager
    state = login_manager.get_session(session_id)
    if state is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Login session '{session_id}' was not found.",
        )
    return LoginSessionRead(**state.snapshot())


@router.post("/login-sessions/{session_id}/input", response_model=LoginSessionRead)
async def send_login_session_input(
    session_id: str,
    payload: LoginSessionInputRequest,
    request: Request,
) -> LoginSessionRead:
    """Forward user input (e.g., verification code or Enter) to the active login PTY."""
    login_manager: LoginSessionManager = request.app.state.login_manager
    try:
        state = await login_manager.send_input(
            session_id,
            payload.text,
            append_newline=payload.append_newline,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return LoginSessionRead(**state.snapshot())


@router.post("/login-sessions/{session_id}/confirm", response_model=LoginSessionRead)
async def confirm_login_session(session_id: str, request: Request) -> LoginSessionRead:
    """Confirm login completion, close the PTY, and provision/activate the linked Account."""
    login_manager: LoginSessionManager = request.app.state.login_manager
    try:
        state = await login_manager.confirm(session_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return LoginSessionRead(**state.snapshot())


@router.post("/login-sessions/{session_id}/cancel", response_model=LoginSessionRead)
async def cancel_login_session(session_id: str, request: Request) -> LoginSessionRead:
    """Cancel and cleanly terminate a running interactive login session."""
    login_manager: LoginSessionManager = request.app.state.login_manager
    try:
        state = await login_manager.cancel(session_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return LoginSessionRead(**state.snapshot())
