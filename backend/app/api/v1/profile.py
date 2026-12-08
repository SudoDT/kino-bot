"""User profile, watch history, referrals, notifications, support and partnership."""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, get_current_session, get_current_user, rate_limited, require_bot_secret
from app.core.config import settings
from app.core.errors import NotFoundError, ValidationError
from app.db.base import utcnow
from app.db.session import get_db
from app.models import (
    Collaboration,
    Notification,
    Referral,
    ReferralReward,
    SupportTicket,
    Transaction,
    User,
    UserSession,
)
from app.schemas.auth import ChangePasswordRequest, DeviceListResponse, DeviceSessionOut, ProfileOut, UpdateProfileRequest, UserOut
from app.schemas.billing import TransactionOut
from app.schemas.common import Message, Paginated
from app.services import auth_service, catalog_service, device_service, notification_service, wallet_service
from app.services.subscription_service import resolve_access

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/profile", tags=["Profile"])


@router.get("", response_model=ProfileOut)
async def get_profile(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> ProfileOut:
    """Full profile: subscription, devices with limit, referral stats."""
    access = await resolve_access(db, user)
    sessions = await device_service.list_active_sessions(db, user.id)

    referral_count = (
        await db.execute(select(func.count(Referral.id)).where(Referral.referrer_id == user.id))
    ).scalar() or 0
    referral_earned = (
        await db.execute(
            select(func.coalesce(func.sum(ReferralReward.amount), 0)).where(
                ReferralReward.user_id == user.id
            )
        )
    ).scalar() or 0

    return ProfileOut(
        user=UserOut.model_validate(user),
        subscription=access.to_dict(),
        devices=DeviceListResponse(
            active=len(sessions),
            limit=access.max_devices,
            sessions=[DeviceSessionOut.model_validate(s) for s in sessions],
        ),
        referral_link=f"{settings.WEBAPP_URL}?ref={user.referral_code}",
        referral_count=int(referral_count),
        referral_earned=int(referral_earned),
        telegram_linked=bool(user.telegram_id),
    )


@router.patch("", response_model=UserOut)
async def update_profile(
    payload: UpdateProfileRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserOut:
    if payload.full_name is not None:
        user.full_name = payload.full_name.strip() or None
    if payload.phone is not None:
        user.phone = payload.phone.strip() or None
    if payload.language is not None:
        user.language = payload.language
    await db.commit()
    await db.refresh(user)
    return UserOut.model_validate(user)


@router.post("/password", response_model=Message)
async def change_password(
    payload: ChangePasswordRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    await rate_limited(f"password:{user.id}", 5)
    await auth_service.change_password(db, user, payload.old_password, payload.new_password)
    return Message(message="Parol o'zgartirildi")


@router.get("/history", response_model=Paginated[dict])
async def watch_history(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    """Watch history is always scoped to the token owner (no IDOR)."""
    from app.models import WatchHistory

    total = (
        await db.execute(
            select(func.count(WatchHistory.id)).where(WatchHistory.user_id == user.id)
        )
    ).scalar() or 0
    rows = (
        await db.execute(
            select(WatchHistory)
            .where(WatchHistory.user_id == user.id)
            .order_by(WatchHistory.last_watched_at.desc().nullslast(), WatchHistory.id.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()

    items = []
    for row in rows:
        item = {
            "id": row.id,
            "movie_id": row.movie_id,
            "episode_id": row.episode_id,
            "series_id": row.series_id,
            "position_seconds": row.position_seconds,
            "duration_seconds": row.duration_seconds,
            "progress": row.progress_percent,
            "is_completed": row.is_completed,
            "last_watched_at": row.last_watched_at.isoformat() if row.last_watched_at else None,
        }
        if row.movie_id:
            from app.models import Movie

            movie = await db.get(Movie, row.movie_id)
            if movie:
                item["title"] = movie.title
                item["poster_path"] = catalog_service.video_service.media_url(movie.poster_path)
        items.append(item)
    return Paginated.build(items, int(total), page, page_size)


@router.get("/transactions", response_model=Paginated[TransactionOut])
async def transactions(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[TransactionOut]:
    rows, total = await wallet_service.list_transactions(
        db, user.id, limit=page_size, offset=(page - 1) * page_size
    )
    return Paginated.build(
        [TransactionOut.model_validate(t) for t in rows], total, page, page_size
    )



# ---------------------------------------------------------------------------
# referrals
# ---------------------------------------------------------------------------
@router.get("/referrals")
async def referral_stats(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> dict:
    rows = (
        await db.execute(
            select(Referral)
            .where(Referral.referrer_id == user.id)
            .order_by(Referral.id.desc())
            .limit(50)
        )
    ).scalars().all()
    invited = []
    for row in rows:
        friend = await db.get(User, row.referred_user_id)
        invited.append(
            {
                "user": friend.display_name if friend else "Foydalanuvchi",
                "joined_at": row.created_at.isoformat() if row.created_at else None,
                "rewarded": row.is_rewarded,
            }
        )
    earned = (
        await db.execute(
            select(func.coalesce(func.sum(ReferralReward.amount), 0)).where(
                ReferralReward.user_id == user.id
            )
        )
    ).scalar() or 0
    return {
        "referral_code": user.referral_code,
        "referral_link": f"{settings.WEBAPP_URL}?ref={user.referral_code}",
        "invited_count": len(rows),
        "total_earned": int(earned),
        "bonus_balance": user.bonus_balance,
        "invited": invited,
    }


# ---------------------------------------------------------------------------
# notifications
# ---------------------------------------------------------------------------
@router.get("/notifications", response_model=Paginated[dict])
async def notifications(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    total = (
        await db.execute(
            select(func.count(Notification.id)).where(Notification.user_id == user.id)
        )
    ).scalar() or 0
    rows = (
        await db.execute(
            select(Notification)
            .where(Notification.user_id == user.id)
            .order_by(Notification.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    items = [
        {
            "id": n.id,
            "title": n.title,
            "body": n.body,
            "kind": n.kind,
            "is_read": n.is_read,
            "created_at": n.created_at.isoformat() if n.created_at else None,
        }
        for n in rows
    ]
    return Paginated.build(items, int(total), page, page_size)


@router.post("/notifications/read", response_model=Message)
async def mark_notifications_read(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Message:
    count = await notification_service.mark_all_read(db, user.id)
    return Message(message=f"{count} ta bildirishnoma o'qildi")


# ---------------------------------------------------------------------------
# support + partnership
# ---------------------------------------------------------------------------
class SupportPayload(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    message: str = Field(min_length=5, max_length=4000)


class PartnershipPayload(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=10, max_length=4000)
    destination_url: Optional[str] = Field(default=None, max_length=512)
    requested_duration_days: int = Field(default=1, ge=1, le=365)
    budget: int = Field(default=0, ge=0, le=1_000_000_000)

    @field_validator("destination_url")
    @classmethod
    def _check_url(cls, value: Optional[str]) -> Optional[str]:
        from app.core.urls import UnsafeUrlError, validate_public_url

        try:
            return validate_public_url(value)
        except UnsafeUrlError as exc:
            raise ValueError(str(exc)) from exc


@router.post("/support", response_model=Message)
async def create_support_ticket(
    payload: SupportPayload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    await rate_limited(f"support:{user.id}", 5)
    ticket = SupportTicket(
        user_id=user.id, subject=payload.subject, message=payload.message, source="web", status="open"
    )
    db.add(ticket)
    await db.commit()
    return Message(message=f"Murojaat qabul qilindi (#{ticket.id})")


@router.get("/support", response_model=Paginated[dict])
async def my_support_tickets(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    total = (
        await db.execute(
            select(func.count(SupportTicket.id)).where(SupportTicket.user_id == user.id)
        )
    ).scalar() or 0
    rows = (
        await db.execute(
            select(SupportTicket)
            .where(SupportTicket.user_id == user.id)
            .order_by(SupportTicket.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    items = [
        {
            "id": t.id,
            "subject": t.subject,
            "message": t.message,
            "status": t.status,
            "answer": t.answer,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        }
        for t in rows
    ]
    return Paginated.build(items, int(total), page, page_size)


@router.post("/partnership", response_model=Message)
async def create_partnership(
    payload: PartnershipPayload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    await rate_limited(f"partnership:{user.id}", 3)
    row = Collaboration(
        user_id=user.id,
        title=payload.title,
        description=payload.description,
        destination_url=payload.destination_url,
        requested_duration_days=payload.requested_duration_days,
        budget=payload.budget,
        status="pending",
    )
    db.add(row)
    await db.commit()
    return Message(message=f"Hamkorlik so'rovi yuborildi (#{row.id})")


@router.get("/partnership", response_model=Paginated[dict])
async def my_partnerships(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    total = (
        await db.execute(
            select(func.count(Collaboration.id)).where(Collaboration.user_id == user.id)
        )
    ).scalar() or 0
    rows = (
        await db.execute(
            select(Collaboration)
            .where(Collaboration.user_id == user.id)
            .order_by(Collaboration.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    items = [
        {
            "id": c.id,
            "title": c.title,
            "status": c.status,
            "budget": c.budget,
            "admin_comment": c.admin_comment,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in rows
    ]
    return Paginated.build(items, int(total), page, page_size)


# ---------------------------------------------------------------------------
# bot -> backend (machine-to-machine, shared secret)
# ---------------------------------------------------------------------------
class BotTicketPayload(BaseModel):
    """A message the bot forwards on behalf of a Telegram user."""

    subject: str = Field(min_length=3, max_length=200)
    message: str = Field(min_length=5, max_length=4000)
    source: str = Field(default="telegram", max_length=16)
    telegram_id: Optional[int] = Field(default=None, ge=1)


class AccountDeleteRequest(BaseModel):
    """Explicit confirmation is required; the action is irreversible."""

    confirm: str = Field(min_length=6, max_length=20)


@router.delete("/account", response_model=Message)
async def delete_my_account(
    payload: AccountDeleteRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: UserSession = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Delete the caller's account and personal data (right to erasure).

    Keeps only anonymised financial ledger rows (legally required for accounting),
    with the user reference detached.
    """
    if payload.confirm.strip().upper() != "DELETE":
        raise ValidationError("Tasdiqlash uchun DELETE deb yozing", code="confirmation_required")

    from app.services.account_service import anonymise_and_delete

    # Revoke the current session *before* the account purge deletes all sessions,
    # so this ORM instance is still attached to the session when touched.
    session_id = session.id
    await device_service.revoke_session(db, session, reason="account_deleted")
    await anonymise_and_delete(db, user)
    logger.info(
        "Account self-deleted: user=%s session=%s ip=%s", user.id, session_id, client_ip(request)
    )
    return Message(message="Akkaunt va shaxsiy ma'lumotlar o'chirildi")


@router.post("/support/tickets", status_code=201)
async def create_ticket_from_bot(
    payload: BotTicketPayload,
    _bot: None = Depends(require_bot_secret),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Persist a receipt/support message the bot received.

    Authenticated with the bot's shared secret, never with a user token: the bot
    acts on behalf of a user it already verified through Telegram itself.
    """
    user = None
    if payload.telegram_id:
        user = await auth_service.get_user_by_telegram_id(db, payload.telegram_id)

    ticket = SupportTicket(
        user_id=user.id if user else None,
        subject=payload.subject[:200],
        message=payload.message[:4000],
        source=payload.source if payload.source in {"telegram", "web"} else "telegram",
        status="open",
    )
    db.add(ticket)
    await db.commit()
    await db.refresh(ticket)
    return {"id": ticket.id, "status": ticket.status}

    count = await notification_service.mark_all_read(db, user.id)
    return Message(message=f"{count} ta bildirishnoma o'qildi")
