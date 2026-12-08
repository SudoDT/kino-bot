"""Admin authentication: separate JWT audience with role claim."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, get_current_admin
from app.core.errors import UnauthorizedError
from app.core.login_guard import check_login_allowed, register_login_failure, reset_login_failures
from app.core.security import create_token, verify_password
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Admin
from app.services import notification_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Admin: Auth"])

ADMIN_TOKEN_HOURS = 8


class AdminLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AdminTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: str
    full_name: Optional[str] = None


@router.post("/login", response_model=AdminTokenOut)
async def admin_login(
    payload: AdminLoginRequest, request: Request, db: AsyncSession = Depends(get_db)
) -> AdminTokenOut:
    """Rate limited per IP *and* per account; identical error for unknown/wrong."""
    ip = client_ip(request)

    # Brute-force protection: per-IP sliding window + per-account lockout.
    await check_login_allowed(ip=ip, account=payload.email)

    admin = (
        await db.execute(select(Admin).where(func.lower(Admin.email) == payload.email.lower()))
    ).scalars().first()

    if admin is None or not admin.is_active or not verify_password(payload.password, admin.password_hash):
        register_login_failure(account=payload.email)
        logger.warning("Failed admin login for %s from %s", payload.email, ip)
        raise UnauthorizedError("Email yoki parol xato", code="invalid_admin_credentials")

    reset_login_failures("acct", payload.email)

    admin.last_login_at = utcnow()
    await db.commit()

    token = create_token(
        admin.id,
        token_type="admin",
        expires_delta=timedelta(hours=ADMIN_TOKEN_HOURS),
        extra={"role": admin.role.value},
    )
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="admin_login",
        entity="admin",
        entity_id=str(admin.id),
        ip_address=client_ip(request),
    )
    return AdminTokenOut(
        access_token=token,
        expires_in=ADMIN_TOKEN_HOURS * 3600,
        role=admin.role.value,
        full_name=admin.full_name,
    )


@router.get("/me")
async def admin_me(admin: Admin = Depends(get_current_admin)) -> dict:
    return {
        "id": admin.id,
        "email": admin.email,
        "full_name": admin.full_name,
        "role": admin.role.value,
        "is_super_admin": admin.is_super_admin,
    }
