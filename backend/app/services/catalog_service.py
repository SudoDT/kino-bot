"""Catalogue queries: payload serialisation, lists, search and filters."""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import AccessLevel, ContentStatus, Episode, Genre, Movie, Season, Series, WatchHistory
from app.services import video_service
from app.services.subscription_service import AccessInfo

PUBLISHED = ContentStatus.PUBLISHED


def genre_payload(genres: Sequence[Genre]) -> List[dict]:
    return [
        {"id": g.id, "slug": g.slug, "name_uz": g.name_uz, "name_ru": g.name_ru} for g in genres or []
    ]


def level_value(value) -> str:
    return getattr(value, "value", str(value))


def movie_card(movie: Movie, access: Optional[AccessInfo] = None, *, include_genres: bool = True) -> dict:
    locked = bool(access is not None and not access.can_watch_access_level(level_value(movie.access_level)))
    return {
        "id": movie.id,
        "slug": movie.slug,
        "title": movie.title,
        "title_ru": movie.title_ru,
        "poster_path": video_service.media_url(movie.poster_path),
        "backdrop_path": video_service.media_url(movie.backdrop_path),
        "release_year": movie.release_year,
        "access_level": level_value(movie.access_level),
        "is_premium": movie.is_premium,
        "imdb_rating": movie.imdb_rating,
        "average_rating": movie.average_rating,
        "views_count": movie.views_count,
        "duration_seconds": movie.duration_seconds,
        "genres": genre_payload(movie.genres) if include_genres else [],
        "locked": locked,
    }


def series_card(series: Series, access: Optional[AccessInfo] = None) -> dict:
    seasons = series.seasons or []
    episodes_count = sum(len(s.episodes or []) for s in seasons)
    locked = bool(access is not None and not access.can_watch_access_level(level_value(series.access_level)))
    return {
        "id": series.id,
        "slug": series.slug,
        "title": series.title,
        "title_ru": series.title_ru,
        "poster_path": video_service.media_url(series.poster_path),
        "backdrop_path": video_service.media_url(series.backdrop_path),
        "release_year": series.release_year,
        "access_level": level_value(series.access_level),
        "seasons_count": len(seasons),
        "episodes_count": episodes_count,
        "views_count": series.views_count,
        "genres": genre_payload(series.genres),
        "locked": locked,
    }


def published_movies() -> Select:
    return select(Movie).where(Movie.status == PUBLISHED).options(selectinload(Movie.genres))


def published_series() -> Select:
    return (
        select(Series)
        .where(Series.status == PUBLISHED)
        .options(
            selectinload(Series.genres),
            selectinload(Series.seasons).selectinload(Season.episodes),
        )
    )


async def list_movies(
    db: AsyncSession,
    *,
    q: Optional[str] = None,
    genre: Optional[str] = None,
    year: Optional[int] = None,
    country: Optional[str] = None,
    access_level: Optional[str] = None,
    sort: str = "newest",
    limit: int = 20,
    offset: int = 0,
    featured_only: bool = False,
) -> Tuple[List[Movie], int]:
    stmt = published_movies()
    if q:
        pattern = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Movie.title).like(pattern),
                func.lower(func.coalesce(Movie.title_ru, "")).like(pattern),
                func.lower(func.coalesce(Movie.original_title, "")).like(pattern),
            )
        )
    if genre:
        stmt = stmt.join(Movie.genres).where(Genre.slug == genre)
    if year:
        stmt = stmt.where(Movie.release_year == year)
    if country:
        stmt = stmt.where(func.lower(Movie.country) == country.lower())
    if access_level:
        stmt = stmt.where(Movie.access_level == AccessLevel(access_level.lower()))
    if featured_only:
        stmt = stmt.where(Movie.is_featured.is_(True))

    total = await count_rows(db, stmt)
    ordered = stmt.order_by(ORDER_MOVIES.get(sort, ORDER_MOVIES["newest"])).limit(limit).offset(offset)
    rows = (await db.execute(ordered)).scalars().unique().all()
    return list(rows), total


async def list_series(
    db: AsyncSession,
    *,
    q: Optional[str] = None,
    genre: Optional[str] = None,
    year: Optional[int] = None,
    country: Optional[str] = None,
    sort: str = "newest",
    limit: int = 20,
    offset: int = 0,
    featured_only: bool = False,
) -> Tuple[List[Series], int]:
    stmt = published_series()
    if q:
        pattern = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Series.title).like(pattern),
                func.lower(func.coalesce(Series.title_ru, "")).like(pattern),
            )
        )
    if genre:
        stmt = stmt.join(Series.genres).where(Genre.slug == genre)
    if year:
        stmt = stmt.where(Series.release_year == year)
    if country:
        stmt = stmt.where(func.lower(Series.country) == country.lower())
    if featured_only:
        stmt = stmt.where(Series.is_featured.is_(True))

    total = await count_rows(db, stmt)
    ordered = stmt.order_by(ORDER_SERIES.get(sort, ORDER_SERIES["newest"])).limit(limit).offset(offset)
    rows = (await db.execute(ordered)).scalars().unique().all()
    return list(rows), total


async def list_genres(db: AsyncSession) -> List[Genre]:
    stmt = select(Genre).where(Genre.is_active.is_(True)).order_by(Genre.name_uz.asc())
    return list((await db.execute(stmt)).scalars().all())


async def continue_watching(db: AsyncSession, user_id: int, limit: int = 10) -> List[dict]:
    stmt = (
        select(WatchHistory)
        .where(WatchHistory.user_id == user_id, WatchHistory.is_completed.is_(False))
        .order_by(WatchHistory.last_watched_at.desc().nullslast(), WatchHistory.id.desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()
    items: List[dict] = []
    for row in rows:
        if row.movie_id:
            movie = await db.get(Movie, row.movie_id)
            if movie is None:
                continue
            items.append(
                {
                    "kind": "movie",
                    "movie_id": movie.id,
                    "episode_id": None,
                    "title": movie.title,
                    "poster_path": video_service.media_url(movie.poster_path),
                    "position_seconds": row.position_seconds,
                    "duration_seconds": row.duration_seconds,
                    "progress": row.progress_percent,
                }
            )
        elif row.episode_id:
            episode = await db.get(Episode, row.episode_id)
            if episode is None:
                continue
            season = await db.get(Season, episode.season_id)
            series = await db.get(Series, season.series_id) if season else None
            items.append(
                {
                    "kind": "episode",
                    "movie_id": None,
                    "series_id": series.id if series else None,
                    "episode_id": episode.id,
                    "title": f"{series.title if series else 'Serial'} · {episode.episode_number}-qism",
                    "poster_path": video_service.media_url(
                        episode.poster_path or (series.poster_path if series else None)
                    ),
                    "position_seconds": row.position_seconds,
                    "duration_seconds": row.duration_seconds,
                    "progress": row.progress_percent,
                }
            )
    return items



ORDER_MOVIES = {
    "newest": Movie.created_at.desc(),
    "oldest": Movie.created_at.asc(),
    "rating": Movie.rating_sum.desc(),
    "views": Movie.views_count.desc(),
    "title": Movie.title.asc(),
}

ORDER_SERIES = {
    "newest": Series.created_at.desc(),
    "oldest": Series.created_at.asc(),
    "rating": Series.imdb_rating.desc().nullslast(),
    "views": Series.views_count.desc(),
    "title": Series.title.asc(),
}


async def count_rows(db: AsyncSession, stmt: Select) -> int:
    total = await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))
    return int(total.scalar() or 0)
