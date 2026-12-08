"""Admin: dashboard stats, user management, balance, subscriptions, bans, sessions."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, require_admin
from app.core.errors import ForbiddenError, NotFoundError
from app.db.base import utcnow
from app.db.session import get_db
from app.models import (
    Admin,
    AdminRole,
    ManualPaymentRequest,
    Movie,
    Subscription,
    SubscriptionStatus,
    SupportTicket,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
)
from app.schemas.auth import UserOut
from app.schemas.common import Message, Paginated
from app.services import device_service, notification_service, wallet_service
from app.services.subscription_service import create_or_extend_subscription, get_plan_by_code, resolve_access

router = APIRouter(tags=["Admin: Users"])


class BalanceAdjustRequest(BaseModel):
    amount: int = Field(gt=0, le=100_000_000)
    reason: Optional[str] = Field(default=None, max_length=255)


class GrantSubscriptionRequest(BaseModel):
    plan_code: str = Field(pattern="^(free|basic|pro)$")
    duration_days: int = Field(ge=1, le=3650)


class BanRequest(BaseModel):
    banned: bool
    reason: Optional[str] = Field(default=None, max_length=255)


@router.get("/stats")
async def dashboard_stats(
    admin: Admin = Depends(require_admin), db: AsyncSession = Depends(get_db)
) -> dict:
    """Live counters from the database (no hardcoded demo numbers)."""
    users_total = int((await db.execute(select(func.count(User.id)))).scalar() or 0)
    users_today = int(
        (
            await db.execute(
                select(func.count(User.id)).where(func.date(User.created_at) == func.date(utcnow()))
            )
        ).scalar()
        or 0
    )
    banned = int(
        (await db.execute(select(func.count(User.id)).where(User.is_banned.is_(True)))).scalar() or 0
    )
    active_subs = int(
        (
            await db.execute(
                select(func.count(Subscription.id)).where(
                    Subscription.status == SubscriptionStatus.ACTIVE
                )
            )
        ).scalar()
        or 0
    )
    revenue = int(
        (
            await db.execute(
                select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                    Transaction.status == TransactionStatus.COMPLETED,
                    Transaction.type == TransactionType.TOPUP,
                )
            )
        ).scalar()
        or 0
    )
    movies = int((await db.execute(select(func.count(Movie.id)))).scalar() or 0)
    pending_payments = int(
        (
            await db.execute(
                select(func.count(ManualPaymentRequest.id)).where(
                    ManualPaymentRequest.status == "pending"
                )
            )
        ).scalar()
        or 0
    )
    open_tickets = int(
        (await db.execute(select(func.count(SupportTicket.id)).where(SupportTicket.status == "open"))).scalar()
        or 0
    )
    return {
        "users": {"total": users_total, "new_today": users_today, "banned": banned},
        "subscriptions": {"active": active_subs},
        "revenue": {"total_topups": revenue, "currency": "UZS"},
        "content": {"movies": movies},
        "pending": {"manual_payments": pending_payments, "support_tickets": open_tickets},
    }


@router.get("/users", response_model=Paginated[UserOut])
async def list_users(
    q: Optional[str] = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[UserOut]:
    stmt = select(User)
    count_stmt = select(func.count(User.id))
    if q:
        pattern = f"%{q.strip().lower()}%"
        condition = or_(
            func.lower(func.coalesce(User.email, "")).like(pattern),
            func.lower(func.coalesce(User.full_name, "")).like(pattern),
            func.lower(func.coalesce(User.telegram_username, "")).like(pattern),
        )
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(stmt.order_by(User.id.desc()).limit(page_size).offset((page - 1) * page_size))
    ).scalars().all()
    return Paginated.build([UserOut.model_validate(u) for u in rows], total, page, page_size)


@router.get("/users/{user_id}")
async def user_detail(
    user_id: int, admin: Admin = Depends(require_admin), db: AsyncSession = Depends(get_db)
) -> dict:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("Foydalanuvchi topilmadi", code="user_not_found")

    access = await resolve_access(db, user)
    sessions = await device_service.list_active_sessions(db, user.id)
    tx_rows, _ = await wallet_service.list_transactions(db, user.id, limit=20)
    return {
        "user": UserOut.model_validate(user).model_dump(mode="json"),
        "subscription": access.to_dict(),
        "devices": [
            {
                "id": s.id,
                "device_name": s.device_name,
                "device_type": s.device_type,
                "ip_address": s.ip_address,
                "last_activity_at": s.last_activity_at.isoformat() if s.last_activity_at else None,
            }
            for s in sessions
        ],
        "transactions": [
            {
                "reference": t.reference,
                "type": t.type.value,
                "amount": t.amount,
                "status": t.status.value,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in tx_rows
        ],
    }



@router.post("/users/{user_id}/balance", response_model=Message)
async def adjust_balance(
    user_id: int,
    payload: BalanceAdjustRequest,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("Foydalanuvchi topilmadi", code="user_not_found")

    await wallet_service.credit(
        db,
        user_id=user.id,
        amount=payload.amount,
        type_=TransactionType.ADJUSTMENT,
        provider="admin",
        description=payload.reason or f"Admin {admin.email} tomonidan qo'shildi",
    )
    await notification_service.notify(
        db,
        user_id=user.id,
        title="Balans to'ldirildi",
        body=f"Balansingizga {wallet_service.format_money(payload.amount)} so'm qo'shildi.",
        kind="balance",
    )
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="balance_credit",
        entity="user",
        entity_id=str(user.id),
        details=f"amount={payload.amount}",
        user_id=user.id,
        ip_address=client_ip(request),
    )
    return Message(message="Balans yangilandi")


@router.post("/users/{user_id}/balance/deduct", response_model=Message)
async def deduct_balance(
    user_id: int,
    payload: BalanceAdjustRequest,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("Foydalanuvchi topilmadi", code="user_not_found")

    await wallet_service.debit(
        db,
        user_id=user.id,
        amount=payload.amount,
        type_=TransactionType.ADJUSTMENT,
        description=payload.reason or f"Admin {admin.email} tomonidan yechildi",
    )
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="balance_debit",
        entity="user",
        entity_id=str(user.id),
        details=f"amount={payload.amount}",
        user_id=user.id,
        ip_address=client_ip(request),
    )
    return Message(message="Balansdan yechildi")


@router.post("/users/{user_id}/subscription", response_model=Message)
async def grant_subscription(
    user_id: int,
    payload: GrantSubscriptionRequest,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("Foydalanuvchi topilmadi", code="user_not_found")

    plan = await get_plan_by_code(db, payload.plan_code)
    sub = await create_or_extend_subscription(
        db, user, plan, payload.duration_days, granted_by_admin_id=admin.id
    )
    await notification_service.notify_user_both(
        db,
        user,
        "Obuna faollashtirildi 🎉",
        f"{plan.name_uz} tarifi {payload.duration_days} kunga faollashtirildi.",
        kind="subscription",
    )
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="grant_subscription",
        entity="subscription",
        entity_id=str(sub.id),
        details=f"plan={payload.plan_code} days={payload.duration_days} user={user.id}",
        user_id=user.id,
        ip_address=client_ip(request),
    )
    return Message(message=f"{plan.name_uz} · {payload.duration_days} kun faollashtirildi")


@router.post("/users/{user_id}/ban", response_model=Message)
async def ban_user(
    user_id: int,
    payload: BanRequest,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("Foydalanuvchi topilmadi", code="user_not_found")
    if admin.role == AdminRole.MODERATOR:
        raise ForbiddenError("Moderator bloklay olmaydi", code="insufficient_role")

    user.is_banned = payload.banned
    user.ban_reason = payload.reason if payload.banned else None
    await db.commit()

    if payload.banned:
        # A banned user loses every live session immediately.
        await device_service.revoke_all_sessions(db, user.id, reason="user_banned")

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="ban_user" if payload.banned else "unban_user",
        entity="user",
        entity_id=str(user.id),
        details=payload.reason or "",
        user_id=user.id,
        ip_address=client_ip(request),
    )
    return Message(message="Foydalanuvchi bloklandi" if payload.banned else "Blokdan chiqarildi")


@router.get("/users/{user_id}/sessions")
async def user_sessions(
    user_id: int, admin: Admin = Depends(require_admin), db: AsyncSession = Depends(get_db)
) -> list:
    sessions = await device_service.list_active_sessions(db, user_id)
    return [
        {
            "id": s.id,
            "device_name": s.device_name,
            "device_type": s.device_type,
            "platform": s.platform,
            "ip_address": s.ip_address,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "last_activity_at": s.last_activity_at.isoformat() if s.last_activity_at else None,
        }
        for s in sessions
    ]


@router.delete("/users/{user_id}/sessions/{session_id}", response_model=Message)
async def revoke_user_session(
    user_id: int,
    session_id: int,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    session = await device_service.require_owned_session(db, user_id, session_id)
    await device_service.revoke_session(db, session, reason="admin_revoke")
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="revoke_session",
        entity="user_session",
        entity_id=str(session_id),
        user_id=user_id,
        ip_address=client_ip(request),
    )
    return Message(message="Sessiya bekor qilindi")

    return Message(message="Balansdan yechildi")
