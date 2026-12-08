"""Subscription plans, subscriptions, promo codes and referral models."""
from __future__ import annotations

import enum
from datetime import datetime
from typing import List, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.user import PlanCode


class SubscriptionStatus(str, enum.Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    PENDING = "pending"


class Plan(TimestampMixin, Base):
    """Admin-editable subscription plan configuration."""

    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[PlanCode] = mapped_column(
        Enum(PlanCode, native_enum=False, length=10), unique=True, nullable=False, index=True
    )
    name_uz: Mapped[str] = mapped_column(String(80), nullable=False)
    name_ru: Mapped[str] = mapped_column(String(80), nullable=False)
    description_uz: Mapped[Optional[str]] = mapped_column(Text)
    description_ru: Mapped[Optional[str]] = mapped_column(Text)

    price_per_day: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # so'm / day
    max_devices: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    max_quality: Mapped[str] = mapped_column(String(10), default="360p", nullable=False)
    min_duration_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    has_ads: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ad_min_seconds: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    ad_max_seconds: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    requires_channel_subscription: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    access_levels: Mapped[str] = mapped_column(String(32), default="free", nullable=False)  # csv

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    @property
    def allowed_qualities(self) -> List[str]:
        order = ["240p", "360p", "720p", "1080p"]
        return order[: order.index(self.max_quality) + 1] if self.max_quality in order else ["240p"]

    @property
    def allowed_access_levels(self) -> List[str]:
        return [x.strip() for x in (self.access_levels or "free").split(",") if x.strip()]



class Subscription(TimestampMixin, Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        Index("ix_subscriptions_user_status", "user_id", "status"),
        Index("ix_subscriptions_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="RESTRICT"), index=True)
    plan_code: Mapped[PlanCode] = mapped_column(
        Enum(PlanCode, native_enum=False, length=10), default=PlanCode.FREE, nullable=False
    )

    status: Mapped[SubscriptionStatus] = mapped_column(
        Enum(SubscriptionStatus, native_enum=False, length=12),
        default=SubscriptionStatus.ACTIVE,
        nullable=False,
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    duration_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    price_paid: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    granted_by_admin_id: Mapped[Optional[int]] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[Optional[str]] = mapped_column(String(255))

    plan: Mapped["Plan"] = relationship(lazy="selectin")


class PromoCode(TimestampMixin, Base):
    __tablename__ = "promo_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    description: Mapped[Optional[str]] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16), default="bonus")  # bonus | discount | subscription
    amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # so'm or %
    plan_code: Mapped[Optional[str]] = mapped_column(String(10))
    duration_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_uses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 0 = unlimited
    uses_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    per_user_limit: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    valid_from: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class PromoRedemption(Base):
    __tablename__ = "promo_redemptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    promo_code_id: Mapped[int] = mapped_column(ForeignKey("promo_codes.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    amount: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Referral(TimestampMixin, Base):
    __tablename__ = "referrals"
    __table_args__ = (UniqueConstraint("referred_user_id", name="uq_referral_referred_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    referrer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    referred_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    source: Mapped[Optional[str]] = mapped_column(String(32), default="link")
    is_rewarded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ReferralReward(Base):
    __tablename__ = "referral_rewards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    referral_id: Mapped[int] = mapped_column(ForeignKey("referrals.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reason: Mapped[str] = mapped_column(String(64), default="signup")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
