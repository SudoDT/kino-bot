"""Admin verification: geolocation + camera selfie, with strict audit trail.

Why this exists
---------------
An admin JWT alone only proves "someone holds a token". For a money-handling
panel we also want to know **who physically sits at the keyboard**. Therefore a
successful admin login can require:

1. **Geolocation** — the browser reports coordinates; the server stores them and
   can enforce an allow-list of countries/regions.
2. **Camera capture** — a still frame is uploaded once per login and kept as
   evidence. The admin (and the bot owner) can review or delete it.

Privacy rules implemented here
------------------------------
* Coordinates are rounded to ~1 km (2 decimals) — precise enough for a
  country/city check, coarse enough not to be a tracker.
* Images are stored **outside** the public media folders and are only served
  through the authorised admin route.
* Every row is deletable on demand, and a retention window purges old records.
"""
from __future__ import annotations

import enum
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class VerificationStatus(str, enum.Enum):
    PENDING = "pending"        # login started, nothing captured yet
    PARTIAL = "partial"        # geo ok, camera missing (or vice versa)
    VERIFIED = "verified"      # both present, admin may proceed
    REJECTED = "rejected"      # policy violation (country, spoofing, expired)
    REVOKED = "revoked"        # owner deleted the evidence


class AdminVerification(TimestampMixin, Base):
    """One row per admin login attempt that required verification."""

    __tablename__ = "admin_verifications"
    __table_args__ = (
        Index("ix_admin_verif_admin_created", "admin_id", "created_at"),
        Index("ix_admin_verif_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(
        ForeignKey("admins.id", ondelete="CASCADE"), index=True
    )
    session_key: Mapped[Optional[str]] = mapped_column(String(64), index=True)

    # ---- geolocation (rounded) -------------------------------------------
    has_geo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    lat: Mapped[Optional[float]] = mapped_column(Float)
    lon: Mapped[Optional[float]] = mapped_column(Float)
    accuracy_m: Mapped[Optional[int]] = mapped_column(Integer)
    country: Mapped[Optional[str]] = mapped_column(String(2), index=True)
    region: Mapped[Optional[str]] = mapped_column(String(80))
    city: Mapped[Optional[str]] = mapped_column(String(80))
    geo_source: Mapped[Optional[str]] = mapped_column(String(24))  # gps | ip | manual

    # ---- camera selfie ---------------------------------------------------
    has_photo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    photo_path: Mapped[Optional[str]] = mapped_column(String(512))
    photo_sha256: Mapped[Optional[str]] = mapped_column(String(64))
    photo_bytes: Mapped[Optional[int]] = mapped_column(Integer)
    photo_reason: Mapped[Optional[str]] = mapped_column(String(64))  # login | stepup

    # ---- decision --------------------------------------------------------
    status: Mapped[str] = mapped_column(
        String(12), default=VerificationStatus.PENDING.value, nullable=False
    )
    reject_reason: Mapped[Optional[str]] = mapped_column(String(255))
    risk_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64))
    user_agent: Mapped[Optional[str]] = mapped_column(String(400))
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    deleted_by: Mapped[Optional[str]] = mapped_column(String(32))  # admin | owner | retention
    notes: Mapped[Optional[str]] = mapped_column(Text)


class AdminGeoPolicy(TimestampMixin, Base):
    """Single-row policy controlling what the panel demands at login."""

    __tablename__ = "admin_geo_policy"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    geo_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    photo_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # CSV of ISO-3166 alpha-2, empty = any country
    allowed_countries: Mapped[str] = mapped_column(String(255), default="UZ", nullable=False)
    # Reject when the browser accuracy is worse than this (metres)
    max_accuracy_m: Mapped[int] = mapped_column(Integer, default=5000, nullable=False)
    # Seconds a verification stays valid before re-capture is demanded
    valid_for_seconds: Mapped[int] = mapped_column(Integer, default=43200, nullable=False)
    # Days after which evidence is purged automatically (0 = keep)
    retention_days: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    block_on_missing: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    @property
    def country_list(self) -> list:
        return [c.strip().upper() for c in (self.allowed_countries or "").split(",") if c.strip()]
