"""Telegram Stars (XTR) payments: orders, subscriptions, webhook inbox.

Design
------
* The **server** owns price and product. A client never sends an amount.
* `payload` carries only the order id (a UUID); nothing secret, nothing pricable.
* `successful_payment` is verified again (from.id, amount, currency) and applied
  **atomically**: ``UPDATE orders SET status='paid' WHERE id=? AND status='pending'``
  plus a ``UNIQUE`` constraint on ``telegram_payment_charge_id`` gives idempotency
  against duplicate and parallel updates.
* Raw updates are stored in ``payments_inbox`` first, so a crash mid-processing can
  be replayed by a retry job instead of losing money.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, utcnow


class StarProductKind(str, enum.Enum):
    TOPUP = "topup"          # credits the wallet
    SUBSCRIPTION = "subscription"  # grants/renews a plan
    ONE_OFF = "one_off"      # a single purchase (e.g. a movie rental)


class OrderStatus(str, enum.Enum):
    PENDING = "pending"
    PAID = "paid"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    REFUNDED = "refunded"
    FAILED = "failed"


class StarProduct(TimestampMixin, Base):
    """Admin-managed catalogue. Price is fixed here, never sent by the client."""

    __tablename__ = "star_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    title_uz: Mapped[str] = mapped_column(String(120), nullable=False)
    title_ru: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)

    kind: Mapped[StarProductKind] = mapped_column(
        String(16), default=StarProductKind.TOPUP.value, nullable=False
    )
    stars_amount: Mapped[int] = mapped_column(Integer, nullable=False)  # XTR, integer
    credit_uzs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    plan_code: Mapped[Optional[str]] = mapped_column(String(10))
    duration_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    subscription_period: Mapped[Optional[int]] = mapped_column(Integer)  # seconds

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Telegram limits for Stars: 1..10000 per payment, subscription period 30 days.
    MIN_STARS = 1
    MAX_STARS = 10000


class StarOrder(TimestampMixin, Base):
    __tablename__ = "star_orders"
    __table_args__ = (
        UniqueConstraint("telegram_payment_charge_id", name="uq_star_order_charge"),
        Index("ix_star_orders_user_status", "user_id", "status"),
        Index("ix_star_orders_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("star_products.id", ondelete="RESTRICT"))

    amount_stars: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="XTR", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=OrderStatus.PENDING.value, nullable=False)

    invoice_payload: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    telegram_payment_charge_id: Mapped[Optional[str]] = mapped_column(String(128))
    provider_payment_charge_id: Mapped[Optional[str]] = mapped_column(String(128))

    is_recurring: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_first_recurring: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    subscription_expiration: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    refunded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    refund_reason: Mapped[Optional[str]] = mapped_column(String(255))
    telegram_payment_id: Mapped[Optional[str]] = mapped_column(String(64))

    @property
    def is_pending(self) -> bool:
        return self.status == OrderStatus.PENDING.value

    def is_expired(self) -> bool:
        """Timezone-safe expiry check.

        SQLite returns naive datetimes, PostgreSQL returns aware ones — comparing
        them directly raises TypeError, so both sides are normalised to UTC first.
        """
        if not self.expires_at:
            return False
        expires = self.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires <= utcnow()


class StarSubscription(TimestampMixin, Base):
    """Recurring Stars subscription state, per Telegram user."""

    __tablename__ = "star_subscriptions"
    __table_args__ = (Index("ix_star_subs_user_status", "user_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("star_products.id", ondelete="RESTRICT"))

    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    current_period_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    canceled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_charge_id: Mapped[Optional[str]] = mapped_column(String(128))
    renewal_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    @property
    def is_active(self) -> bool:
        if self.status != "active":
            return False
        if not self.current_period_end:
            return False
        period_end = self.current_period_end
        if period_end.tzinfo is None:  # SQLite returns naive datetimes
            period_end = period_end.replace(tzinfo=timezone.utc)
        return period_end > utcnow()


class PaymentInbox(Base):
    """Raw Telegram payment updates, persisted before processing (crash-safe)."""

    __tablename__ = "payments_inbox"
    __table_args__ = (
        UniqueConstraint("update_id", name="uq_payment_inbox_update"),
        Index("ix_payment_inbox_processed", "processed"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    update_id: Mapped[Optional[int]] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32), default="successful_payment", nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)  # raw JSON
    charge_id: Mapped[Optional[str]] = mapped_column(String(128), index=True)
    telegram_user_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    amount: Mapped[Optional[int]] = mapped_column(Integer)
    currency: Mapped[Optional[str]] = mapped_column(String(8))

    processed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
