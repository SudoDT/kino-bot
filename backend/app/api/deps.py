"""Shared FastAPI dependencies: current user, admin guard, rate limiting."""
from __future__ import annotations

import logging
import time
from typing import Optional

import jwt
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import ForbiddenError, RateLimitError, UnauthorizedError
from app.core.security import constant_compare, decode_token
from app.db.session import get_db
from app.models import Admin, AdminRole, User, UserSession
from app.models import AdminVerification as verification_model
from app.services import device_service

logger = logging.getLogger(__name__)

bearer_scheme = HTTPBearer(auto_error=False)


def client_ip(request: Request) -> Optional[str]:
    """Real client IP, resistant to header spoofing.

    `X-Forwarded-For` / `X-Real-IP` are trusted **only** when the immediate peer is
    a configured trusted proxy (nginx on the same host by default). Otherwise a
    client could rotate the header on every request and bypass per-IP rate limits,
    lockouts and device fingerprints.
    """
    peer = request.client.host if request.client else None
    forwarded = request.headers.get("x-forwarded-for")
    real = request.headers.get("x-real-ip")

    if peer and is_trusted_proxy(peer):
        if forwarded:
            # Right-most non-trusted hop is the real client; take the first entry
            # that nginx appended (left-most is client-supplied).
            hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
            for hop in reversed(hops):
                if not is_trusted_proxy(hop):
                    return hop
            if hops:
                return hops[0]
        if real:
            return real.strip()
    return peer


def is_trusted_proxy(ip: str) -> bool:
    """True when `ip` belongs to TRUSTED_PROXIES (defaults to loopback)."""
    import ipaddress

    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False

    for entry in settings.TRUSTED_PROXIES:
        try:
            if address in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


# ---------------------------------------------------------------------------
# rate limiting: Redis when configured, otherwise an in-process sliding window
# ---------------------------------------------------------------------------
_buckets: dict = {}
_redis_client = None


async def _redis():
    global _redis_client
    if not settings.REDIS_URL:
        return None
    if _redis_client is None:
        try:
            import redis.asyncio as aioredis

            _redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        except Exception:  # pragma: no cover
            _redis_client = False
    return _redis_client or None


async def rate_limited(key: str, limit: int, window_seconds: int = 60) -> None:
    """Raise RateLimitError when `key` exceeds `limit` requests per window."""
    if not settings.RATE_LIMIT_ENABLED:
        return
    r = await _redis()
    if r is not None:
        try:
            now_window = int(time.time() // window_seconds)
            redis_key = f"rl:{key}:{now_window}"
            count = await r.incr(redis_key)
            if count == 1:
                await r.expire(redis_key, window_seconds)
            if count > limit:
                raise RateLimitError()
            return
        except RateLimitError:
            raise
        except Exception:  # pragma: no cover - fall back to memory
            pass

    now = time.time()
    bucket = _buckets.setdefault(key, [])
    cutoff = now - window_seconds
    while bucket and bucket[0] <= cutoff:
        bucket.pop(0)
    if len(bucket) >= limit:
        raise RateLimitError()
    bucket.append(now)


async def rate_limit_dependency(request: Request) -> None:
    await rate_limited(f"api:{client_ip(request)}", settings.RATE_LIMIT_API_PER_MINUTE)


async def _load_session_user(db: AsyncSession, payload: dict) -> tuple:
    user_id = payload.get("sub")
    if not user_id:
        raise UnauthorizedError("Token yaroqsiz")
    user = await db.get(User, int(user_id))
    if user is None:
        raise UnauthorizedError("Foydalanuvchi topilmadi", code="user_not_found")
    if user.is_banned:
        raise ForbiddenError(user.ban_reason or "Akkaunt bloklangan", code="user_banned")

    session = None
    sid = payload.get("sid")
    if sid:
        session = await device_service.get_session_by_key(db, sid)
        device_service.assert_session_valid(session)
        await device_service.touch_session(db, session)
    return user, session


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None:
        raise UnauthorizedError("Token topilmadi")
    try:
        payload = decode_token(credentials.credentials, expected_type="access")
    except jwt.ExpiredSignatureError:
        raise UnauthorizedError("Token muddati tugagan", code="token_expired")
    except jwt.PyJWTError:
        raise UnauthorizedError("Token yaroqsiz", code="invalid_token")
    user, _session = await _load_session_user(db, payload)
    return user


async def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> Optional[User]:
    if credentials is None:
        return None
    try:
        payload = decode_token(credentials.credentials, expected_type="access")
        user, _session = await _load_session_user(db, payload)
        return user
    except (UnauthorizedError, ForbiddenError, jwt.PyJWTError):
        return None


async def get_current_session(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> UserSession:
    if credentials is None:
        raise UnauthorizedError("Token topilmadi")
    try:
        payload = decode_token(credentials.credentials, expected_type="access")
    except jwt.PyJWTError:
        raise UnauthorizedError("Token yaroqsiz", code="invalid_token")
    sid = payload.get("sid")
    if not sid:
        raise UnauthorizedError("Sessiya identifikatori yo'q", code="session_missing")
    session = await device_service.get_session_by_key(db, sid)
    device_service.assert_session_valid(session)
    return session


async def get_current_admin(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> Admin:
    """Authenticated admin **who also passed geo + camera verification**.

    The token alone is not enough: a stolen admin JWT must not open the panel.
    After the JWT check we require a recent VERIFIED record (geolocation inside
    the allowed country + a captured selfie). Only the handful of endpoints
    needed to *perform* that verification are reachable without it — see
    :mod:`app.api.v1.admin_verification`, which uses ``get_admin_identity``.

    Failures are surfaced as a machine-readable code so the panel can show the
    right lock screen instead of a generic error.
    """
    if credentials is None:
        raise UnauthorizedError("Admin tokeni topilmadi")
    try:
        payload = decode_token(credentials.credentials, expected_type="admin")
    except jwt.PyJWTError:
        raise UnauthorizedError("Admin tokeni yaroqsiz", code="invalid_admin_token")

    admin = await db.get(Admin, int(payload["sub"]))
    if admin is None or not admin.is_active:
        raise ForbiddenError("Admin huquqi yo'q", code="admin_inactive")

    # ---- mandatory geo + camera verification ----------------------------
    from app.services import verification_service as vs

    policy = await vs.get_policy(db)
    if not (policy.geo_required or policy.photo_required):
        return admin  # explicitly disabled by the owner

    valid = await vs.current_valid(db, admin.id, policy)
    if valid is not None:
        return admin

    # Not verified: find the latest attempt to explain *why* and hand the panel
    # the id it must continue with.
    latest = (
        await db.execute(
            select(verification_model)
            .where(verification_model.admin_id == admin.id)
            .order_by(verification_model.id.desc())
        )
    ).scalars().first()

    from app.core.logging_setup import event

    event(
        "security",
        "admin_panel_blocked_unverified",
        level=logging.WARNING,
        admin_id=admin.id,
        verification_id=latest.id if latest else None,
        geo_required=policy.geo_required,
        photo_required=policy.photo_required,
        ip=request.client.host if request and request.client else None,
    )

    details = {
        "verification_required": True,
        "geo_required": policy.geo_required,
        "photo_required": policy.photo_required,
        "allowed_countries": policy.country_list,
        "max_accuracy_m": policy.max_accuracy_m,
        "verification_id": latest.id if latest else None,
        "last_status": latest.status if latest else None,
        "last_reject_reason": latest.reject_reason if latest else None,
    }
    raise ForbiddenError(
        "Admin panel uchun joylashuv va kamera tasdig'i talab qilinadi",
        code="verification_required",
        details=details,
    )


async def get_admin_identity(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> Admin:
    """JWT-only admin identity — used **only** by the verification endpoints.

    Without this escape hatch an admin could never satisfy the geo/camera
    requirement: every request including ``/verification/*`` would 403.
    """
    if credentials is None:
        raise UnauthorizedError("Admin tokeni topilmadi")
    try:
        payload = decode_token(credentials.credentials, expected_type="admin")
    except jwt.PyJWTError:
        raise UnauthorizedError("Admin tokeni yaroqsiz", code="invalid_admin_token")
    admin = await db.get(Admin, int(payload["sub"]))
    if admin is None or not admin.is_active:
        raise ForbiddenError("Admin huquqi yo'q", code="admin_inactive")
    return admin


def require_roles(*roles: AdminRole):
    """Admin role guard factory."""

    async def _guard(admin: Admin = Depends(get_current_admin)) -> Admin:
        if admin.role == AdminRole.SUPER_ADMIN or admin.role in roles:
            return admin
        raise ForbiddenError("Bu amal uchun ruxsat yo'q", code="insufficient_role")

    return _guard


require_admin = require_roles(AdminRole.ADMIN)
require_super_admin = require_roles(AdminRole.SUPER_ADMIN)


def get_language(x_lang: Optional[str] = Header(default=None), request: Request = None) -> str:
    if x_lang and x_lang.lower() in settings.SUPPORTED_LANGUAGES:
        return x_lang.lower()
    if request is not None:
        for part in request.headers.get("accept-language", "").split(","):
            code = part.split(";")[0].strip()[:2].lower()
            if code in settings.SUPPORTED_LANGUAGES:
                return code
    return settings.DEFAULT_LANGUAGE


async def require_bot_secret(
    x_bot_secret: Optional[str] = Header(default=None),
) -> None:
    """Machine-to-machine guard for endpoints called by the Telegram bot.

    The bot proves it is the bot with a shared secret (constant-time compared).
    When `BOT_API_SECRET` is unset the endpoint is disabled rather than open.
    """
    if not settings.BOT_API_SECRET:
        raise ForbiddenError("Bot API o'chirilgan", code="bot_api_disabled")
    if not x_bot_secret or not constant_compare(x_bot_secret, settings.BOT_API_SECRET):
        raise UnauthorizedError("Bot kaliti yaroqsiz", code="invalid_bot_secret")
