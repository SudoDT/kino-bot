"""Wallet transactions, payment providers, webhook + payment logs, top-up requests."""
from __future__ import annotations

import enum
from datetime import datetime
from typing import Optional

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


class TransactionType(str, enum.Enum):
    TOPUP = "topup"
    SUBSCRIPTION = "subscription"
    REFERRAL = "referral"
    BONUS = "bonus"
    ADJUSTMENT = "adjustment"
    REFUND = "refund"
    PARTNERSHIP = "partnership"


class TransactionStatus(str, enum.Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProviderType(str, enum.Enum):
    MANUAL = "manual"
    CLICK = "click"
    PAYME = "payme"
    UZUM = "uzum"


class Transaction(TimestampMixin, Base):
    """Immutable wallet ledger; balance only changes together with a ledger row."""

    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("reference", name="uq_transaction_reference"),
        Index("ix_transactions_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)

    type: Mapped[TransactionType] = mapped_column(
        Enum(TransactionType, native_enum=False, length=16), nullable=False
    )
    status: Mapped[TransactionStatus] = mapped_column(
        Enum(TransactionStatus, native_enum=False, length=12),
        default=TransactionStatus.PENDING,
        nullable=False,
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False)  # + credit, - debit
    balance_after: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="UZS", nullable=False)

    provider: Mapped[Optional[str]] = mapped_column(String(32))
    provider_transaction_id: Mapped[Optional[str]] = mapped_column(String(128), index=True)
    subscription_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="SET NULL")
    )
    description: Mapped[Optional[str]] = mapped_column(String(255))
    meta: Mapped[Optional[str]] = mapped_column(Text)  # JSON string


class PaymentProvider(TimestampMixin, Base):
    """Credentials and switches for payment integrations; secrets are encrypted."""

    __tablename__ = "payment_providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_type: Mapped[ProviderType] = mapped_column(
        Enum(ProviderType, native_enum=False, length=12), default=ProviderType.MANUAL, nullable=False
    )

    merchant_id: Mapped[Optional[str]] = mapped_column(String(128))
    service_id: Mapped[Optional[str]] = mapped_column(String(128))
    api_key_enc: Mapped[Optional[str]] = mapped_column(Text)
    secret_key_enc: Mapped[Optional[str]] = mapped_column(Text)
    callback_url: Mapped[Optional[str]] = mapped_column(String(512))
    webhook_url: Mapped[Optional[str]] = mapped_column(String(512))

    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    test_mode: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    extra: Mapped[Optional[str]] = mapped_column(Text)  # JSON for provider specific settings
    last_tested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_test_ok: Mapped[Optional[bool]] = mapped_column(Boolean)


class ManualPaymentCard(TimestampMixin, Base):
    """Admin card details shown to users in the manual top-up flow."""

    __tablename__ = "manual_payment_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    card_number: Mapped[str] = mapped_column(String(32), nullable=False)
    card_holder: Mapped[str] = mapped_column(String(120), nullable=False)
    bank_name: Mapped[Optional[str]] = mapped_column(String(120))
    phone: Mapped[Optional[str]] = mapped_column(String(32))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ManualPaymentRequest(TimestampMixin, Base):
    """User-submitted receipt awaiting admin approval."""

    __tablename__ = "manual_payment_requests"
    __table_args__ = (
        UniqueConstraint("reference", name="uq_manual_request_reference"),
        Index("ix_manual_requests_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    card_id: Mapped[Optional[int]] = mapped_column(ForeignKey("manual_payment_cards.id", ondelete="SET NULL"))
    receipt_path: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    reviewed_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reject_reason: Mapped[Optional[str]] = mapped_column(String(255))
    transaction_id: Mapped[Optional[int]] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(16), default="web")  # web|telegram


class PaymentWebhook(Base):
    __tablename__ = "payment_webhooks"
    __table_args__ = (Index("ix_payment_webhooks_provider_created", "provider_code", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    event_type: Mapped[Optional[str]] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    signature: Mapped[Optional[str]] = mapped_column(String(512))
    signature_valid: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    processed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    processing_error: Mapped[Optional[str]] = mapped_column(Text)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PaymentLog(Base):
    __tablename__ = "payment_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    level: Mapped[str] = mapped_column(String(10), default="info", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    transaction_reference: Mapped[Optional[str]] = mapped_column(String(40), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    subscription_id: Mapped[Optional[int]] = mapped_column(ForeignKey("subscriptions.id", ondelete="SET NULL"))
    description: Mapped[Optional[str]] = mapped_column(String(255))
    meta: Mapped[Optional[str]] = mapped_column(Text)  # JSON string
