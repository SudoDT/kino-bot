"""Geolocation + camera verification for admin logins.

Kept separate from the route so it can be unit tested without HTTP and reused
by the bot menu (an owner can trigger a re-check or purge evidence).
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging_setup import event
from app.db.base import utcnow
from app.models import Admin, AdminGeoPolicy, AdminVerification, VerificationStatus

logger = logging.getLogger(__name__)

# Evidence lives outside the public media tree on purpose.
VERIFY_DIR = Path(settings.STORAGE_DIR) / "verifications"
IMAGE_MAX_BYTES = 6 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


# ---------------------------------------------------------------------------
# policy
# ---------------------------------------------------------------------------
async def get_policy(db: AsyncSession) -> AdminGeoPolicy:
    """Return the singleton policy, creating a sensible default once."""
    row = (
        await db.execute(select(AdminGeoPolicy).order_by(AdminGeoPolicy.id.asc()))
    ).scalars().first()
    if row is not None:
        return row
    row = AdminGeoPolicy()
    db.add(row)
    await db.commit()
    await db.refresh(row)
    logger.info("created default admin geo policy")
    return row


def _round_coord(value: Optional[float]) -> Optional[float]:
    """Round to ~1 km so the record is not a precise tracker."""
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def country_allowed(policy: AdminGeoPolicy, country: Optional[str]) -> bool:
    allowed = policy.country_list
    if not allowed:  # empty list = any country
        return True
    if not country:
        return False
    return country.upper() in allowed


# ---------------------------------------------------------------------------
# capture
# ---------------------------------------------------------------------------
async def save_photo(
    *, data: bytes, content_type: str, admin_id: int, reason: str = "login"
) -> Tuple[str, str, int]:
    """Persist a selfie. Returns (relative_path, sha256, size)."""
    ctype = (content_type or "").lower().split(";")[0].strip()
    suffix = ALLOWED_IMAGE_TYPES.get(ctype)
    if suffix is None:
        raise ValueError("unsupported_image_type")
    if not data:
        raise ValueError("empty_image")
    if len(data) > IMAGE_MAX_BYTES:
        raise ValueError("image_too_large")

    # magic-byte sanity check: never trust the declared content type alone
    is_jpeg = data.startswith(b"\xff\xd8\xff")
    is_png = data.startswith(b"\x89PNG\r\n\x1a\n")
    is_webp = data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if not (is_jpeg or is_png or is_webp):
        raise ValueError("not_an_image")

    VERIFY_DIR.mkdir(parents=True, exist_ok=True)
    name = f"admin{admin_id}-{reason}-{secrets.token_hex(8)}{suffix}"
    (VERIFY_DIR / name).write_bytes(data)
    return f"verifications/{name}", hashlib.sha256(data).hexdigest(), len(data)


async def start_verification(
    db: AsyncSession,
    *,
    admin: Admin,
    session_key: Optional[str],
    ip: Optional[str],
    user_agent: Optional[str],
) -> AdminVerification:
    """Open a PENDING record the client fills with geo + photo."""
    row = AdminVerification(
        admin_id=admin.id,
        session_key=session_key,
        ip_address=ip,
        user_agent=(user_agent or "")[:400],
        status=VerificationStatus.PENDING.value,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    event("security", "admin_verification_started", admin_id=admin.id, verification_id=row.id, ip=ip)
    return row


async def attach_geo(
    db: AsyncSession,
    row: AdminVerification,
    *,
    lat: Optional[float],
    lon: Optional[float],
    accuracy_m: Optional[int],
    country: Optional[str] = None,
    region: Optional[str] = None,
    city: Optional[str] = None,
    source: str = "gps",
) -> AdminVerification:
    row.lat = _round_coord(lat)
    row.lon = _round_coord(lon)
    row.accuracy_m = int(accuracy_m) if accuracy_m is not None else None
    row.country = (country or "").upper()[:2] or None
    row.region = (region or "")[:80] or None
    row.city = (city or "")[:80] or None
    row.geo_source = source[:24]
    row.has_geo = row.lat is not None and row.lon is not None
    db.add(row)
    await db.commit()
    await db.refresh(row)
    event(
        "security",
        "admin_verification_geo",
        admin_id=row.admin_id,
        verification_id=row.id,
        country=row.country,
        city=row.city,
        accuracy_m=row.accuracy_m,
    )
    return row


async def attach_photo(
    db: AsyncSession,
    row: AdminVerification,
    *,
    data: bytes,
    content_type: str,
    reason: str = "login",
) -> AdminVerification:
    path, digest, size = await save_photo(
        data=data, content_type=content_type, admin_id=row.admin_id, reason=reason
    )
    row.photo_path = path
    row.photo_sha256 = digest
    row.photo_bytes = size
    row.photo_reason = reason[:64]
    row.has_photo = True
    db.add(row)
    await db.commit()
    await db.refresh(row)
    event(
        "security",
        "admin_verification_photo",
        admin_id=row.admin_id,
        verification_id=row.id,
        bytes=size,
        sha256=digest[:16],
    )
    return row


async def decide(
    db: AsyncSession, row: AdminVerification, policy: AdminGeoPolicy
) -> AdminVerification:
    """Evaluate the record against the policy and set the final status."""
    problems = []

    if policy.geo_required and not row.has_geo:
        problems.append("geo_missing")
    if policy.photo_required and not row.has_photo:
        problems.append("photo_missing")

    if row.has_geo:
        if not country_allowed(policy, row.country):
            problems.append("country_not_allowed")
        if row.accuracy_m is not None and row.accuracy_m > policy.max_accuracy_m:
            problems.append("accuracy_too_low")

    if problems:
        row.status = (
            VerificationStatus.REJECTED.value
            if policy.block_on_missing
            else VerificationStatus.PARTIAL.value
        )
        row.reject_reason = ",".join(problems)[:255]
        row.risk_score = min(100, 40 * len(problems))
    else:
        row.status = VerificationStatus.VERIFIED.value
        row.reject_reason = None
        row.verified_at = utcnow()

    db.add(row)
    await db.commit()
    await db.refresh(row)

    event(
        "security",
        "admin_verification_decided",
        level=logging.WARNING if problems else logging.INFO,
        admin_id=row.admin_id,
        verification_id=row.id,
        status=row.status,
        problems=problems,
    )
    return row


async def current_valid(
    db: AsyncSession, admin_id: int, policy: AdminGeoPolicy
) -> Optional[AdminVerification]:
    """The newest VERIFIED record still inside the validity window."""
    cutoff = utcnow() - timedelta(seconds=policy.valid_for_seconds)
    stmt = (
        select(AdminVerification)
        .where(
            AdminVerification.admin_id == admin_id,
            AdminVerification.status == VerificationStatus.VERIFIED.value,
            AdminVerification.deleted_at.is_(None),
            AdminVerification.verified_at.is_not(None),
            AdminVerification.verified_at >= cutoff,
        )
        .order_by(AdminVerification.verified_at.desc())
    )
    return (await db.execute(stmt)).scalars().first()


async def purge_one(db: AsyncSession, row: AdminVerification, *, by: str) -> None:
    """Delete the image file and mark the row revoked (keeps the audit trail)."""
    if row.photo_path:
        target = Path(settings.STORAGE_DIR) / row.photo_path
        try:
            target.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("could not delete verification image: %s", exc)
    row.deleted_at = utcnow()
    row.deleted_by = by[:32]
    row.status = VerificationStatus.REVOKED.value
    row.has_photo = False
    db.add(row)
    await db.commit()
    event(
        "security",
        "admin_verification_purged",
        admin_id=row.admin_id,
        verification_id=row.id,
        by=by,
    )


async def purge_expired(db: AsyncSession, policy: AdminGeoPolicy) -> int:
    """Retention job: remove evidence older than ``retention_days``."""
    if policy.retention_days <= 0:
        return 0
    cutoff = utcnow() - timedelta(days=policy.retention_days)
    rows = (
        await db.execute(
            select(AdminVerification).where(
                AdminVerification.created_at < cutoff,
                AdminVerification.deleted_at.is_(None),
            )
        )
    ).scalars().all()

    removed = 0
    for row in rows:
        await purge_one(db, row, by="retention")
        removed += 1
    if removed:
        logger.info("retention purged %s verification records", removed)
    return removed


