"""Admin: content management, settings, audit logs."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, require_admin, require_super_admin
from app.core.errors import ConflictError, NotFoundError
from app.db.base import utcnow
from app.db.session import get_db
from app.models import (
    AccessLevel,
    Admin,
    AuditLog,
    ContentStatus,
    Genre,
    Movie,
    Plan,
    Setting,
    SupportTicket,
    User,
)
from app.schemas.common import Message, Paginated
from app.services import notification_service, settings_service

router = APIRouter(tags=["Admin: Content"])


class MovieUpsertRequest(BaseModel):
    slug: Optional[str] = Field(default=None, max_length=160)
    title: str = Field(min_length=1, max_length=255)
    title_ru: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = None
    description_ru: Optional[str] = None
    poster_path: Optional[str] = Field(default=None, max_length=512)
    backdrop_path: Optional[str] = Field(default=None, max_length=512)
    trailer_url: Optional[str] = Field(default=None, max_length=512)
    release_year: Optional[int] = Field(default=None, ge=1900, le=2100)
    country: Optional[str] = Field(default=None, max_length=80)
    age_rating: Optional[str] = Field(default=None, max_length=16)
    duration_seconds: Optional[int] = Field(default=None, ge=0)
    access_level: str = Field(default="free", pattern="^(free|basic|pro)$")
    status: str = Field(default="draft", pattern="^(draft|processing|published|archived)$")
    is_featured: bool = False
    genre_ids: list[int] = Field(default_factory=list)


def slugify(value: str) -> str:
    import re

    cleaned = re.sub(r"[^\w\u0400-\u04FF]+", "-", value.strip().lower(), flags=re.UNICODE).strip("-")
    return cleaned or "content"


@router.get("/movies", response_model=Paginated[dict])
async def admin_list_movies(
    q: Optional[str] = Query(default=None, max_length=120),
    status: Optional[str] = Query(default=None, pattern="^(draft|processing|published|archived)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    stmt = select(Movie)
    count_stmt = select(func.count(Movie.id))
    if q:
        pattern = f"%{q.strip().lower()}%"
        stmt = stmt.where(func.lower(Movie.title).like(pattern))
        count_stmt = count_stmt.where(func.lower(Movie.title).like(pattern))
    if status:
        stmt = stmt.where(Movie.status == ContentStatus(status))
        count_stmt = count_stmt.where(Movie.status == ContentStatus(status))

    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(stmt.order_by(Movie.id.desc()).limit(page_size).offset((page - 1) * page_size))
    ).scalars().all()
    items = [
        {
            "id": m.id,
            "slug": m.slug,
            "title": m.title,
            "release_year": m.release_year,
            "access_level": m.access_level.value,
            "status": m.status.value,
            "views_count": m.views_count,
            "poster_path": m.poster_path,
            "is_featured": m.is_featured,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]
    return Paginated.build(items, total, page, page_size)


@router.post("/movies", status_code=201)
async def admin_create_movie(
    payload: MovieUpsertRequest,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    slug = payload.slug or slugify(payload.title)
    exists = (await db.execute(select(Movie).where(Movie.slug == slug))).scalars().first()
    if exists:
        raise ConflictError("Bu slug band", code="slug_taken")

    movie = Movie(
        slug=slug,
        title=payload.title,
        title_ru=payload.title_ru,
        description=payload.description,
        description_ru=payload.description_ru,
        poster_path=payload.poster_path,
        backdrop_path=payload.backdrop_path,
        trailer_url=payload.trailer_url,
        release_year=payload.release_year,
        country=payload.country,
        age_rating=payload.age_rating,
        duration_seconds=payload.duration_seconds,
        access_level=AccessLevel(payload.access_level),
        status=ContentStatus(payload.status),
        is_featured=payload.is_featured,
    )
    if payload.genre_ids:
        genres = (await db.execute(select(Genre).where(Genre.id.in_(payload.genre_ids)))).scalars().all()
        movie.genres.extend(genres)
    db.add(movie)
    await db.commit()
    await db.refresh(movie)

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="create_movie",
        entity="movie",
        entity_id=str(movie.id),
        details=movie.title,
        ip_address=client_ip(request),
    )
    return {"id": movie.id, "slug": movie.slug}


@router.patch("/movies/{movie_id}", response_model=Message)
async def admin_update_movie(
    movie_id: int,
    payload: MovieUpsertRequest,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    movie = await db.get(Movie, movie_id)
    if movie is None:
        raise NotFoundError("Kino topilmadi", code="movie_not_found")

    for field in (
        "title",
        "title_ru",
        "description",
        "description_ru",
        "poster_path",
        "backdrop_path",
        "trailer_url",
        "release_year",
        "country",
        "age_rating",
        "duration_seconds",
        "is_featured",
    ):
        value = getattr(payload, field)
        if value is not None:
            setattr(movie, field, value)
    movie.access_level = AccessLevel(payload.access_level)
    movie.status = ContentStatus(payload.status)

    if payload.genre_ids:
        genres = (await db.execute(select(Genre).where(Genre.id.in_(payload.genre_ids)))).scalars().all()
        movie.genres = list(genres)
    await db.commit()

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="update_movie",
        entity="movie",
        entity_id=str(movie_id),
        ip_address=client_ip(request),
    )
    return Message(message="Kino yangilandi")


@router.delete("/movies/{movie_id}", response_model=Message)
async def admin_delete_movie(
    movie_id: int,
    request: Request,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    movie = await db.get(Movie, movie_id)
    if movie is None:
        raise NotFoundError("Kino topilmadi", code="movie_not_found")
    await db.delete(movie)
    await db.commit()
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="delete_movie",
        entity="movie",
        entity_id=str(movie_id),
        ip_address=client_ip(request),
    )
    return Message(message="Kino o'chirildi")



# ---------------------------------------------------------------------------
# settings, plans, audit logs, support
# ---------------------------------------------------------------------------
class SettingUpdate(BaseModel):
    key: str = Field(min_length=2, max_length=80)
    value: object


class PlanUpdate(BaseModel):
    price_per_day: Optional[int] = Field(default=None, ge=0)
    max_devices: Optional[int] = Field(default=None, ge=1, le=50)
    is_active: Optional[bool] = None


@router.get("/settings")
async def get_settings(
    admin: Admin = Depends(require_admin), db: AsyncSession = Depends(get_db)
) -> dict:
    rows = (await db.execute(select(Setting).order_by(Setting.key.asc()))).scalars().all()
    return {
        "values": await settings_service.load_settings(db),
        "rows": [
            {
                "key": r.key,
                "value": r.value,
                "value_type": r.value_type,
                "group": r.group,
                "is_public": r.is_public,
            }
            for r in rows
        ],
    }


@router.patch("/settings", response_model=Message)
async def update_setting(
    payload: SettingUpdate,
    request: Request,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    await settings_service.set_setting(db, payload.key, payload.value)
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="update_setting",
        entity="setting",
        entity_id=payload.key,
        ip_address=client_ip(request),
    )
    return Message(message="Sozlama saqlandi")


@router.patch("/plans/{code}", response_model=Message)
async def update_plan(
    code: str,
    payload: PlanUpdate,
    request: Request,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    plan = (await db.execute(select(Plan).where(Plan.code == code))).scalars().first()
    if plan is None:
        raise NotFoundError("Tarif topilmadi", code="plan_not_found")
    if payload.price_per_day is not None:
        plan.price_per_day = payload.price_per_day
    if payload.max_devices is not None:
        plan.max_devices = payload.max_devices
    if payload.is_active is not None:
        plan.is_active = payload.is_active
    await db.commit()
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="update_plan",
        entity="plan",
        entity_id=code,
        details=f"price={payload.price_per_day} devices={payload.max_devices}",
        ip_address=client_ip(request),
    )
    return Message(message="Tarif yangilandi")


@router.get("/audit-logs", response_model=Paginated[dict])
async def audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    total = int((await db.execute(select(func.count(AuditLog.id)))).scalar() or 0)
    rows = (
        await db.execute(
            select(AuditLog).order_by(AuditLog.id.desc()).limit(page_size).offset((page - 1) * page_size)
        )
    ).scalars().all()
    items = [
        {
            "id": r.id,
            "admin_id": r.admin_id,
            "user_id": r.user_id,
            "action": r.action,
            "entity": r.entity,
            "entity_id": r.entity_id,
            "details": r.details,
            "ip_address": r.ip_address,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return Paginated.build(items, total, page, page_size)


@router.get("/support", response_model=Paginated[dict])
async def admin_support_tickets(
    status: Optional[str] = Query(default=None, pattern="^(open|answered|closed)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    stmt = select(SupportTicket)
    count_stmt = select(func.count(SupportTicket.id))
    if status:
        stmt = stmt.where(SupportTicket.status == status)
        count_stmt = count_stmt.where(SupportTicket.status == status)
    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(stmt.order_by(SupportTicket.id.desc()).limit(page_size).offset((page - 1) * page_size))
    ).scalars().all()
    items = []
    for t in rows:
        user = await db.get(User, t.user_id) if t.user_id else None
        items.append(
            {
                "id": t.id,
                "subject": t.subject,
                "message": t.message,
                "status": t.status,
                "answer": t.answer,
                "user": user.display_name if user else None,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
        )
    return Paginated.build(items, total, page, page_size)


@router.post("/support/{ticket_id}/answer", response_model=Message)
async def answer_support_ticket(
    ticket_id: int,
    answer: str = Query(min_length=1, max_length=4000),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    ticket = await db.get(SupportTicket, ticket_id)
    if ticket is None:
        raise NotFoundError("Murojaat topilmadi", code="ticket_not_found")

    ticket.answer = answer
    ticket.status = "answered"
    ticket.answered_by_id = admin.id
    ticket.answered_at = utcnow()
    await db.commit()

    if ticket.user_id:
        user = await db.get(User, ticket.user_id)
        if user:
            await notification_service.notify_user_both(
                db, user, f"Javob: {ticket.subject}", answer, kind="support"
            )
    return Message(message="Javob yuborildi")

    return Paginated.build(items, total, page, page_size)
