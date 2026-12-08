"""Subscription resolution: active plan, access levels, quality, ads and device limits."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ValidationError
from app.db.base import utcnow
from app.models import Plan, PlanCode, Subscription, SubscriptionStatus, User

QUALITY_ORDER = ["240p", "360p", "720p", "1080p"]


def to_aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class AccessInfo:
    """Snapshot of what the current user is allowed to do."""

    __slots__ = (
        "plan",
        "plan_code",
        "subscription",
        "is_active",
        "max_devices",
        "max_quality",
        "allowed_qualities",
        "allowed_access_levels",
        "has_ads",
        "ad_min_seconds",
        "ad_max_seconds",
        "requires_channel",
        "days_left",
    )

    def __init__(self, plan: Plan, subscription: Optional[Subscription]) -> None:
        self.plan = plan
        self.plan_code = plan.code
        self.subscription = subscription
        self.is_active = subscription is not None and subscription.status == SubscriptionStatus.ACTIVE
        self.max_devices = plan.max_devices
        self.max_quality = plan.max_quality
        self.allowed_qualities = plan.allowed_qualities
        self.allowed_access_levels = plan.allowed_access_levels
        self.has_ads = plan.has_ads
        self.ad_min_seconds = plan.ad_min_seconds
        self.ad_max_seconds = plan.ad_max_seconds
        self.requires_channel = plan.requires_channel_subscription
        expires = to_aware(subscription.expires_at) if subscription else None
        self.days_left = max(0, (expires - utcnow()).days) if expires and self.is_active else None

    def can_watch_access_level(self, level: str) -> bool:
        return str(getattr(level, "value", level)).lower() in self.allowed_access_levels

    def can_use_quality(self, quality: str) -> bool:
        return quality in self.allowed_qualities

    def max_allowed_quality(self, available: list) -> Optional[str]:
        usable = [q for q in QUALITY_ORDER if q in available and q in self.allowed_qualities]
        return usable[-1] if usable else None

    def to_dict(self) -> dict:
        sub = self.subscription
        return {
            "plan": getattr(self.plan_code, "value", str(self.plan_code)),
            "plan_name_uz": self.plan.name_uz,
            "plan_name_ru": self.plan.name_ru,
            "is_active": self.is_active,
            "max_devices": self.max_devices,
            "max_quality": self.max_quality,
            "allowed_qualities": self.allowed_qualities,
            "allowed_access_levels": self.allowed_access_levels,
            "has_ads": self.has_ads,
            "ad_min_seconds": self.ad_min_seconds,
            "ad_max_seconds": self.ad_max_seconds,
            "requires_channel_subscription": self.requires_channel,
            "starts_at": to_aware(sub.starts_at).isoformat() if sub and sub.starts_at else None,
            "expires_at": to_aware(sub.expires_at).isoformat() if sub and sub.expires_at else None,
            "days_left": self.days_left,
            "duration_days": sub.duration_days if sub else None,
        }


async def get_plan_by_code(db: AsyncSession, code) -> Plan:
    value = code.value if isinstance(code, PlanCode) else str(code).lower()
    plan = (await db.execute(select(Plan).where(Plan.code == PlanCode(value)))).scalar_one_or_none()
    if plan is None:
        raise NotFoundError("Tarif topilmadi", code="plan_not_found")
    return plan


async def get_free_plan(db: AsyncSession) -> Plan:
    return await get_plan_by_code(db, PlanCode.FREE)


async def get_active_subscription(db: AsyncSession, user_id: int) -> Optional[Subscription]:
    now = utcnow()
    stmt = (
        select(Subscription)
        .where(Subscription.user_id == user_id, Subscription.status == SubscriptionStatus.ACTIVE)
        .order_by(Subscription.expires_at.desc().nullslast(), Subscription.id.desc())
        .limit(1)
    )
    sub = (await db.execute(stmt)).scalars().first()
    if sub is None:
        return None
    expires = to_aware(sub.expires_at)
    if expires is None or expires <= now:
        sub.status = SubscriptionStatus.EXPIRED
        await db.commit()
        return None
    return sub


async def resolve_access(db: AsyncSession, user: Optional[User]) -> AccessInfo:
    """Resolve the effective access snapshot for a user (anonymous -> FREE plan)."""
    free_plan = await get_free_plan(db)
    if user is None:
        return AccessInfo(free_plan, None)
    sub = await get_active_subscription(db, user.id)
    if sub is None:
        return AccessInfo(free_plan, None)
    plan = sub.plan
    if plan is None:
        plan = (await db.execute(select(Plan).where(Plan.id == sub.plan_id))).scalar_one_or_none()
    if plan is None or not plan.is_active:
        return AccessInfo(free_plan, None)
    return AccessInfo(plan, sub)



async def create_or_extend_subscription(
    db: AsyncSession,
    user: User,
    plan: Plan,
    duration_days: int,
    *,
    price_paid: int = 0,
    granted_by_admin_id: Optional[int] = None,
    commit: bool = True,
) -> Subscription:
    """Activate a plan; an active subscription of the same plan is extended."""
    duration_days = int(duration_days)
    if duration_days < 1:
        raise ValidationError("Davomiylik kamida 1 kun bo'lishi kerak", code="invalid_duration")
    if plan.code in (PlanCode.BASIC, PlanCode.PRO) and duration_days < plan.min_duration_days:
        raise ValidationError(
            f"Bu tarif uchun minimal davomiylik {plan.min_duration_days} kun",
            code="duration_below_minimum",
            details={"min_duration_days": plan.min_duration_days},
        )

    now = utcnow()
    current = await get_active_subscription(db, user.id)
    if current and current.plan_id == plan.id:
        base = to_aware(current.expires_at) or now
        current.expires_at = base + timedelta(days=duration_days)
        current.duration_days += duration_days
        current.price_paid += price_paid
        current.reminder_sent_at = None
        if commit:
            await db.commit()
            await db.refresh(current)
        return current

    if current:
        current.status = SubscriptionStatus.CANCELLED
        current.cancel_reason = "upgraded"

    sub = Subscription(
        user_id=user.id,
        plan_id=plan.id,
        plan_code=plan.code,
        status=SubscriptionStatus.ACTIVE,
        starts_at=now,
        expires_at=now + timedelta(days=duration_days),
        duration_days=duration_days,
        price_paid=price_paid,
        granted_by_admin_id=granted_by_admin_id,
    )
    db.add(sub)
    if commit:
        await db.commit()
        await db.refresh(sub)
    return sub


async def cancel_subscription(db: AsyncSession, sub: Subscription, reason: str = "cancelled") -> Subscription:
    sub.status = SubscriptionStatus.CANCELLED
    sub.cancel_reason = reason
    await db.commit()
    await db.refresh(sub)
    return sub


def plan_price(plan: Plan, duration_days: int) -> int:
    return int(plan.price_per_day) * int(duration_days)


async def expire_overdue_subscriptions(db: AsyncSession) -> int:
    """Background job helper: mark overdue subscriptions as expired."""
    now = utcnow()
    stmt = select(Subscription).where(
        Subscription.status == SubscriptionStatus.ACTIVE,
        Subscription.expires_at.is_not(None),
        Subscription.expires_at <= now,
    )
    rows = (await db.execute(stmt)).scalars().all()
    for row in rows:
        row.status = SubscriptionStatus.EXPIRED
    if rows:
        await db.commit()
    return len(rows)
