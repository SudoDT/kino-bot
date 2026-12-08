"""Admin verification endpoints: geolocation, camera evidence, policy, logs.

Every route requires an admin JWT. Reading and deleting evidence is restricted to
**super admins** so a compromised editor account cannot clear the audit trail.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, get_admin_identity, require_super_admin
from app.core.config import settings
from app.core.errors import NotFoundError, ValidationError
from app.core.logging_setup import LOG_ROOT, event, search, summary, tail, tree
from app.db.session import get_db
from app.models import Admin, AdminGeoPolicy, AdminVerification, VerificationStatus
from app.schemas.common import Message, Paginated
from app.services import verification_service as vs

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Admin: Verification"])

# ---------------------------------------------------------------------------
# Dependency policy
# ---------------------------------------------------------------------------
# `get_admin_identity` validates the JWT **only**. It is used for the routes an
# admin must reach in order to *satisfy* geo/camera verification — otherwise
# they would deadlock: every request including /verification/* would 403.
# Everything else uses require_admin / require_super_admin, which additionally
# demand a VERIFIED record, so a stolen token cannot open the panel.
IdentityAdmin = Depends(get_admin_identity)


# ---------------------------------------------------------------------------
# policy
# ---------------------------------------------------------------------------
class PolicyOut(BaseModel):
    geo_required: bool
    photo_required: bool
    allowed_countries: str
    max_accuracy_m: int
    valid_for_seconds: int
    retention_days: int
    block_on_missing: bool


class PolicyUpdate(BaseModel):
    geo_required: Optional[bool] = None
    photo_required: Optional[bool] = None
    allowed_countries: Optional[str] = Field(default=None, max_length=255)
    max_accuracy_m: Optional[int] = Field(default=None, ge=10, le=100_000)
    valid_for_seconds: Optional[int] = Field(default=None, ge=300, le=2_592_000)
    retention_days: Optional[int] = Field(default=None, ge=0, le=3650)
    block_on_missing: Optional[bool] = None


def _policy_out(row: AdminGeoPolicy) -> PolicyOut:
    return PolicyOut(
        geo_required=row.geo_required,
        photo_required=row.photo_required,
        allowed_countries=row.allowed_countries,
        max_accuracy_m=row.max_accuracy_m,
        valid_for_seconds=row.valid_for_seconds,
        retention_days=row.retention_days,
        block_on_missing=row.block_on_missing,
    )


@router.get("/verification/policy", response_model=PolicyOut)
async def read_policy(
    admin: Admin = IdentityAdmin, db: AsyncSession = Depends(get_db)
) -> PolicyOut:
    """Policy must be readable *before* verification, so the panel knows what to ask."""
    return _policy_out(await vs.get_policy(db))


@router.patch("/verification/policy", response_model=PolicyOut)
async def update_policy(
    payload: PolicyUpdate,
    request: Request,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> PolicyOut:
    row = await vs.get_policy(db)
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(row, field, value)
    db.add(row)
    await db.commit()
    await db.refresh(row)

    event(
        "admin",
        "verification_policy_updated",
        admin_id=admin.id,
        changes=payload.model_dump(exclude_none=True),
        ip=client_ip(request),
    )
    return _policy_out(row)


# ---------------------------------------------------------------------------
# capture flow (called by the admin web panel right after login)
# ---------------------------------------------------------------------------
class StartOut(BaseModel):
    verification_id: int
    status: str
    geo_required: bool
    photo_required: bool
    allowed_countries: str
    max_accuracy_m: int
    valid_for_seconds: int


class GeoIn(BaseModel):
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lon: Optional[float] = Field(default=None, ge=-180, le=180)
    accuracy_m: Optional[int] = Field(default=None, ge=0, le=100_000)
    country: Optional[str] = Field(default=None, max_length=2)
    region: Optional[str] = Field(default=None, max_length=80)
    city: Optional[str] = Field(default=None, max_length=80)
    source: str = Field(default="gps", pattern="^(gps|ip|manual)$")


class VerificationOut(BaseModel):
    id: int
    status: str
    has_geo: bool
    has_photo: bool
    lat: Optional[float] = None
    lon: Optional[float] = None
    accuracy_m: Optional[int] = None
    country: Optional[str] = None
    region: Optional[str] = None
    city: Optional[str] = None
    photo_path: Optional[str] = None
    reject_reason: Optional[str] = None
    risk_score: int = 0
    verified_at: Optional[str] = None
    created_at: Optional[str] = None


def _out(row: AdminVerification) -> VerificationOut:
    return VerificationOut(
        id=row.id,
        status=row.status,
        has_geo=row.has_geo,
        has_photo=row.has_photo,
        lat=row.lat,
        lon=row.lon,
        accuracy_m=row.accuracy_m,
        country=row.country,
        region=row.region,
        city=row.city,
        photo_path=row.photo_path if row.deleted_at is None else None,
        reject_reason=row.reject_reason,
        risk_score=row.risk_score or 0,
        verified_at=row.verified_at.isoformat() if row.verified_at else None,
        created_at=row.created_at.isoformat() if row.created_at else None,
    )


@router.post("/verification/start", response_model=StartOut, status_code=201)
async def start(
    request: Request,
    admin: Admin = IdentityAdmin,
    db: AsyncSession = Depends(get_db),
) -> StartOut:
    """Open a verification record. The panel then posts geo and/or a selfie."""
    policy = await vs.get_policy(db)

    existing = await vs.current_valid(db, admin.id, policy)
    if existing is not None:
        return StartOut(
            verification_id=existing.id,
            status=existing.status,
            geo_required=policy.geo_required,
            photo_required=policy.photo_required,
            allowed_countries=policy.allowed_countries,
            max_accuracy_m=policy.max_accuracy_m,
            valid_for_seconds=policy.valid_for_seconds,
        )

    row = await vs.start_verification(
        db,
        admin=admin,
        session_key=None,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    return StartOut(
        verification_id=row.id,
        status=row.status,
        geo_required=policy.geo_required,
        photo_required=policy.photo_required,
        allowed_countries=policy.allowed_countries,
        max_accuracy_m=policy.max_accuracy_m,
        valid_for_seconds=policy.valid_for_seconds,
    )


@router.post("/verification/{verification_id}/geo", response_model=VerificationOut)
async def post_geo(
    verification_id: int,
    payload: GeoIn,
    admin: Admin = IdentityAdmin,
    db: AsyncSession = Depends(get_db),
) -> VerificationOut:
    row = await db.get(AdminVerification, verification_id)
    if row is None or row.admin_id != admin.id:
        raise NotFoundError("Verifikatsiya topilmadi", code="verification_not_found")

    policy = await vs.get_policy(db)
    row = await vs.attach_geo(
        db,
        row,
        lat=payload.lat,
        lon=payload.lon,
        accuracy_m=payload.accuracy_m,
        country=payload.country,
        region=payload.region,
        city=payload.city,
        source=payload.source,
    )
    row = await vs.decide(db, row, policy)
    return _out(row)


@router.post("/verification/{verification_id}/photo", response_model=VerificationOut)
async def post_photo(
    verification_id: int,
    file: UploadFile = File(...),
    reason: str = Form(default="login"),
    admin: Admin = IdentityAdmin,
    db: AsyncSession = Depends(get_db),
) -> VerificationOut:
    """Camera selfie. Real images only — the type is checked by magic bytes."""
    row = await db.get(AdminVerification, verification_id)
    if row is None or row.admin_id != admin.id:
        raise NotFoundError("Verifikatsiya topilmadi", code="verification_not_found")

    data = await file.read()
    try:
        row = await vs.attach_photo(
            db, row, data=data, content_type=file.content_type or "", reason=reason
        )
    except ValueError as exc:
        raise ValidationError(
            "Rasm qabul qilinmadi", code=str(exc), details={"reason": str(exc)}
        ) from exc

    policy = await vs.get_policy(db)
    row = await vs.decide(db, row, policy)
    return _out(row)


@router.get("/verification/status", response_model=VerificationOut)
async def my_status(
    admin: Admin = IdentityAdmin, db: AsyncSession = Depends(get_db)
) -> VerificationOut:
    """Latest verification for the caller — drives the panel's lock screen."""
    policy = await vs.get_policy(db)
    valid = await vs.current_valid(db, admin.id, policy)
    if valid is not None:
        return _out(valid)

    row = (
        await db.execute(
            select(AdminVerification)
            .where(AdminVerification.admin_id == admin.id)
            .order_by(AdminVerification.id.desc())
        )
    ).scalars().first()
    if row is None:
        return VerificationOut(
            id=0, status=VerificationStatus.PENDING.value, has_geo=False, has_photo=False
        )
    return _out(row)


# ---------------------------------------------------------------------------
# owner view: browse evidence, open an image, delete it
# ---------------------------------------------------------------------------
@router.get("/verification/records", response_model=Paginated[dict])
async def list_records(
    status: Optional[str] = Query(default=None, pattern="^(pending|partial|verified|rejected|revoked)$"),
    admin_id: Optional[int] = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    """Every verification attempt, newest first. Super admin only."""
    stmt = select(AdminVerification)
    count_stmt = select(func.count(AdminVerification.id))

    if status:
        stmt = stmt.where(AdminVerification.status == status)
        count_stmt = count_stmt.where(AdminVerification.status == status)
    if admin_id:
        stmt = stmt.where(AdminVerification.admin_id == admin_id)
        count_stmt = count_stmt.where(AdminVerification.admin_id == admin_id)

    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(
            stmt.order_by(AdminVerification.id.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()

    items = []
    for row in rows:
        owner = await db.get(Admin, row.admin_id)
        items.append(
            {
                **_out(row).model_dump(),
                "admin_email": owner.email if owner else None,
                "admin_name": owner.full_name if owner else None,
                "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None,
                "deleted_by": row.deleted_by,
            }
        )
    return Paginated.build(items, total, page, page_size)


@router.get("/verification/{verification_id}/photo")
async def get_photo(
    verification_id: int,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    """Stream the stored selfie. Never public, never cached."""
    row = await db.get(AdminVerification, verification_id)
    if row is None or not row.photo_path or row.deleted_at is not None:
        raise NotFoundError("Rasm topilmadi", code="photo_not_found")

    target = (Path(settings.STORAGE_DIR) / row.photo_path).resolve()
    root = (Path(settings.STORAGE_DIR) / "verifications").resolve()
    if root not in target.parents or not target.is_file():
        raise NotFoundError("Rasm topilmadi", code="photo_not_found")

    event("security", "admin_verification_photo_viewed", admin_id=admin.id, verification_id=row.id)
    return FileResponse(
        target,
        media_type="image/jpeg" if target.suffix == ".jpg" else "application/octet-stream",
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"},
    )


@router.delete("/verification/{verification_id}", response_model=Message)
async def delete_record(
    verification_id: int,
    request: Request,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Revoke a verification and delete its image (audit row is kept)."""
    row = await db.get(AdminVerification, verification_id)
    if row is None:
        raise NotFoundError("Verifikatsiya topilmadi", code="verification_not_found")

    await vs.purge_one(db, row, by=f"admin:{admin.id}")
    event(
        "admin",
        "verification_deleted",
        admin_id=admin.id,
        verification_id=verification_id,
        ip=client_ip(request),
    )
    return Message(message="Verifikatsiya o'chirildi")


@router.post("/verification/purge-expired", response_model=Message)
async def purge_expired(
    admin: Admin = Depends(require_super_admin), db: AsyncSession = Depends(get_db)
) -> Message:
    policy = await vs.get_policy(db)
    removed = await vs.purge_expired(db, policy)
    return Message(message=f"{removed} ta eski yozuv tozalandi")


# ---------------------------------------------------------------------------
# logs: the single tree, readable from the web panel
# ---------------------------------------------------------------------------
@router.get("/logs/tree")
async def logs_tree(admin: Admin = IdentityAdmin) -> dict:
    """Channels and their files — the panel's file browser.

    Deliberately reachable with a JWT alone: an admin must be able to read the
    logs that explain *why* verification failed.
    """
    return {"root": str(LOG_ROOT), "channels": tree()}


@router.get("/logs/{channel}")
async def logs_tail(
    channel: str,
    lines: int = Query(default=100, ge=1, le=1000),
    filename: Optional[str] = Query(default=None, max_length=120),
    only_errors: bool = Query(default=False),
    admin: Admin = IdentityAdmin,
) -> dict:
    return {
        "channel": channel,
        "entries": tail(channel, lines=lines, filename=filename, only_errors=only_errors),
    }


@router.get("/logs/{channel}/search")
async def logs_search(
    channel: str,
    q: str = Query(min_length=2, max_length=80),
    limit: int = Query(default=100, ge=1, le=500),
    admin: Admin = IdentityAdmin,
) -> dict:
    return {"channel": channel, "query": q, "entries": search(channel, q, limit=limit)}


@router.get("/logs/summary/all")
async def logs_summary(admin: Admin = IdentityAdmin) -> dict:
    """Error counts per channel — the dashboard headline."""
    return {"errors": summary()}



