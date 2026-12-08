"""Admin studio: media uploads, HLS transcoding, series/season/episode and ad CRUD.

Everything an operator needs to publish content without touching SQL:

* upload posters / backdrops / ad creatives (image)
* upload a movie or episode video file -> FFmpeg -> HLS renditions
* full CRUD for series, seasons, episodes
* full CRUD for advertisements (unlimited count, per-plan targeting)
* genres and mandatory channels

All routes require an admin JWT (`require_admin`); destructive or global
settings require `require_super_admin`.
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import aiofiles
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, require_admin, require_super_admin
from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.upload_guard import UploadRejected, validate_upload
from app.core.urls import UnsafeUrlError, validate_public_url
from app.db.base import utcnow
from app.db.session import get_db, session_scope
from app.models import (
    AccessLevel,
    Advertisement,
    Admin,
    ContentStatus,
    Episode,
    Genre,
    MandatoryChannel,
    Movie,
    Season,
    Series,
    VideoFile,
    VideoStatus,
)
from app.schemas.common import Message, Paginated
from app.services import notification_service, video_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Admin: Studio"])

# ---------------------------------------------------------------------------
# upload rules
# ---------------------------------------------------------------------------
IMAGE_TYPES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
IMAGE_MAX_BYTES = 10 * 1024 * 1024

VIDEO_TYPES = {
    "video/mp4": ".mp4",
    "video/x-matroska": ".mkv",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "video/x-msvideo": ".avi",
    "application/octet-stream": ".mp4",
}
VIDEO_MAX_BYTES = int(settings.MAX_UPLOAD_MB) * 1024 * 1024

MEDIA_FOLDERS = {
    "posters": "posters",
    "backdrops": "posters",
    "advertisements": "advertisements",
    "thumbnails": "thumbnails",
}

SLUG_RE = r"^(free|basic|pro)$"


def _safe_name(original: Optional[str], suffix: str) -> str:
    stem = Path(original or "file").stem.lower()
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in stem)[:48].strip("-")
    return f"{cleaned or 'file'}-{secrets.token_hex(6)}{suffix}"


async def _store_upload(
    upload: UploadFile,
    *,
    folder: str,
    allowed: dict,
    max_bytes: int,
) -> tuple[str, int]:
    """Stream an upload to disk. Returns (relative path, size in bytes)."""
    if folder not in MEDIA_FOLDERS:
        raise ValidationError("Noto'g'ri papka", code="invalid_folder")

    # Magic-byte + extension validation, BEFORE the declared content-type is
    # trusted and before a single byte reaches storage:
    #
    #   * a `.php` filename is refused even when the client sends
    #     `Content-Type: image/png`;
    #   * a file named `cat.jpg` whose first bytes are `<?php` is refused -
    #     the content-type check alone can never catch that;
    #   * `shell.php.`, `photo.jpg.php` and `%2e%2e%2fshell.php` are normalised
    #     and refused.
    try:
        await validate_upload(upload, allow=allowed, max_bytes=max_bytes)
    except UploadRejected as exc:
        # Translate to the project's error type so the response shape matches
        # the rest of the admin API (and gets the uniform-404 treatment).
        raise ValidationError(
            exc.message,
            code=exc.code,
            details=exc.detail.get("details", {}) if isinstance(exc.detail, dict) else {},
        ) from exc

    content_type = (upload.content_type or "").lower().split(";")[0].strip()
    suffix = allowed.get(content_type)
    if suffix is None:
        raise ValidationError(
            f"Fayl turi qo'llab-quvvatlanmaydi: {content_type or 'unknown'}",
            code="unsupported_file_type",
            details={"allowed": sorted(allowed)},
        )

    target_dir = Path(settings.STORAGE_DIR) / MEDIA_FOLDERS[folder]
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = _safe_name(upload.filename, suffix)
    target = target_dir / filename

    written = 0
    try:
        async with aiofiles.open(target, "wb") as handle:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise ValidationError(
                        f"Fayl juda katta (maksimal {max_bytes // (1024 * 1024)} MB)",
                        code="file_too_large",
                    )
                await handle.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()

    if written == 0:
        target.unlink(missing_ok=True)
        raise ValidationError("Bo'sh fayl", code="empty_file")

    relative = f"{MEDIA_FOLDERS[folder]}/{filename}"
    return relative, written


# ---------------------------------------------------------------------------
# image upload (posters, backdrops, ad creatives)
# ---------------------------------------------------------------------------
class MediaUploadOut(BaseModel):
    path: str
    url: str
    size_bytes: int


@router.post("/media/upload", response_model=MediaUploadOut, status_code=201)
async def upload_image(
    file: UploadFile = File(...),
    folder: str = Form(default="posters"),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> MediaUploadOut:
    """Upload a poster / backdrop / ad image. Returns the relative path to store."""
    relative, size = await _store_upload(
        file, folder=folder, allowed=IMAGE_TYPES, max_bytes=IMAGE_MAX_BYTES
    )
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="media_upload",
        entity="media",
        entity_id=relative,
        details=f"{size} bytes",
        ip_address=client_ip(request) if request else None,
    )
    return MediaUploadOut(
        path=relative, url=f"{settings.MEDIA_URL_PREFIX}/{relative}", size_bytes=size
    )


# ---------------------------------------------------------------------------
# video upload -> FFmpeg -> HLS
# ---------------------------------------------------------------------------
class VideoUploadOut(BaseModel):
    job_id: str
    source_path: str
    size_bytes: int
    status: str
    movie_id: Optional[int] = None
    episode_id: Optional[int] = None


async def _transcode_and_publish(
    *,
    kind: str,
    content_id: int,
    source_path: Path,
    qualities: List[str],
    job_id: str,
) -> None:
    """Background task: transcode then flip the content to `published`."""
    from app.services import video_service as vs

    try:
        async with session_scope() as db:
            rows = await vs.transcode_content(
                db, kind=kind, content_id=content_id, source_path=source_path, qualities=qualities
            )
            ready = [r.quality for r in rows if r.status == VideoStatus.READY]
            if ready:
                if kind == "movies":
                    movie = await db.get(Movie, content_id)
                    if movie is not None:
                        movie.status = ContentStatus.PUBLISHED
                        if movie.duration_seconds is None:
                            movie.duration_seconds = vs.probe_duration(source_path)
                await db.commit()
            logger.info("transcode job %s finished (%s %s): %s", job_id, kind, content_id, ready)
    except Exception:  # pragma: no cover - background worker
        logger.exception("transcode job %s failed", job_id)


@router.post("/media/upload-video", response_model=VideoUploadOut, status_code=202)
async def upload_video(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    kind: str = Form(default="movies"),
    content_id: int = Form(...),
    qualities: str = Form(default="360p,720p"),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> VideoUploadOut:
    """Upload a source video and transcode it to HLS in the background.

    `kind` is `movies` or `episodes`; `content_id` is the movie or episode id.
    """
    if kind not in {"movies", "episodes"}:
        raise ValidationError("kind 'movies' yoki 'episodes' bo'lishi kerak", code="invalid_kind")

    if kind == "movies" and await db.get(Movie, content_id) is None:
        raise NotFoundError("Kino topilmadi", code="movie_not_found")
    if kind == "episodes" and await db.get(Episode, content_id) is None:
        raise NotFoundError("Qism topilmadi", code="episode_not_found")

    relative, size = await _store_upload(
        file, folder="posters", allowed=VIDEO_TYPES, max_bytes=VIDEO_MAX_BYTES
    )

    # Move the raw file out of the public posters folder into temp/.
    temp_dir = Path(settings.STORAGE_DIR) / "temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    source = temp_dir / Path(relative).name
    Path(settings.STORAGE_DIR, relative).rename(source)

    requested = [q.strip() for q in qualities.split(",") if q.strip()]
    valid = [q for q in requested if q in video_service.QUALITY_ORDER] or ["360p", "720p"]

    job_id = secrets.token_hex(8)
    background.add_task(
        _transcode_and_publish,
        kind=kind,
        content_id=content_id,
        source_path=source,
        qualities=valid,
        job_id=job_id,
    )

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="video_upload",
        entity=kind,
        entity_id=str(content_id),
        details=f"{size} bytes job={job_id}",
        ip_address=client_ip(request) if request else None,
    )
    return VideoUploadOut(
        job_id=job_id,
        source_path=str(source).replace("\\", "/"),
        size_bytes=size,
        status="queued",
        movie_id=content_id if kind == "movies" else None,
        episode_id=content_id if kind == "episodes" else None,
    )


@router.get("/media/video-status/{kind}/{content_id}")
async def video_status(
    kind: str,
    content_id: int,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Poll transcoding progress for a movie or episode."""
    if kind not in {"movies", "episodes"}:
        raise ValidationError("invalid kind", code="invalid_kind")

    stmt = select(VideoFile).where(
        VideoFile.movie_id == content_id if kind == "movies" else VideoFile.episode_id == content_id
    )
    rows = (await db.execute(stmt)).scalars().all()
    return {
        "kind": kind,
        "content_id": content_id,
        "renditions": [
            {
                "quality": r.quality,
                "status": r.status.value,
                "hls_path": r.hls_path,
                "size_bytes": r.size_bytes,
                "error": r.error_message,
            }
            for r in rows
        ],
        "ready": [r.quality for r in rows if r.status == VideoStatus.READY],
    }


@router.post("/media/retranscode/{kind}/{content_id}", response_model=Message)
async def retranscode(
    kind: str,
    content_id: int,
    background: BackgroundTasks,
    source_path: str = Query(min_length=3),
    qualities: str = Query(default="360p,720p"),
    admin: Admin = Depends(require_super_admin),
) -> Message:
    """Re-run transcoding from an already stored source file."""
    source = Path(source_path)
    if not source.is_file():
        raise NotFoundError("Manba fayl topilmadi", code="source_not_found")

    valid = [q.strip() for q in qualities.split(",") if q.strip() in video_service.QUALITY_ORDER]
    background.add_task(
        _transcode_and_publish,
        kind=kind,
        content_id=content_id,
        source_path=source,
        qualities=valid or ["360p", "720p"],
        job_id=secrets.token_hex(8),
    )
    return Message(message="Transcode boshlandi")


# ---------------------------------------------------------------------------
# series / seasons / episodes
# ---------------------------------------------------------------------------
class SeriesRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    slug: Optional[str] = Field(default=None, max_length=160)
    title_ru: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = None
    description_ru: Optional[str] = None
    poster_path: Optional[str] = Field(default=None, max_length=512)
    backdrop_path: Optional[str] = Field(default=None, max_length=512)
    trailer_url: Optional[str] = Field(default=None, max_length=512)
    release_year: Optional[int] = Field(default=None, ge=1900, le=2100)
    country: Optional[str] = Field(default=None, max_length=80)
    age_rating: Optional[str] = Field(default=None, max_length=16)
    access_level: str = Field(default="free", pattern=SLUG_RE)
    status: str = Field(default="draft", pattern="^(draft|processing|published|archived)$")
    is_featured: bool = False
    genre_ids: List[int] = Field(default_factory=list)


class SeasonRequest(BaseModel):
    season_number: int = Field(ge=1, le=200)
    title: Optional[str] = Field(default=None, max_length=160)
    description: Optional[str] = None
    poster_path: Optional[str] = Field(default=None, max_length=512)
    release_year: Optional[int] = Field(default=None, ge=1900, le=2100)


class EpisodeRequest(BaseModel):
    episode_number: int = Field(ge=1, le=5000)
    title: Optional[str] = Field(default=None, max_length=255)
    title_ru: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = None
    poster_path: Optional[str] = Field(default=None, max_length=512)
    duration_seconds: Optional[int] = Field(default=None, ge=0)
    is_published: bool = True


def _unique_slug(title: str) -> str:
    """Build a URL-safe slug from a title (Cyrillic is transliterated)."""
    table = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
        "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh",
        "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya",
        "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h", "’": "", "'": "",
    }
    lowered = (title or "").strip().lower()
    transliterated = "".join(table.get(ch, ch) for ch in lowered)
    cleaned = "".join(ch if ch.isalnum() else "-" for ch in transliterated)
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    cleaned = cleaned.strip("-")[:110]
    return cleaned or f"content-{secrets.token_hex(4)}"



@router.get("/series", response_model=Paginated[dict])
async def admin_list_series(
    q: Optional[str] = Query(default=None, max_length=120),
    status: Optional[str] = Query(default=None, pattern="^(draft|processing|published|archived)$"),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=20, ge=1, le=100),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    stmt = select(Series)
    count_stmt = select(func.count(Series.id))
    if q:
        pattern = f"%{q.strip().lower()}%"
        stmt = stmt.where(func.lower(Series.title).like(pattern))
        count_stmt = count_stmt.where(func.lower(Series.title).like(pattern))
    if status:
        stmt = stmt.where(Series.status == ContentStatus(status))
        count_stmt = count_stmt.where(Series.status == ContentStatus(status))

    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(stmt.order_by(Series.id.desc()).limit(page_size).offset((page - 1) * page_size))
    ).scalars().all()
    items = [
        {
            "id": s.id,
            "slug": s.slug,
            "title": s.title,
            "release_year": s.release_year,
            "access_level": s.access_level.value,
            "status": s.status.value,
            "seasons": len(s.seasons),
            "episodes": sum(len(season.episodes) for season in s.seasons),
            "views_count": s.views_count,
            "poster_path": s.poster_path,
            "created_at": s.created_at.isoformat() if s.created_at else None,
        }
        for s in rows
    ]
    return Paginated.build(items, total, page, page_size)


@router.post("/series", status_code=201)
async def admin_create_series(
    payload: SeriesRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> dict:
    slug = payload.slug or _unique_slug(payload.title)
    if (await db.execute(select(Series).where(Series.slug == slug))).scalars().first():
        raise ConflictError("Bunday slug mavjud", code="slug_taken")

    series = Series(
        slug=slug,
        title=payload.title.strip(),
        title_ru=payload.title_ru,
        description=payload.description,
        description_ru=payload.description_ru,
        poster_path=payload.poster_path,
        backdrop_path=payload.backdrop_path,
        trailer_url=payload.trailer_url,
        release_year=payload.release_year,
        country=payload.country,
        age_rating=payload.age_rating,
        access_level=AccessLevel(payload.access_level),
        status=ContentStatus(payload.status),
        is_featured=payload.is_featured,
    )
    if payload.genre_ids:
        genres = (
            await db.execute(select(Genre).where(Genre.id.in_(payload.genre_ids)))
        ).scalars().all()
        series.genres.extend(genres)
    db.add(series)
    await db.commit()
    await db.refresh(series)

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="series_create",
        entity="series",
        entity_id=str(series.id),
        details=series.title,
        ip_address=client_ip(request) if request else None,
    )
    return {"id": series.id, "slug": series.slug, "title": series.title}


@router.patch("/series/{series_id}", response_model=Message)
async def admin_update_series(
    series_id: int,
    payload: SeriesRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> Message:
    series = await db.get(Series, series_id)
    if series is None:
        raise NotFoundError("Serial topilmadi", code="series_not_found")

    series.title = payload.title.strip()
    series.title_ru = payload.title_ru
    series.description = payload.description
    series.description_ru = payload.description_ru
    series.poster_path = payload.poster_path
    series.backdrop_path = payload.backdrop_path
    series.trailer_url = payload.trailer_url
    series.release_year = payload.release_year
    series.country = payload.country
    series.age_rating = payload.age_rating
    series.access_level = AccessLevel(payload.access_level)
    series.status = ContentStatus(payload.status)
    series.is_featured = payload.is_featured
    if payload.genre_ids:
        genres = (
            await db.execute(select(Genre).where(Genre.id.in_(payload.genre_ids)))
        ).scalars().all()
        series.genres = list(genres)
    await db.commit()

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="series_update",
        entity="series",
        entity_id=str(series.id),
        details=series.title,
        ip_address=client_ip(request) if request else None,
    )
    return Message(message="Serial yangilandi")


@router.delete("/series/{series_id}", response_model=Message)
async def admin_delete_series(
    series_id: int,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> Message:
    series = await db.get(Series, series_id)
    if series is None:
        raise NotFoundError("Serial topilmadi", code="series_not_found")
    title = series.title
    await db.delete(series)
    await db.commit()
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="series_delete",
        entity="series",
        entity_id=str(series_id),
        details=title,
        ip_address=client_ip(request) if request else None,
    )
    return Message(message="Serial o'chirildi")


@router.get("/series/{series_id}/seasons")
async def admin_list_seasons(
    series_id: int,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    series = await db.get(Series, series_id)
    if series is None:
        raise NotFoundError("Serial topilmadi", code="series_not_found")
    return {
        "series_id": series.id,
        "title": series.title,
        "seasons": [
            {
                "id": season.id,
                "season_number": season.season_number,
                "title": season.title,
                "poster_path": season.poster_path,
                "episodes": [
                    {
                        "id": ep.id,
                        "episode_number": ep.episode_number,
                        "title": ep.title,
                        "duration_seconds": ep.duration_seconds,
                        "is_published": ep.is_published,
                        "has_video": bool(ep.video_files),
                    }
                    for ep in season.episodes
                ],
            }
            for season in series.seasons
        ],
    }


@router.post("/series/{series_id}/seasons", status_code=201)
async def admin_create_season(
    series_id: int,
    payload: SeasonRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> dict:
    if await db.get(Series, series_id) is None:
        raise NotFoundError("Serial topilmadi", code="series_not_found")

    existing = (
        await db.execute(
            select(Season).where(
                Season.series_id == series_id, Season.season_number == payload.season_number
            )
        )
    ).scalars().first()
    if existing is not None:
        raise ConflictError("Bu mavsum raqami allaqachon mavjud", code="season_exists")

    season = Season(
        series_id=series_id,
        season_number=payload.season_number,
        title=payload.title,
        description=payload.description,
        poster_path=payload.poster_path,
        release_year=payload.release_year,
    )
    db.add(season)
    await db.commit()
    await db.refresh(season)
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="season_create",
        entity="season",
        entity_id=str(season.id),
        details=f"series={series_id} n={season.season_number}",
        ip_address=client_ip(request) if request else None,
    )
    return {"id": season.id, "season_number": season.season_number}


@router.delete("/seasons/{season_id}", response_model=Message)
async def admin_delete_season(
    season_id: int,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    season = await db.get(Season, season_id)
    if season is None:
        raise NotFoundError("Mavsum topilmadi", code="season_not_found")
    await db.delete(season)
    await db.commit()
    return Message(message="Mavsum o'chirildi")


@router.post("/seasons/{season_id}/episodes", status_code=201)
async def admin_create_episode(
    season_id: int,
    payload: EpisodeRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> dict:
    if await db.get(Season, season_id) is None:
        raise NotFoundError("Mavsum topilmadi", code="season_not_found")

    existing = (
        await db.execute(
            select(Episode).where(
                Episode.season_id == season_id, Episode.episode_number == payload.episode_number
            )
        )
    ).scalars().first()
    if existing is not None:
        raise ConflictError("Bu qism raqami allaqachon mavjud", code="episode_exists")

    episode = Episode(
        season_id=season_id,
        episode_number=payload.episode_number,
        title=payload.title,
        title_ru=payload.title_ru,
        description=payload.description,
        poster_path=payload.poster_path,
        duration_seconds=payload.duration_seconds,
        is_published=payload.is_published,
    )
    db.add(episode)
    await db.commit()
    await db.refresh(episode)
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="episode_create",
        entity="episode",
        entity_id=str(episode.id),
        details=f"season={season_id} n={episode.episode_number}",
        ip_address=client_ip(request) if request else None,
    )
    return {"id": episode.id, "episode_number": episode.episode_number}


@router.patch("/episodes/{episode_id}", response_model=Message)
async def admin_update_episode(
    episode_id: int,
    payload: EpisodeRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    episode = await db.get(Episode, episode_id)
    if episode is None:
        raise NotFoundError("Qism topilmadi", code="episode_not_found")
    episode.title = payload.title
    episode.title_ru = payload.title_ru
    episode.description = payload.description
    episode.poster_path = payload.poster_path
    episode.duration_seconds = payload.duration_seconds
    episode.is_published = payload.is_published
    await db.commit()
    return Message(message="Qism yangilandi")


@router.delete("/episodes/{episode_id}", response_model=Message)
async def admin_delete_episode(
    episode_id: int,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    episode = await db.get(Episode, episode_id)
    if episode is None:
        raise NotFoundError("Qism topilmadi", code="episode_not_found")
    await db.delete(episode)
    await db.commit()
    return Message(message="Qism o'chirildi")


# ---------------------------------------------------------------------------
# advertisements — unlimited creatives, per-plan targeting
# ---------------------------------------------------------------------------
class AdRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    ad_type: str = Field(default="image", pattern="^(video|image|text|post|external)$")
    media_path: Optional[str] = Field(default=None, max_length=512)
    text: Optional[str] = None
    destination_url: Optional[str] = Field(default=None, max_length=512)
    button_label: str = Field(default="Postni ko'rish", max_length=64)
    duration_seconds: int = Field(default=10, ge=1, le=120)
    target_plan: Optional[str] = Field(default=None, pattern="^(free|basic|pro)?$")
    show_before_content: bool = True
    frequency: int = Field(default=1, ge=1, le=100)
    is_active: bool = True
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None

    @field_validator("destination_url")
    @classmethod
    def _safe_url(cls, value: Optional[str]) -> Optional[str]:
        try:
            return validate_public_url(value)
        except UnsafeUrlError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("target_plan", mode="before")
    @classmethod
    def _blank_plan(cls, value):
        return value or None


def _ad_dict(ad: Advertisement) -> dict:
    return {
        "id": ad.id,
        "title": ad.title,
        "ad_type": ad.ad_type,
        "media_path": ad.media_path,
        "media_url": f"{settings.MEDIA_URL_PREFIX}/{ad.media_path}" if ad.media_path else None,
        "text": ad.text,
        "destination_url": ad.destination_url,
        "button_label": ad.button_label,
        "duration_seconds": ad.duration_seconds,
        "target_plan": ad.target_plan,
        "show_before_content": ad.show_before_content,
        "frequency": ad.frequency,
        "is_active": ad.is_active,
        "starts_at": ad.starts_at.isoformat() if ad.starts_at else None,
        "ends_at": ad.ends_at.isoformat() if ad.ends_at else None,
        "views_count": ad.views_count,
        "clicks_count": ad.clicks_count,
        "created_at": ad.created_at.isoformat() if ad.created_at else None,
    }


@router.get("/advertisements", response_model=Paginated[dict])
async def admin_list_ads(
    active_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=20, ge=1, le=100),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    stmt = select(Advertisement)
    count_stmt = select(func.count(Advertisement.id))
    if active_only:
        stmt = stmt.where(Advertisement.is_active.is_(True))
        count_stmt = count_stmt.where(Advertisement.is_active.is_(True))

    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(
            stmt.order_by(Advertisement.id.desc()).limit(page_size).offset((page - 1) * page_size)
        )
    ).scalars().all()
    return Paginated.build([_ad_dict(ad) for ad in rows], total, page, page_size)


@router.post("/advertisements", status_code=201)
async def admin_create_ad(
    payload: AdRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> dict:
    ad = Advertisement(
        title=payload.title.strip(),
        ad_type=payload.ad_type,
        media_path=payload.media_path,
        text=payload.text,
        destination_url=payload.destination_url,
        button_label=payload.button_label,
        duration_seconds=payload.duration_seconds,
        target_plan=payload.target_plan,
        show_before_content=payload.show_before_content,
        frequency=payload.frequency,
        is_active=payload.is_active,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
        created_by_admin_id=admin.id,
    )
    db.add(ad)
    await db.commit()
    await db.refresh(ad)

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="ad_create",
        entity="advertisement",
        entity_id=str(ad.id),
        details=f"{ad.ad_type} plan={ad.target_plan or 'all'}",
        ip_address=client_ip(request) if request else None,
    )
    return _ad_dict(ad)


@router.patch("/advertisements/{ad_id}")
async def admin_update_ad(
    ad_id: int,
    payload: AdRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> dict:
    ad = await db.get(Advertisement, ad_id)
    if ad is None:
        raise NotFoundError("Reklama topilmadi", code="ad_not_found")

    ad.title = payload.title.strip()
    ad.ad_type = payload.ad_type
    ad.media_path = payload.media_path
    ad.text = payload.text
    ad.destination_url = payload.destination_url
    ad.button_label = payload.button_label
    ad.duration_seconds = payload.duration_seconds
    ad.target_plan = payload.target_plan
    ad.show_before_content = payload.show_before_content
    ad.frequency = payload.frequency
    ad.is_active = payload.is_active
    ad.starts_at = payload.starts_at
    ad.ends_at = payload.ends_at
    await db.commit()
    await db.refresh(ad)

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="ad_update",
        entity="advertisement",
        entity_id=str(ad.id),
        details=ad.title,
        ip_address=client_ip(request) if request else None,
    )
    return _ad_dict(ad)


@router.post("/advertisements/{ad_id}/toggle", response_model=Message)
async def admin_toggle_ad(
    ad_id: int,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    ad = await db.get(Advertisement, ad_id)
    if ad is None:
        raise NotFoundError("Reklama topilmadi", code="ad_not_found")
    ad.is_active = not ad.is_active
    await db.commit()
    state = "yoqildi" if ad.is_active else "o'chirildi"
    return Message(message=f"Reklama {state}")


@router.delete("/advertisements/{ad_id}", response_model=Message)
async def admin_delete_ad(
    ad_id: int,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> Message:
    ad = await db.get(Advertisement, ad_id)
    if ad is None:
        raise NotFoundError("Reklama topilmadi", code="ad_not_found")
    title = ad.title
    await db.delete(ad)
    await db.commit()
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="ad_delete",
        entity="advertisement",
        entity_id=str(ad_id),
        details=title,
        ip_address=client_ip(request) if request else None,
    )
    return Message(message="Reklama o'chirildi")


# ---------------------------------------------------------------------------
# genres / mandatory channels
# ---------------------------------------------------------------------------
class GenreRequest(BaseModel):
    slug: str = Field(min_length=2, max_length=64, pattern="^[a-z0-9-]+$")
    name_uz: str = Field(min_length=1, max_length=80)
    name_ru: str = Field(min_length=1, max_length=80)


class ChannelRequest(BaseModel):
    chat_id: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=1, max_length=160)
    invite_link: Optional[str] = Field(default=None, max_length=512)
    for_plan: str = Field(default="free", pattern="^(free|basic|pro)$")
    is_active: bool = True


@router.post("/genres", status_code=201)
async def admin_create_genre(
    payload: GenreRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if (await db.execute(select(Genre).where(Genre.slug == payload.slug))).scalars().first():
        raise ConflictError("Bu janr mavjud", code="genre_exists")
    genre = Genre(slug=payload.slug, name_uz=payload.name_uz, name_ru=payload.name_ru)
    db.add(genre)
    await db.commit()
    await db.refresh(genre)
    return {"id": genre.id, "slug": genre.slug}


@router.get("/channels", response_model=List[dict])
async def admin_list_channels(
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> List[dict]:
    rows = (
        await db.execute(select(MandatoryChannel).order_by(MandatoryChannel.id.asc()))
    ).scalars().all()
    return [
        {
            "id": c.id,
            "chat_id": c.chat_id,
            "title": c.title,
            "invite_link": c.invite_link,
            "for_plan": c.for_plan,
            "is_active": c.is_active,
        }
        for c in rows
    ]


@router.post("/channels", status_code=201)
async def admin_create_channel(
    payload: ChannelRequest,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    existing = (
        await db.execute(
            select(MandatoryChannel).where(MandatoryChannel.chat_id == payload.chat_id)
        )
    ).scalars().first()
    if existing is not None:
        raise ConflictError("Bu kanal qo'shilgan", code="channel_exists")
    channel = MandatoryChannel(
        chat_id=payload.chat_id.strip(),
        title=payload.title.strip(),
        invite_link=payload.invite_link,
        for_plan=payload.for_plan,
        is_active=payload.is_active,
    )
    db.add(channel)
    await db.commit()
    await db.refresh(channel)
    return {"id": channel.id, "chat_id": channel.chat_id}


@router.delete("/channels/{channel_id}", response_model=Message)
async def admin_delete_channel(
    channel_id: int,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    channel = await db.get(MandatoryChannel, channel_id)
    if channel is None:
        raise NotFoundError("Kanal topilmadi", code="channel_not_found")
    await db.delete(channel)
    await db.commit()
    return Message(message="Kanal o'chirildi")







