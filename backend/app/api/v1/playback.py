"""Playback endpoints: signed stream tokens, progress, favorites, ratings, comments."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_session, get_current_user
from app.core.errors import NotFoundError
from app.db.base import utcnow
from app.db.session import get_db
from app.models import (
    Comment,
    Episode,
    Favorite,
    Movie,
    Rating,
    Review,
    Series,
    User,
    UserSession,
    WatchHistory,
)
from app.schemas.catalog import StreamTokenOut
from app.schemas.common import Message, Paginated
from app.services import stream_service
from app.services.subscription_service import resolve_access

router = APIRouter(tags=["Playback"])


class ProgressPayload(BaseModel):
    position_seconds: int = Field(ge=0)
    duration_seconds: Optional[int] = Field(default=None, ge=0)
    quality: Optional[str] = Field(default=None, max_length=10)


class RatingPayload(BaseModel):
    score: int = Field(ge=1, le=10)


class CommentPayload(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    movie_id: Optional[int] = None
    episode_id: Optional[int] = None
    parent_id: Optional[int] = None


@router.post("/movies/{movie_id}/stream", response_model=StreamTokenOut)
async def movie_stream(
    movie_id: int,
    user: User = Depends(get_current_user),
    session: UserSession = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
) -> StreamTokenOut:
    """Validate subscription + access level, then mint a short-lived HLS token."""
    access = await resolve_access(db, user)
    movie = await stream_service.get_movie_or_404(db, movie_id)
    data = await stream_service.issue_stream_token(
        db, user, access, movie=movie, session_key=session.session_key
    )
    return StreamTokenOut(
        token=data["token"],
        expires_in=data["expires_in"],
        hls_url=None,  # built by the frontend from /media/... + ?token=...
        subtitles=data["subtitles"],
        qualities=data["qualities"],
        ad=data["ad"],
    )


@router.post("/episodes/{episode_id}/stream", response_model=StreamTokenOut)
async def episode_stream(
    episode_id: int,
    user: User = Depends(get_current_user),
    session: UserSession = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
) -> StreamTokenOut:
    access = await resolve_access(db, user)
    episode = await stream_service.get_episode_or_404(db, episode_id)
    data = await stream_service.issue_stream_token(
        db, user, access, episode=episode, session_key=session.session_key
    )
    return StreamTokenOut(
        token=data["token"],
        expires_in=data["expires_in"],
        hls_url=None,
        subtitles=data["subtitles"],
        qualities=data["qualities"],
        ad=data["ad"],
    )


@router.get("/stream/manifest")
async def stream_manifest(
    token: str = Query(min_length=10),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Resolve the master playlist path for a stream token (called by the player)."""
    from app.core.errors import ForbiddenError
    from app.core.security import decode_stream_token

    try:
        claims = decode_stream_token(token)
    except Exception:
        raise ForbiddenError("Stream token yaroqsiz yoki muddati tugagan", code="invalid_stream_token")

    movie_id = claims.get("mid")
    episode_id = claims.get("eid")
    if not movie_id and not episode_id:
        raise ForbiddenError("Token kontentga bog'lanmagan", code="invalid_stream_token")

    kind = "movies" if movie_id else "episodes"
    content_id = movie_id or episode_id
    from app.services.video_service import QUALITY_ORDER, media_url

    user_id = int(claims.get("sub") or 0)
    user = await db.get(User, user_id) if user_id else None
    access = await resolve_access(db, user)
    qualities = await stream_service.available_qualities(
        db, movie_id=movie_id, episode_id=episode_id
    )
    allowed = [q for q in QUALITY_ORDER if q in qualities and q in access.allowed_qualities]
    if not allowed:
        raise ForbiddenError("Sifat mavjud emas", code="quality_not_allowed")

    return {
        "master": media_url(f"hls/{kind}/{content_id}/master.m3u8"),
        "qualities": allowed,
        "expires_at": claims.get("exp"),
    }


@router.get("/stream/verify")
async def verify_stream_access(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Nginx `auth_request` target: authorises HLS access via a signed token.

    The frontend receives a short-lived token from /movies/{id}/stream and appends
    it as `?token=...`; nginx forwards the original URI here before serving a file.
    """
    from app.core.errors import ForbiddenError
    from app.core.security import decode_stream_token

    original_uri = request.headers.get("x-original-uri") or str(request.url)
    token = request.query_params.get("token")
    if not token:
        raise ForbiddenError("Stream token yo'q", code="stream_token_missing")

    try:
        claims = decode_stream_token(token)
    except Exception:
        raise ForbiddenError("Stream token yaroqsiz", code="invalid_stream_token")

    # Exact segment comparison (a substring check could be bypassed with "../").
    movie_id = claims.get("mid")
    episode_id = claims.get("eid")
    if not movie_id and not episode_id:
        raise ForbiddenError("Token kontentga bog'lanmagan", code="invalid_stream_token")

    expected = ["hls", "movies" if movie_id else "episodes", str(movie_id or episode_id)]
    path_segments = [s for s in original_uri.split("?")[0].strip("/").split("/") if s]
    # original_uri looks like /media/hls/movies/12/master.m3u8
    if path_segments[:1] == ["media"]:
        path_segments = path_segments[1:]
    if path_segments[: len(expected)] != expected:
        raise ForbiddenError("Token boshqa kontentga tegishli", code="stream_token_mismatch")

    # Re-check the live plan so an expired subscription cannot keep streaming.
    user_id = int(claims.get("sub") or 0)
    user = await db.get(User, user_id) if user_id else None
    access = await resolve_access(db, user)
    if movie_id:
        movie = await db.get(Movie, movie_id)
        if movie is None:
            raise ForbiddenError("Kontent topilmadi", code="content_not_found")
        level = str(getattr(movie.access_level, "value", movie.access_level))
    else:
        episode = await db.get(Episode, episode_id)
        if episode is None:
            raise ForbiddenError("Qism topilmadi", code="content_not_found")
        series, _season = await stream_service.resolve_episode_access(db, episode)
        level = str(getattr(series.access_level, "value", series.access_level))

    if level != "free" and not access.can_watch_access_level(level):
        raise ForbiddenError("Obuna talab qilinadi", code="subscription_required")

    response = Response(status_code=204)
    response.headers["X-Stream-User"] = str(user_id)
    return response


@router.post("/progress", response_model=Message)
async def save_progress(
    payload: ProgressPayload,
    movie_id: Optional[int] = None,
    episode_id: Optional[int] = None,
    series_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Persist watch progress. Targets are validated so garbage ids cannot 500 or
    inflate the content view counters."""
    from app.core.errors import ValidationError

    if not any((movie_id, episode_id, series_id)):
        raise ValidationError("Kontent ko'rsatilmadi", code="target_required")
    if movie_id and episode_id:
        raise ValidationError("Bir vaqtda kino va qism bo'lmaydi", code="invalid_target")

    if movie_id and await db.get(Movie, movie_id) is None:
        raise ValidationError("Kino topilmadi", code="movie_not_found")
    if episode_id and await db.get(Episode, episode_id) is None:
        raise ValidationError("Qism topilmadi", code="episode_not_found")
    if series_id and await db.get(Series, series_id) is None:
        raise ValidationError("Serial topilmadi", code="series_not_found")

    await stream_service.save_progress(
        db,
        user,
        position_seconds=payload.position_seconds,
        duration_seconds=payload.duration_seconds,
        quality=payload.quality,
        movie_id=movie_id,
        episode_id=episode_id,
        series_id=series_id,
    )
    return Message(message="Saqlandi")


# ---------------------------------------------------------------------------
# favorites
# ---------------------------------------------------------------------------
@router.get("/favorites")
async def list_favorites(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> dict:
    from app.services import catalog_service

    rows = (
        await db.execute(select(Favorite).where(Favorite.user_id == user.id).order_by(Favorite.id.desc()))
    ).scalars().all()
    access = await resolve_access(db, user)
    movies, series_items = [], []
    for row in rows:
        if row.movie_id:
            movie = await db.get(Movie, row.movie_id)
            if movie:
                movies.append(catalog_service.movie_card(movie, access))
        elif row.series_id:
            series = await db.get(Series, row.series_id)
            if series:
                series_items.append(catalog_service.series_card(series, access))
    return {"movies": movies, "series": series_items, "total": len(rows)}


@router.post("/favorites/toggle", response_model=Message)
async def toggle_favorite(
    movie_id: Optional[int] = None,
    series_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Add/remove a favorite. Ownership comes from the token, never the body."""
    if not movie_id and not series_id:
        raise NotFoundError("Kino yoki serial ko'rsatilmadi", code="target_required")

    stmt = select(Favorite).where(
        Favorite.user_id == user.id,
        Favorite.movie_id == movie_id,
        Favorite.series_id == series_id,
    )
    existing = (await db.execute(stmt)).scalars().first()
    if existing:
        await db.delete(existing)
        await db.commit()
        return Message(message="Sevimlilardan olib tashlandi")
    db.add(Favorite(user_id=user.id, movie_id=movie_id, series_id=series_id))
    await db.commit()
    return Message(message="Sevimlilarga qo'shildi")


# ---------------------------------------------------------------------------
# ratings
# ---------------------------------------------------------------------------
@router.post("/ratings", response_model=Message)
async def rate_content(
    payload: RatingPayload,
    movie_id: Optional[int] = None,
    series_id: Optional[int] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    stmt = select(Rating).where(
        Rating.user_id == user.id, Rating.movie_id == movie_id, Rating.series_id == series_id
    )
    existing = (await db.execute(stmt)).scalars().first()
    if existing:
        existing.score = payload.score
    else:
        db.add(Rating(user_id=user.id, movie_id=movie_id, series_id=series_id, score=payload.score))

    if movie_id:
        movie = await db.get(Movie, movie_id)
        if movie:
            rows = (
                await db.execute(select(Rating.score).where(Rating.movie_id == movie_id))
            ).scalars().all()
            scores = list(rows) + ([payload.score] if not existing else [])
            movie.rating_count = len(set(scores)) if scores else 0
            movie.rating_sum = sum(scores) if scores else 0
    await db.commit()
    return Message(message="Baho saqlandi")


# ---------------------------------------------------------------------------
# comments
# ---------------------------------------------------------------------------
@router.get("/comments", response_model=Paginated[dict])
async def list_comments(
    movie_id: Optional[int] = None,
    episode_id: Optional[int] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    from sqlalchemy import func

    stmt = select(Comment).where(Comment.is_hidden.is_(False))
    count_stmt = select(func.count(Comment.id)).where(Comment.is_hidden.is_(False))
    if movie_id:
        stmt = stmt.where(Comment.movie_id == movie_id)
        count_stmt = count_stmt.where(Comment.movie_id == movie_id)
    if episode_id:
        stmt = stmt.where(Comment.episode_id == episode_id)
        count_stmt = count_stmt.where(Comment.episode_id == episode_id)

    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(
            stmt.order_by(Comment.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()

    items = []
    for row in rows:
        author = await db.get(User, row.user_id)
        items.append(
            {
                "id": row.id,
                "text": row.text,
                "author": author.display_name if author else "Foydalanuvchi",
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "parent_id": row.parent_id,
            }
        )
    return Paginated.build(items, total, page, page_size)


@router.post("/comments", response_model=Message)
async def add_comment(
    payload: CommentPayload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Comments are public content but authoring requires a verified session."""
    db.add(
        Comment(
            user_id=user.id,
            movie_id=payload.movie_id,
            episode_id=payload.episode_id,
            parent_id=payload.parent_id,
            text=payload.text.strip(),
        )
    )
    await db.commit()
    return Message(message="Izoh qo'shildi")

