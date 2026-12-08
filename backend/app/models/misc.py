"""Advertisement, partnership, support, mandatory channel and settings models."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Advertisement(TimestampMixin, Base):
    __tablename__ = "advertisements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    ad_type: Mapped[str] = mapped_column(String(16), default="image")  # video|image|text|post|external
    media_path: Mapped[Optional[str]] = mapped_column(String(512))
    text: Mapped[Optional[str]] = mapped_column(Text)
    destination_url: Mapped[Optional[str]] = mapped_column(String(512))
    button_label: Mapped[str] = mapped_column(String(64), default="Postni ko'rish")

    duration_seconds: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    target_plan: Mapped[Optional[str]] = mapped_column(String(10))  # free|basic|pro | null = all
    show_before_content: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    frequency: Mapped[int] = mapped_column(Integer, default=1, nullable=False)  # show every N plays

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    views_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    clicks_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by_admin_id: Mapped[Optional[int]] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))


class AdView(Base):
    __tablename__ = "ad_views"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertisement_id: Mapped[int] = mapped_column(ForeignKey("advertisements.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    watched_seconds: Mapped[int] = mapped_column(Integer, default=0)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AdClick(Base):
    __tablename__ = "ad_clicks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    advertisement_id: Mapped[int] = mapped_column(ForeignKey("advertisements.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MandatoryChannel(TimestampMixin, Base):
    """Telegram channels a FREE user must join to unlock playback."""

    __tablename__ = "mandatory_channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    invite_link: Mapped[Optional[str]] = mapped_column(String(512))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    for_plan: Mapped[str] = mapped_column(String(10), default="free", nullable=False)


class Collaboration(TimestampMixin, Base):
    """Partnership / advertising requests submitted by users."""

    __tablename__ = "collaborations"
    __table_args__ = (Index("ix_collaborations_status", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    media_path: Mapped[Optional[str]] = mapped_column(String(512))
    destination_url: Mapped[Optional[str]] = mapped_column(String(512))
    requested_duration_days: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    budget: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    admin_comment: Mapped[Optional[str]] = mapped_column(Text)
    reviewed_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))



class SupportTicket(TimestampMixin, Base):
    __tablename__ = "support_tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="web")  # web|telegram
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)  # open|answered|closed
    answer: Mapped[Optional[str]] = mapped_column(Text)
    answered_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Setting(TimestampMixin, Base):
    """Key/value application settings editable from the admin dashboard."""

    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    value: Mapped[Optional[str]] = mapped_column(Text)
    value_type: Mapped[str] = mapped_column(String(16), default="string")
    group: Mapped[str] = mapped_column(String(40), default="general")
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(255))
