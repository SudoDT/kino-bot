"""In-app + Telegram notifications and audit logging helpers."""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.base import utcnow
from app.models import AuditLog, Notification, User

logger = logging.getLogger(__name__)


async def notify(
    db: AsyncSession,
    *,
    user_id: Optional[int],
    title: str,
    body: str,
    kind: str = "info",
    channel: str = "in_app",
    commit: bool = True,
) -> Notification:
    row = Notification(user_id=user_id, title=title, body=body, kind=kind, channel=channel)
    db.add(row)
    if commit:
        await db.commit()
        await db.refresh(row)
    return row


async def notify_many(db: AsyncSession, user_ids: list, *, title: str, body: str, kind: str = "info") -> int:
    count = 0
    for user_id in user_ids:
        db.add(Notification(user_id=user_id, title=title, body=body, kind=kind, channel="in_app"))
        count += 1
    if count:
        await db.commit()
    return count


async def broadcast(db: AsyncSession, *, title: str, body: str, kind: str = "info", only_active: bool = True) -> int:
    stmt = select(User.id)
    if only_active:
        stmt = stmt.where(User.is_active.is_(True), User.is_banned.is_(False))
    user_ids = [row[0] for row in (await db.execute(stmt)).all()]
    return await notify_many(db, user_ids, title=title, body=body, kind=kind)


async def unread_count(db: AsyncSession, user_id: int) -> int:
    from sqlalchemy import func

    stmt = select(func.count(Notification.id)).where(
        Notification.user_id == user_id, Notification.is_read.is_(False)
    )
    return int((await db.execute(stmt)).scalar() or 0)


async def mark_all_read(db: AsyncSession, user_id: int) -> int:
    rows = (
        await db.execute(
            select(Notification).where(Notification.user_id == user_id, Notification.is_read.is_(False))
        )
    ).scalars().all()
    for row in rows:
        row.is_read = True
    if rows:
        await db.commit()
    return len(rows)


async def log_admin_action(
    db: AsyncSession,
    *,
    admin_id: Optional[int],
    action: str,
    entity: Optional[str] = None,
    entity_id: Optional[str] = None,
    details: Optional[str] = None,
    user_id: Optional[int] = None,
    ip_address: Optional[str] = None,
    commit: bool = True,
) -> AuditLog:
    row = AuditLog(
        admin_id=admin_id,
        user_id=user_id,
        action=action,
        entity=entity,
        entity_id=str(entity_id) if entity_id is not None else None,
        details=details,
        ip_address=ip_address,
        created_at=utcnow(),
    )
    db.add(row)
    if commit:
        await db.commit()
    return row


async def send_telegram_message(chat_id: int, text: str) -> bool:
    """Best-effort Telegram delivery using the Bot API (no aiogram dependency)."""
    if not settings.BOT_TOKEN:
        return False
    try:
        import httpx

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                f"https://api.telegram.org/bot{settings.BOT_TOKEN}/sendMessage",
                json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            )
            return response.status_code == 200 and response.json().get("ok", False)
    except Exception as exc:  # pragma: no cover - network
        logger.warning("Telegram send failed: %s", exc)
        return False


async def notify_user_both(db: AsyncSession, user: User, title: str, body: str, kind: str = "info") -> None:
    await notify(db, user_id=user.id, title=title, body=body, kind=kind, channel="both")
    if user.telegram_id:
        await send_telegram_message(user.telegram_id, f"<b>{title}</b>\n{body}")
