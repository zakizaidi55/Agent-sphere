import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.config import get_settings
from app.core.database import get_db
from app.core.rate_limit import enforce_rate_limit
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.core.tenant_context import get_user_db_context
from app.models.identity import (
    Membership,
    MembershipStatus,
    RefreshToken,
    Role,
    Tenant,
    User,
)
from app.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    MeResponse,
    MembershipSummary,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    TokenPairResponse,
    UserRead,
)

router = APIRouter(prefix="/auth", tags=["auth"])

settings = get_settings()

REFRESH_COOKIE_NAME = "refresh_token"
REFRESH_COOKIE_PATH = "/api/v1/auth"

# A real (but useless) Argon2 hash, used only to keep login's response
# timing roughly constant whether or not the submitted email exists --
# avoids giving an attacker a timing-based user-enumeration oracle.
_DUMMY_PASSWORD_HASH = hash_password("not-a-real-password-used-only-for-timing")


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=settings.environment != "development",
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 86400,
        path=REFRESH_COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE_NAME, path=REFRESH_COOKIE_PATH)


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    """Registers a new global user account. Does not create or join any
    organization -- that's a separate, explicit step
    (`POST /api/v1/organizations` or accepting an invitation)."""
    email = payload.email.lower()
    enforce_rate_limit(
        request,
        scope="register",
        discriminator=email,
        max_attempts=settings.rate_limit_register_max_attempts,
        window_seconds=settings.rate_limit_register_window_seconds,
    )

    existing = await db.execute(select(User.id).where(User.email == email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email already registered"
        )

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        first_name=payload.first_name,
        last_name=payload.last_name,
        is_active=True,
        is_verified=False,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email already registered"
        ) from exc

    await record_audit_event(
        db,
        action="auth.register",
        resource_type="user",
        resource_id=str(user.id),
        user_id=user.id,
        ip_address=_client_ip(request),
    )
    await db.refresh(user, attribute_names=["created_at", "updated_at"])
    await db.commit()

    return UserRead.model_validate(user)


@router.post("/login", response_model=TokenPairResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenPairResponse:
    email = payload.email.lower()
    enforce_rate_limit(
        request,
        scope="login",
        discriminator=email,
        max_attempts=settings.rate_limit_login_max_attempts,
        window_seconds=settings.rate_limit_login_window_seconds,
    )

    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    # Generic error for every failure mode (unknown email, wrong password,
    # inactive account) -- never reveal which one it was.
    generic_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password"
    )

    if user is None:
        verify_password(payload.password, _DUMMY_PASSWORD_HASH)  # timing parity
        await record_audit_event(
            db,
            action="auth.login_failed",
            resource_type="user",
            metadata={"email": email, "reason": "unknown_email"},
            ip_address=_client_ip(request),
        )
        await db.commit()
        raise generic_error

    if not user.is_active or not verify_password(payload.password, user.password_hash):
        await record_audit_event(
            db,
            action="auth.login_failed",
            resource_type="user",
            user_id=user.id,
            metadata={"reason": "bad_credentials_or_inactive"},
            ip_address=_client_ip(request),
        )
        await db.commit()
        raise generic_error

    access_token = create_access_token(user_id=str(user.id), email=user.email)
    raw_refresh, refresh_hash = generate_refresh_token()
    family_id = uuid.uuid4()
    expires_at = datetime.now(UTC) + timedelta(days=settings.refresh_token_expire_days)
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=family_id,
            token_hash=refresh_hash,
            expires_at=expires_at,
        )
    )

    await record_audit_event(
        db,
        action="auth.login_success",
        resource_type="user",
        user_id=user.id,
        ip_address=_client_ip(request),
    )
    await db.commit()

    _set_refresh_cookie(response, raw_refresh)
    return TokenPairResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.post("/refresh", response_model=TokenPairResponse)
async def refresh(
    payload: RefreshRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenPairResponse:
    """Validates + rotates a refresh token. If the presented token was
    already rotated once before (i.e. it's being replayed), the entire
    token family is revoked -- that's a strong signal the token leaked."""
    raw_token = payload.refresh_token or request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing refresh token"
        )

    token_hash = hash_refresh_token(raw_token)
    result = await db.execute(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash)
    )
    token_row = result.scalar_one_or_none()

    invalid_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
    )
    if token_row is None:
        raise invalid_error

    now = datetime.now(UTC)

    if token_row.revoked_at is not None:
        # Reuse/replay of an already-rotated (or already-logged-out)
        # token: treat the whole family as compromised.
        await db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == token_row.family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await record_audit_event(
            db,
            action="auth.refresh_token_reuse_detected",
            resource_type="refresh_token",
            resource_id=str(token_row.id),
            user_id=token_row.user_id,
            ip_address=_client_ip(request),
        )
        await db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has already been used; session revoked",
        )

    if token_row.expires_at < now:
        raise invalid_error

    user = await db.get(User, token_row.user_id)
    if user is None or not user.is_active:
        raise invalid_error

    # Rotate: revoke the presented token, issue a new one in the same family.
    token_row.revoked_at = now
    new_raw, new_hash = generate_refresh_token()
    new_row = RefreshToken(
        user_id=user.id,
        family_id=token_row.family_id,
        token_hash=new_hash,
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(new_row)

    access_token = create_access_token(user_id=str(user.id), email=user.email)

    await record_audit_event(
        db,
        action="auth.token_refreshed",
        resource_type="refresh_token",
        resource_id=str(new_row.id),
        user_id=user.id,
        ip_address=_client_ip(request),
    )
    await db.commit()

    _set_refresh_cookie(response, new_raw)
    return TokenPairResponse(
        access_token=access_token,
        refresh_token=new_raw,
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.post("/logout", response_model=MessageResponse)
async def logout(
    payload: LogoutRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    raw_token = payload.refresh_token or request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_token:
        token_hash = hash_refresh_token(raw_token)
        result = await db.execute(
            select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        )
        token_row = result.scalar_one_or_none()
        if token_row is not None and token_row.revoked_at is None:
            token_row.revoked_at = datetime.now(UTC)
            await record_audit_event(
                db,
                action="auth.logout",
                resource_type="refresh_token",
                resource_id=str(token_row.id),
                user_id=token_row.user_id,
                ip_address=_client_ip(request),
            )
            await db.commit()

    _clear_refresh_cookie(response)
    return MessageResponse(message="Logged out")


@router.get("/me", response_model=MeResponse)
async def get_me(
    db: AsyncSession = Depends(get_db),
    user_id: uuid.UUID = Depends(get_user_db_context),
) -> MeResponse:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )

    result = await db.execute(
        select(Membership, Tenant, Role)
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .join(Role, Role.id == Membership.role_id)
        .where(
            Membership.user_id == user_id, Membership.status == MembershipStatus.active
        )
    )
    memberships = [
        MembershipSummary(
            tenantId=tenant.id,
            tenantName=tenant.name,
            tenantSlug=tenant.slug,
            roleId=role.id,
            roleName=role.name,
            status=membership.status.value,
        )
        for membership, tenant, role in result.all()
    ]

    return MeResponse(user=UserRead.model_validate(user), memberships=memberships)


# --- Development-only convenience endpoint (unchanged from Milestone 2) ---


class DevTokenRequest(BaseModel):
    email: str = "dev@agentsphere.local"
    # Only used to give a clearer error message if the seed data is
    # missing; the token itself carries no tenant claim — tenant context is
    # always re-derived from Membership rows on each request.
    tenant_slug: str = "dev-tenant"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/dev-token", response_model=TokenResponse)
async def issue_dev_token(
    payload: DevTokenRequest, db: AsyncSession = Depends(get_db)
) -> TokenResponse:
    """Development-only convenience endpoint for minting a test JWT for a
    seeded dev user (see `app/db/seed.py`).

    This endpoint is disabled unless `environment == "development"`. In
    every other environment, user identity must come from a real login
    (`/auth/login`) or registration + login.
    """
    if settings.environment != "development":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    result = await db.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No seeded user with email {payload.email!r}. "
                "Run `python -m app.db.seed` first."
            ),
        )

    tenant_result = await db.execute(
        select(Tenant).where(Tenant.slug == payload.tenant_slug)
    )
    if tenant_result.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No seeded tenant with slug {payload.tenant_slug!r}. "
                "Run `python -m app.db.seed` first."
            ),
        )

    token = create_access_token(user_id=str(user.id), email=user.email)
    return TokenResponse(access_token=token)
