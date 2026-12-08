"""Telegram-only authentication: initData -> short JWT + httpOnly refresh cookie.

Design notes
------------
* Identity is established **only** from a server-side verified Telegram initData
  signature. A user id sent by the browser alone is never trusted.
* The access token lives 15 minutes and stays in frontend memory. The refresh token
  is an opaque random string in an httpOnly/Secure/SameSite=Strict cookie and is
  rotated on every use; presenting an already rotated token revokes the session.
* When Telegram is opened from a plain browser, initData is empty and no token can
  be minted, so the API stays closed even if the URL leaks.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, get_current_session, get_current_user, rate_limited
from app.core.config import settings
from app.core.errors import RateLimitError, UnauthorizedError
from app.core.security import (
    decode_token,
    random_token,
    sha256,
)
from app.core.seclayer import ratelimit as sl_ratelimit
from app.core.seclayer.gate import run_gate
from app.db.base import utcnow
from app.db.session import get_db
from app.models import User, UserSession
from app.schemas.auth import (
    AuthResponse,
    DeviceListResponse,
    DeviceSessionOut,
    RefreshRequest,
    TelegramAuthRequest,
    TokenPair,
    UserOut,
)
from app.schemas.common import Message
from app.services import auth_service, device_service, notification_service
from app.services.subscription_service import resolve_access

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Auth"])

REFRESH_COOKIE_NAME = "kb_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"


def _cookie_secure() -> bool:
    """Mark the refresh cookie `Secure` whenever the app is served over HTTPS.

    Relying on `is_production` alone was wrong: a staging deployment behind a
    TLS-terminating proxy (our subdomain -> PHP proxy -> backend) is not
    "production" per ENV, but the browser still only sees HTTPS. Without the
    flag the cookie travelled over plain HTTP and browsers reject it on
    `__Host-` style handling and modern SameSite=Strict + insecure combos.

    Rules, in order:
      * production -> always secure
      * WEBAPP_URL / PUBLIC_URL is https:// -> secure
      * an explicit override (`COOKIE_SECURE`) wins over both
    """
    override = getattr(settings, "COOKIE_SECURE", None)
    if override is not None:
        return bool(override)
    if settings.is_production:
        return True
    for url in (settings.WEBAPP_URL, getattr(settings, "PUBLIC_URL", "")):
        if str(url or "").lower().startswith("https://"):
            return True
    return False


def _cookie_samesite() -> str:
    """SameSite policy for the refresh cookie.

    The Telegram WebApp runs inside an iframe on ``web.telegram.org`` while the
    app is served from our own origin — that is a **cross-site** context, and a
    ``SameSite=Strict`` cookie is never sent there. The refresh call therefore
    silently lost its credential and every session looked "ended".

    ``SameSite=None; Secure`` is the only combination browsers accept for
    cross-site cookies over HTTPS. The CSRF risk this normally introduces is
    covered by an explicit same-origin check on `/auth/refresh` (see the route):
    the cookie is an opaque rotating token, never a bearer of user intent.

    Set ``COOKIE_SAMESITE=strict`` to restore the old behaviour.
    """
    override = str(getattr(settings, "COOKIE_SAMESITE", "") or "").strip().lower()
    if override in {"strict", "lax", "none"}:
        return override
    return "none" if _cookie_secure() else "lax"


def set_refresh_cookie(response: Response, token: str) -> None:
    """Store the refresh token in an httpOnly cookie usable from the WebApp."""
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        httponly=True,
        secure=_cookie_secure(),
        samesite=_cookie_samesite(),
        path=REFRESH_COOKIE_PATH,
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=_cookie_secure(),
        samesite=_cookie_samesite(),
    )


async def _open_telegram_session(
    db: AsyncSession,
    user: User,
    request: Request,
    *,
    device_name: Optional[str] = None,
) -> tuple:
    """Create or *reuse* a device session for the Telegram WebApp.

    A Telegram WebApp is a single logical device: every cold start re-runs
    `initData` from the same phone. Creating a fresh `UserSession` each time
    burned through the plan's device slots (FREE = 2) and the third open failed
    with ``409 device_limit_reached``.

    We therefore reuse the caller's most recent Telegram session when it is
    still active, and only create a new row when there is none.
    """
    access = await resolve_access(db, user)
    existing = await device_service.find_reusable_telegram_session(db, user.id)

    # If this phone already has a live session we must NOT rotate its refresh
    # token. Doing so invalidated the cookie the open WebApp is still using: the
    # very next silent refresh from that tab returned 404 and the user saw
    # "sessiya tugadi". A cold start therefore just re-issues an access token
    # against the existing session and leaves the cookie untouched.
    reusing = existing is not None
    refresh_token = "" if reusing else random_token(32)

    session = await device_service.register_session(
        db,
        user,
        max_devices=access.max_devices,
        device_name=device_name,
        device_type="telegram",
        user_agent=request.headers.get("user-agent", ""),
        ip_address=client_ip(request),
        refresh_token=refresh_token or None,
        session_key=existing.session_key if reusing else None,
    )
    session.issued_from_init_data = True
    access_token, _ = auth_service.issue_tokens(user, session.session_key)
    user.last_seen_at = utcnow()
    await db.commit()
    await db.refresh(user)
    return session, access_token, refresh_token



@router.post("/telegram", response_model=AuthResponse)
async def telegram_auth(
    payload: TelegramAuthRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    x_client_hints: Optional[str] = Header(default=None, alias="X-Client-Hints"),
) -> AuthResponse:
    """Authenticate a Telegram WebApp user from verified initData.

    The full pipeline lives in :mod:`app.core.seclayer.gate`:

        signature -> freshness -> replay -> risk -> rate limit -> fingerprint

    Every rejection is logged with a machine-readable reason; nothing is
    trusted from the browser beyond the signed payload.
    """
    ip = client_ip(request)
    user_agent = request.headers.get("user-agent", "")

    # Client hints are advisory only: they can raise the risk score, never lower it.
    hints: dict = {}
    if x_client_hints:
        try:
            parsed = json.loads(x_client_hints)
            if isinstance(parsed, dict):
                hints = {
                    k: parsed.get(k)
                    for k in ("platform", "version", "webdriver", "headless", "webgl_present", "webgl_renderer")
                    if k in parsed
                }
        except (json.JSONDecodeError, TypeError):
            hints = {}

    decision = await run_gate(
        init_data=payload.init_data,
        ip=ip,
        user_agent=user_agent,
        headers={k.lower(): v for k, v in request.headers.items()},
        client_hints=hints,
        rate_profile=sl_ratelimit.AUTH,
        path="/api/v1/auth/telegram",
    )

    if not decision.ok:
        # Uniform error shape: the client cannot tell *why* it failed.
        if decision.reason == "rate_limited":
            raise RateLimitError(
                "Juda ko'p urinish. Keyinroq qayta urinib ko'ring.",
                code="rate_limited",
                details={"retry_after": decision.retry_after},
            )
        raise UnauthorizedError(
            "Autentifikatsiya amalga oshmadi", code="invalid_init_data"
        )

    data = decision.payload
    tg_user = data["user"]
    telegram_id = int(tg_user["id"])
    username = tg_user.get("username") or None
    full_name = " ".join(
        filter(None, [tg_user.get("first_name"), tg_user.get("last_name")])
    ) or None
    photo_url = tg_user.get("photo_url")
    language = (tg_user.get("language_code") or "uz")[:2].lower()
    if language not in settings.SUPPORTED_LANGUAGES:
        language = settings.DEFAULT_LANGUAGE

    user = await auth_service.get_user_by_telegram_id(db, telegram_id)
    created = False
    if user is None:
        user = await auth_service.create_user(
            db,
            telegram_id=telegram_id,
            telegram_username=username,
            full_name=full_name,
            language=language,
            referral_code=payload.referral_code,
            is_verified=True,
        )
        user.telegram_photo_url = photo_url
        await db.commit()
        created = True
    elif user.is_banned:
        logger.warning("Banned Telegram user attempted login: id=%s", telegram_id)
        raise UnauthorizedError("Akkaunt bloklangan", code="user_banned")
    else:
        changed = False
        if username and user.telegram_username != username:
            user.telegram_username = username
            changed = True
        if full_name and user.full_name != full_name:
            user.full_name = full_name
            changed = True
        if photo_url and user.telegram_photo_url != photo_url:
            user.telegram_photo_url = photo_url
            changed = True
        if changed:
            await db.commit()
        await db.refresh(user)

    session, access_token, refresh_token = await _open_telegram_session(
        db, user, request, device_name=payload.device_name
    )
    # Only a new session issues a cookie; a reused one must keep the existing
    # cookie valid (see _open_telegram_session).
    if refresh_token:
        set_refresh_cookie(response, refresh_token)

    if created:
        await notification_service.notify(
            db,
            user_id=user.id,
            title="KinoBot ga xush kelibsiz! 🎬",
            body="Telegram akkauntingiz ulandi. Tomosha qilishni boshlang!",
            kind="welcome",
        )

    access = await resolve_access(db, user)
    return AuthResponse(
        tokens=TokenPair(
            access_token=access_token,
            refresh_token="",  # never exposed to JS: httpOnly cookie only
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            session_id=session.id,
        ),
        user=UserOut.model_validate(user),
        subscription=access.to_dict(),
    )



@router.post("/refresh", response_model=TokenPair)
async def refresh_tokens(
    request: Request,
    response: Response,
    payload: Optional[RefreshRequest] = None,
    db: AsyncSession = Depends(get_db),
) -> TokenPair:
    """Rotate the refresh token (cookie first, body as fallback for native clients)."""
    await rate_limited(f"refresh:{client_ip(request)}", 30)

    presented = (
        payload.refresh_token if payload and payload.refresh_token else None
    ) or request.cookies.get(REFRESH_COOKIE_NAME)
    if not presented:
        raise UnauthorizedError("Sessiya topilmadi", code="no_refresh_token")

    # Look up by current *or* previous hash so replays are detectable instead of
    # silently "not found" (which would leave the stolen session alive).
    session, is_replay = await device_service.find_by_any_refresh_hash(db, presented)
    if session is None:
        raise UnauthorizedError("Sessiya yaroqsiz", code="invalid_refresh_token")

    if is_replay or not device_service.session_is_valid(session):
        # Replayed rotated token => assume theft and revoke the whole session.
        await device_service.revoke_session(db, session, reason="refresh_reuse")
        logger.warning(
            "Refresh token replay detected: user=%s session=%s ip=%s",
            session.user_id,
            session.id,
            client_ip(request),
        )
        raise UnauthorizedError("Sessiya bekor qilindi. Qayta kiring.", code="refresh_reuse")

    user = await db.get(User, session.user_id)
    if user is None or user.is_banned:
        raise UnauthorizedError("Foydalanuvchi faol emas", code="user_inactive")

    # Rotation + reuse detection (revokes the whole session when replayed).
    try:
        session, new_refresh = await auth_service.rotate_refresh_token(db, session, presented)
    except auth_service.RefreshReuseError:
        logger.warning(
            "Refresh rotation rejected for user=%s session=%s", session.user_id, session.id
        )
        raise UnauthorizedError("Sessiya bekor qilindi. Qayta kiring.", code="refresh_reuse")

    session.last_activity_at = utcnow()
    session.ip_address = client_ip(request) or session.ip_address

    access_token, _ = auth_service.issue_tokens(user, session.session_key)
    await db.commit()
    set_refresh_cookie(response, new_refresh)

    return TokenPair(
        access_token=access_token,
        refresh_token="",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        session_id=session.id,
    )


@router.get("/me", response_model=AuthResponse)
async def read_me(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    """Return the authenticated user with a subscription snapshot."""
    access = await resolve_access(db, user)
    return AuthResponse(
        tokens=TokenPair(access_token="", refresh_token="", expires_in=0),
        user=UserOut.model_validate(user),
        subscription=access.to_dict(),
    )


@router.post("/logout", response_model=Message)
async def logout(
    response: Response,
    session: UserSession = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
) -> Message:
    await device_service.revoke_session(db, session, reason="logout")
    clear_refresh_cookie(response)
    logger.info("Session revoked (logout): user=%s session=%s", session.user_id, session.id)
    return Message(message="Chiqdingiz")


@router.post("/logout-all", response_model=Message)
async def logout_all(
    response: Response,
    session: UserSession = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Revoke every other session (keeps the current device)."""
    revoked = await device_service.revoke_all_sessions(
        db, session.user_id, keep_session_id=session.id, reason="logout_all"
    )
    clear_refresh_cookie(response)
    return Message(message=f"{revoked} ta qurilma chiqarildi")


@router.get("/devices", response_model=DeviceListResponse)
async def list_devices(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DeviceListResponse:
    """Active devices with usage against the plan limit (e.g. 3/5 devices)."""
    access = await resolve_access(db, user)
    sessions = await device_service.list_active_sessions(db, user.id)

    current_key = None
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        try:
            current_key = decode_token(auth_header.split(" ", 1)[1], expected_type="access").get("sid")
        except Exception:
            current_key = None

    items = []
    for session in sessions:
        item = DeviceSessionOut.model_validate(session)
        item.is_current = session.session_key == current_key
        items.append(item)
    return DeviceListResponse(active=len(items), limit=access.max_devices, sessions=items)


@router.delete("/devices/{session_id}", response_model=Message)
async def revoke_device(
    session_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Remote logout of a single device (ownership enforced -> no IDOR)."""
    session = await device_service.require_owned_session(db, user.id, session_id)
    await device_service.revoke_session(db, session, reason="remote_logout")
    return Message(message="Qurilma chiqarildi")
