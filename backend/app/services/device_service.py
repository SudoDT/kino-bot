"""Session / device management with real simultaneous-device limits."""
from __future__ import annotations

from datetime import timedelta
from typing import List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import DeviceLimitError, ForbiddenError, NotFoundError, UnauthorizedError
from app.core.security import constant_compare, random_token, sha256
from app.db.base import utcnow
from app.models import User, UserSession
from app.services.subscription_service import to_aware

DEVICE_LABELS = {
    "web": "Brauzer (web)",
    "telegram": "Telegram WebApp",
    "mobile": "Mobil ilova",
    "tv": "Smart TV",
}


def detect_device_type(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if "telegram" in ua or "tgweb" in ua:
        return "telegram"
    if any(x in ua for x in ("smarttv", "smart-tv", "tizen", "webos", "googletv", "appletv")):
        return "tv"
    if any(x in ua for x in ("android", "iphone", "ipad", "mobile")):
        return "mobile"
    return "web"


def detect_platform(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    for name in ("windows", "android", "iphone", "ipad", "macintosh", "linux"):
        if name in ua:
            return name.capitalize()
    return "Unknown"


def build_device_name(user_agent: str, device_type: str, provided: Optional[str] = None) -> str:
    if provided:
        return provided[:120]
    platform = detect_platform(user_agent)
    label = DEVICE_LABELS.get(device_type, "Qurilma")
    return f"{label} · {platform}"[:120]


async def count_active_sessions(db: AsyncSession, user_id: int) -> int:
    now = utcnow()
    stmt = select(func.count(UserSession.id)).where(
        UserSession.user_id == user_id,
        UserSession.is_active.is_(True),
        (UserSession.expires_at.is_(None)) | (UserSession.expires_at > now),
    )
    return int((await db.execute(stmt)).scalar() or 0)


async def list_active_sessions(db: AsyncSession, user_id: int) -> List[UserSession]:
    now = utcnow()
    stmt = (
        select(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.is_active.is_(True),
            (UserSession.expires_at.is_(None)) | (UserSession.expires_at > now),
        )
        .order_by(UserSession.last_activity_at.desc().nullslast(), UserSession.id.desc())
    )
    return list((await db.execute(stmt)).scalars().all())


async def find_reusable_telegram_session(
    db: AsyncSession, user_id: int
) -> Optional[UserSession]:
    """The most recent active Telegram session for this user.

    A Telegram WebApp is one logical device, so a cold start must reuse the
    existing session instead of consuming another device slot. Returns ``None``
    when there is no usable session (first login, revoked, or expired).
    """
    now = utcnow()
    stmt = (
        select(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.device_type == "telegram",
            UserSession.is_active.is_(True),
            (UserSession.expires_at.is_(None)) | (UserSession.expires_at > now),
        )
        .order_by(UserSession.last_activity_at.desc().nullslast(), UserSession.id.desc())
    )
    return (await db.execute(stmt)).scalars().first()


async def find_by_refresh_token(db: AsyncSession, refresh_token: str) -> Optional[UserSession]:
    """Find a session by the current refresh token hash."""
    token_hash = sha256(refresh_token)
    stmt = select(UserSession).where(UserSession.refresh_token_hash == token_hash)
    return (await db.execute(stmt)).scalars().first()


async def find_by_any_refresh_hash(db: AsyncSession, refresh_token: str) -> tuple:
    """Find a session by the current *or* the previous refresh-token hash.

    Returns ``(session, is_replay)``.

    ``is_replay`` is only **True** for a genuine theft signal: the previous
    token was rotated *long* ago. A rotation within the grace window is normal —
    a Telegram WebApp re-runs initData on every cold start, and the tab that was
    open before still holds the older cookie. Treating that as theft revoked
    healthy sessions, which is what produced "sessiya tugadi".
    """
    token_hash = sha256(refresh_token)
    stmt = select(UserSession).where(
        (UserSession.refresh_token_hash == token_hash)
        | (UserSession.refresh_token_prev_hash == token_hash)
    ).order_by(UserSession.id.desc())
    session = (await db.execute(stmt)).scalars().first()
    if session is None:
        return None, False

    matched_prev = bool(session.refresh_token_prev_hash) and constant_compare(
        session.refresh_token_prev_hash, token_hash
    )
    if not matched_prev:
        return session, False

    # Inside the grace window this is an ordinary concurrent rotation, not abuse.
    rotated_at = to_aware(session.refresh_rotated_at) if session.refresh_rotated_at else None
    if rotated_at is None:
        return session, False
    age = (utcnow() - rotated_at).total_seconds()
    if age <= settings.REFRESH_GRACE_SECONDS:
        return session, False

    return session, True


async def get_session_by_key(db: AsyncSession, session_key: str) -> Optional[UserSession]:
    stmt = select(UserSession).where(UserSession.session_key == session_key)
    return (await db.execute(stmt)).scalars().first()


async def touch_session(db: AsyncSession, session: UserSession) -> None:
    session.last_activity_at = utcnow()
    await db.flush()


async def revoke_session(
    db: AsyncSession,
    session: UserSession,
    *,
    reason: str = "logout",
    commit: bool = True,
) -> UserSession:
    session.is_active = False
    session.revoked_at = utcnow()
    session.revoked_reason = reason
    session.refresh_token_hash = None
    if commit:
        await db.commit()
        await db.refresh(session)
    return session


async def revoke_all_sessions(
    db: AsyncSession,
    user_id: int,
    *,
    keep_session_id: Optional[int] = None,
    reason: str = "logout_all",
) -> int:
    sessions = await list_active_sessions(db, user_id)
    count = 0
    for session in sessions:
        if keep_session_id and session.id == keep_session_id:
            continue
        await revoke_session(db, session, reason=reason, commit=False)
        count += 1
    if count:
        await db.commit()
    return count


async def require_owned_session(db: AsyncSession, user_id: int, session_id: int) -> UserSession:
    session = await db.get(UserSession, session_id)
    if session is None:
        raise NotFoundError("Qurilma topilmadi", code="session_not_found")
    if session.user_id != user_id:
        raise ForbiddenError("Bu qurilma sizga tegishli emas")
    return session


def session_is_valid(session: Optional[UserSession]) -> bool:
    if session is None or not session.is_active:
        return False
    if session.expires_at and to_aware(session.expires_at) <= utcnow():
        return False
    idle_days = settings.SESSION_IDLE_TIMEOUT_DAYS
    if session.last_activity_at and idle_days:
        last = to_aware(session.last_activity_at)
        if last and (utcnow() - last) > timedelta(days=idle_days):
            return False
    return True


def assert_session_valid(session: Optional[UserSession]) -> None:
    if not session_is_valid(session):
        raise UnauthorizedError("Sessiya tugagan. Qaytadan kiring.", code="session_expired")


async def register_session(
    db: AsyncSession,
    user: User,
    *,
    max_devices: int,
    device_name: Optional[str] = None,
    device_type: Optional[str] = None,
    user_agent: Optional[str] = None,
    ip_address: Optional[str] = None,
    refresh_token: Optional[str] = None,
    expires_at=None,
    session_key: Optional[str] = None,
    enforce_limit: bool = True,
) -> UserSession:
    """Create (or re-activate) a device session, enforcing the plan device limit."""
    ua = user_agent or ""
    resolved_type = device_type or detect_device_type(ua)
    name = build_device_name(ua, resolved_type, device_name)
    now = utcnow()

    if session_key:
        existing = await get_session_by_key(db, session_key)
        if existing and existing.user_id == user.id:
            existing.last_activity_at = now
            existing.ip_address = ip_address or existing.ip_address
            existing.is_active = True
            existing.revoked_at = None
            if refresh_token:
                # Keep the previous hash valid for one rotation so a tab that
                # still holds the old cookie can refresh instead of being
                # treated as a token-reuse attack.
                existing.refresh_token_prev_hash = existing.refresh_token_hash
                existing.refresh_token_hash = sha256(refresh_token)
                existing.refresh_rotated_at = now
            if expires_at:
                existing.expires_at = expires_at
            await db.commit()
            await db.refresh(existing)
            return existing

    if enforce_limit:
        active = await count_active_sessions(db, user.id)
        if active >= max_devices:
            sessions = await list_active_sessions(db, user.id)
            raise DeviceLimitError(
                limit=max_devices,
                active=active,
                sessions=[
                    {
                        "id": s.id,
                        "device_name": s.device_name,
                        "device_type": s.device_type,
                        "last_activity_at": to_aware(s.last_activity_at).isoformat()
                        if s.last_activity_at
                        else None,
                        "ip_address": s.ip_address,
                    }
                    for s in sessions
                ],
            )

    session = UserSession(
        user_id=user.id,
        session_key=session_key or random_token(24),
        device_name=name,
        device_type=resolved_type,
        platform=detect_platform(ua),
        user_agent=ua[:400] if ua else None,
        ip_address=ip_address,
        refresh_token_hash=sha256(refresh_token) if refresh_token else None,
        is_active=True,
        last_activity_at=now,
        expires_at=expires_at,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


async def trim_sessions_to_limit(
    db: AsyncSession,
    user: User,
    max_devices: int,
    keep_session_ids: Optional[List[int]] = None,
) -> int:
    """Keep at most `max_devices` active sessions (oldest activity revoked first)."""
    sessions = await list_active_sessions(db, user.id)
    if len(sessions) <= max_devices:
        return 0
    keep = set(keep_session_ids or [])
    protected = [s for s in sessions if s.id in keep][:max_devices]
    remaining_slots = max_devices - len(protected)
    ordered = [s for s in sessions if s.id not in keep]
    ordered.sort(key=lambda s: to_aware(s.last_activity_at) or utcnow(), reverse=True)
    survivors = ordered[: max(remaining_slots, 0)]
    keep_ids = {s.id for s in protected} | {s.id for s in survivors}
    revoked = 0
    for session in sessions:
        if session.id not in keep_ids:
            await revoke_session(db, session, reason="device_limit", commit=False)
            revoked += 1
    if revoked:
        await db.commit()
    return revoked


async def device_usage(db: AsyncSession, user: User, max_devices: int) -> Tuple[int, int]:
    active = await count_active_sessions(db, user.id)
    return active, max_devices
