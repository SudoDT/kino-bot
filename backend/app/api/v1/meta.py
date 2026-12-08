"""Public metadata: app config, telegram gate info, health, mandatory channels."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Advertisement, Genre, MandatoryChannel
from app.schemas.catalog import GenreOut
from app.services import settings_service
from app.services.video_service import media_url

router = APIRouter(tags=["Meta"])


@router.get("/meta/public")
async def public_meta(db: AsyncSession = Depends(get_db)) -> dict:
    """Everything the WebApp may know before authenticating (no secrets)."""
    await settings_service.load_settings(db)
    return {
        "app_name": settings.APP_NAME,
        "env": settings.ENV,
        "telegram_only": settings.TELEGRAM_ONLY,
        "bot_username": settings.BOT_USERNAME,
        "webapp_url": settings.WEBAPP_URL,
        "support_telegram": settings_service.get_setting("site.support_telegram"),
        "languages": settings.SUPPORTED_LANGUAGES,
        "default_language": settings.DEFAULT_LANGUAGE,
        "settings": settings_service.public_settings(),
    }


@router.get("/mandatory-channels")
async def mandatory_channels(db: AsyncSession = Depends(get_db)) -> list:
    """Channels a FREE user must join (public links only, no member data)."""
    rows = (
        await db.execute(
            select(MandatoryChannel)
            .where(MandatoryChannel.is_active.is_(True))
            .order_by(MandatoryChannel.id.asc())
        )
    ).scalars().all()
    return [
        {
            "id": row.id,
            "chat_id": row.chat_id,
            "title": row.title,
            "invite_link": row.invite_link,
            "for_plan": row.for_plan,
        }
        for row in rows
    ]


@router.get("/genres", response_model=list[GenreOut])
async def public_genres(db: AsyncSession = Depends(get_db)) -> list[GenreOut]:
    """Public genre list (the WebApp filter bar needs it before login)."""
    rows = (
        await db.execute(
            select(Genre).where(Genre.is_active.is_(True)).order_by(Genre.id.asc())
        )
    ).scalars().all()
    return [GenreOut.model_validate(g) for g in rows]


@router.get("/ads")
async def public_ads(
    plan: Optional[str] = Query(default=None, pattern="^(free|basic|pro)$"),
    limit: int = Query(default=10, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> list:
    """Active advertisements for the WebApp player.

    Only creatives that are enabled, inside their schedule window and targeted at
    the caller's plan (or at everyone) are returned. No admin data leaks.
    """
    now = utcnow()
    stmt = (
        select(Advertisement)
        .where(Advertisement.is_active.is_(True))
        .order_by(Advertisement.id.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()

    result = []
    for ad in rows:
        if ad.starts_at is not None and ad.starts_at > now:
            continue
        if ad.ends_at is not None and ad.ends_at < now:
            continue
        if ad.target_plan and plan and ad.target_plan != plan:
            continue
        if ad.target_plan and not plan:
            # Anonymous viewer: only show plan-neutral creatives.
            continue
        result.append(
            {
                "id": ad.id,
                "title": ad.title,
                "type": ad.ad_type,
                "media_url": media_url(ad.media_path),
                "text": ad.text,
                "destination_url": ad.destination_url,
                "button_label": ad.button_label,
                "duration_seconds": ad.duration_seconds,
                "frequency": ad.frequency,
                "show_before_content": ad.show_before_content,
            }
        )
        if len(result) >= limit:
            break

    return result


@router.post("/ads/{ad_id}/view")
async def record_ad_view(ad_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    """Count an impression (called by the player when the ad starts)."""
    ad = await db.get(Advertisement, ad_id)
    if ad is None:
        return {"ok": False}
    ad.views_count = (ad.views_count or 0) + 1
    await db.commit()
    return {"ok": True}


@router.post("/ads/{ad_id}/click")
async def record_ad_click(ad_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    """Count a click on the ad CTA."""
    ad = await db.get(Advertisement, ad_id)
    if ad is None:
        return {"ok": False}
    ad.clicks_count = (ad.clicks_count or 0) + 1
    await db.commit()
    return {"ok": True}
