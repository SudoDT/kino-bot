"""Playback access control: subscription + access level + signed short-lived tokens."""
from __future__ import annotations

from typing import Optional, Tuple

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import ForbiddenError, NotFoundError, PaymentError
from app.core.security import create_stream_token
from app.db.base import utcnow
from app.models import (
    AccessLevel,
    Advertisement,
    Episode,
    Movie,
    Season,
    Series,
    Subtitle,
    User,
    VideoFile,
    VideoStatus,
    WatchHistory,
)
from app.services import settings_service, video_service
from app.services.subscription_service import AccessInfo


def access_denied_message(level: AccessLevel) -> str:
    if level == AccessLevel.BASIC:
        return "Bu kontent BASIC yoki PRO tarif uchun. Tarifni yangilang."
    if level == AccessLevel.PRO:
        return "Bu kontent faqat PRO tarif uchun. Tarifni yangilang."
    return "Bu kontent uchun obuna kerak."


async def get_movie_or_404(db: AsyncSession, movie_id: int) -> Movie:
    movie = await db.get(Movie, movie_id)
    if movie is None:
        raise NotFoundError("Kino topilmadi", code="movie_not_found")
    return movie


async def get_episode_or_404(db: AsyncSession, episode_id: int) -> Episode:
    episode = await db.get(Episode, episode_id)
    if episode is None:
        raise NotFoundError("Qism topilmadi", code="episode_not_found")
    return episode


async def resolve_episode_access(db: AsyncSession, episode: Episode) -> Tuple[Series, Season]:
    season = episode.season or await db.get(Season, episode.season_id)
    if season is None:
        raise NotFoundError("Sezon topilmadi", code="season_not_found")
    series = season.series or await db.get(Series, season.series_id)
    if series is None:
        raise NotFoundError("Serial topilmadi", code="series_not_found")
    return series, season


async def check_playback_allowed(
    db: AsyncSession,
    user: Optional[User],
    access: AccessInfo,
    *,
    movie: Optional[Movie] = None,
    episode: Optional[Episode] = None,
) -> AccessLevel:
    """Validate the user's plan against the content access level."""
    level = AccessLevel.FREE
    if movie is not None:
        if getattr(movie.status, "value", movie.status) != "published":
            raise NotFoundError("Kino mavjud emas", code="movie_unavailable")
        level = movie.access_level
    elif episode is not None:
        series, _season = await resolve_episode_access(db, episode)
        if getattr(series.status, "value", series.status) != "published" or not episode.is_published:
            raise NotFoundError("Qism mavjud emas", code="episode_unavailable")
        level = series.access_level

    level_value = getattr(level, "value", str(level))
    if user is None:
        if level_value != "free":
            raise PaymentError("Bu kontent uchun tizimga kirish va obuna kerak", code="subscription_required")
        return level

    if level_value != "free" and not access.can_watch_access_level(level_value):
        raise ForbiddenError(
            access_denied_message(AccessLevel(level_value)),
            code="subscription_required",
            details={"required_level": level_value, "current_plan": access.plan_code.value},
        )
    return level


async def available_qualities(
    db: AsyncSession, *, movie_id: Optional[int] = None, episode_id: Optional[int] = None
) -> list:
    stmt = select(VideoFile).where(VideoFile.status == VideoStatus.READY)
    stmt = (
        stmt.where(VideoFile.movie_id == movie_id)
        if movie_id
        else stmt.where(VideoFile.episode_id == episode_id)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [r.quality for r in rows]


async def get_subtitles(
    db: AsyncSession, *, movie_id: Optional[int] = None, episode_id: Optional[int] = None
) -> list:
    stmt = select(Subtitle)
    stmt = (
        stmt.where(Subtitle.movie_id == movie_id)
        if movie_id
        else stmt.where(Subtitle.episode_id == episode_id)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": s.id,
            "language": s.language,
            "label": s.label,
            "is_default": s.is_default,
            "url": video_service.media_url(s.file_path),
        }
        for s in rows
    ]


async def pick_ad(db: AsyncSession, access: AccessInfo, user: Optional[User]) -> Optional[dict]:
    """Return the advertisement that must be shown before playback (if any)."""
    if not access.has_ads or not settings_service.get_bool("ads.enabled", True):
        return None
    now = utcnow()
    stmt = (
        select(Advertisement)
        .where(Advertisement.is_active.is_(True), Advertisement.show_before_content.is_(True))
        .order_by(Advertisement.id.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    plan_code = access.plan_code.value
    for ad in rows:
        if ad.target_plan and ad.target_plan != plan_code:
            continue
        if ad.starts_at and ad.starts_at > now:
            continue
        if ad.ends_at and ad.ends_at < now:
            continue
        duration = min(max(ad.duration_seconds, access.ad_min_seconds), access.ad_max_seconds)
        return {
            "id": ad.id,
            "title": ad.title,
            "type": ad.ad_type,
            "media_url": video_service.media_url(ad.media_path),
            "text": ad.text,
            "destination_url": ad.destination_url,
            "button_label": ad.button_label,
            "duration_seconds": duration,
            "frequency": ad.frequency,
        }
    return None


async def issue_stream_token(
    db: AsyncSession,
    user: Optional[User],
    access: AccessInfo,
    *,
    movie: Optional[Movie] = None,
    episode: Optional[Episode] = None,
    session_key: Optional[str] = None,
) -> dict:
    """Validate access and mint a short-lived signed streaming token."""
    await check_playback_allowed(db, user, access, movie=movie, episode=episode)

    movie_id = movie.id if movie else None
    episode_id = episode.id if episode else None
    qualities = await available_qualities(db, movie_id=movie_id, episode_id=episode_id)
    if not qualities:
        raise NotFoundError("Video hali tayyor emas", code="video_not_ready")

    allowed = access.max_allowed_quality(qualities)
    if allowed is None:
        raise ForbiddenError(
            "Sizning tarifingizda bu kontent sifati mavjud emas",
            code="quality_not_allowed",
            details={"available": qualities},
        )

    token = create_stream_token(
        user_id=user.id if user else 0,
        movie_id=movie_id,
        episode_id=episode_id,
        session_id=session_key,
    )
    kind = "movies" if movie_id else "episodes"
    content_id = movie_id or episode_id

    return {
        "token": token,
        "expires_in": settings.STREAM_TOKEN_EXPIRE_MINUTES * 60,
        "qualities": [q for q in video_service.QUALITY_ORDER if q in qualities and q in access.allowed_qualities],
        "master_path": f"hls/{kind}/{content_id}/master.m3u8",
        "subtitles": await get_subtitles(db, movie_id=movie_id, episode_id=episode_id),
        "ad": await pick_ad(db, access, user),
    }


async def save_progress(
    db: AsyncSession,
    user: User,
    *,
    position_seconds: int,
    duration_seconds: Optional[int] = None,
    quality: Optional[str] = None,
    movie_id: Optional[int] = None,
    episode_id: Optional[int] = None,
    series_id: Optional[int] = None,
) -> WatchHistory:
    """Upsert continue-watching state.

    `views_count` counts unique viewers (a user's first write for a title), so a
    client cannot inflate popularity by spamming /progress. `watch_count` records
    resumptions and is capped to avoid an unbounded per-request counter.
    """
    position_seconds = max(0, int(position_seconds))
    if duration_seconds is not None:
        duration_seconds = max(0, int(duration_seconds))
        position_seconds = min(position_seconds, duration_seconds)

    stmt = select(WatchHistory).where(
        WatchHistory.user_id == user.id,
        WatchHistory.movie_id == movie_id,
        WatchHistory.episode_id == episode_id,
    )
    row = (await db.execute(stmt)).scalars().first()
    completed = bool(duration_seconds and position_seconds >= duration_seconds * 0.95)

    if row is None:
        row = WatchHistory(
            user_id=user.id,
            movie_id=movie_id,
            series_id=series_id,
            episode_id=episode_id,
            position_seconds=position_seconds,
            duration_seconds=duration_seconds,
            quality=quality,
            is_completed=completed,
            last_watched_at=utcnow(),
            watch_count=1,
        )
        db.add(row)
        await db.flush()
        # Unique-viewer counter incremented atomically in SQL: two concurrent first
        # views must not lose an increment (read-modify-write would).
        if movie_id:
            await db.execute(
                update(Movie).where(Movie.id == movie_id).values(views_count=Movie.views_count + 1)
            )
        elif series_id:
            await db.execute(
                update(Series).where(Series.id == series_id).values(views_count=Series.views_count + 1)
            )
    else:
        row.position_seconds = position_seconds
        row.duration_seconds = duration_seconds or row.duration_seconds
        row.quality = quality or row.quality
        row.is_completed = completed
        row.last_watched_at = utcnow()
        row.watch_count = min(row.watch_count + 1, 10_000)
    await db.commit()
    await db.refresh(row)
    return row
