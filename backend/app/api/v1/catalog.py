"""Public catalogue endpoints (read-only metadata, no user data)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_optional_user
from app.core.errors import NotFoundError
from app.db.session import get_db
from app.models import Episode, Favorite, Movie, MoviePerson, Person, Rating, Season, Series, User, WatchHistory, VideoFile
from app.schemas.catalog import (
    EpisodeOut,
    GenreOut,
    HomeResponse,
    HomeSection,
    MovieCard,
    MovieDetail,
    PersonOut,
    SeasonOut,
    SeriesCard,
    SeriesDetail,
    VideoFileOut,
)
from app.schemas.common import Paginated
from app.services import catalog_service, stream_service, video_service
from app.services.subscription_service import resolve_access

router = APIRouter(prefix="/catalog", tags=["Catalog"])


async def movie_cast(db: AsyncSession, movie_id: int):
    stmt = (
        select(MoviePerson, Person)
        .join(Person, Person.id == MoviePerson.person_id)
        .where(MoviePerson.movie_id == movie_id)
        .order_by(MoviePerson.order_index.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        PersonOut(
            id=person.id,
            full_name=person.full_name,
            photo_path=person.photo_path,
            role=link.role,
            character_name=link.character_name,
        )
        for link, person in rows
    ]


@router.get("/home", response_model=HomeResponse)
async def home(
    user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> HomeResponse:
    """Home payload: hero, latest, popular, top rated, premium, continue watching."""
    access = await resolve_access(db, user)

    featured, _ = await catalog_service.list_movies(db, featured_only=True, limit=5)
    latest, _ = await catalog_service.list_movies(db, limit=12, sort="newest")
    popular, _ = await catalog_service.list_movies(db, limit=12, sort="views")
    top_rated, _ = await catalog_service.list_movies(db, limit=12, sort="rating")
    premium, _ = await catalog_service.list_movies(db, access_level="pro", limit=12)
    latest_series, _ = await catalog_service.list_series(db, limit=12)
    genres = await catalog_service.list_genres(db)

    sections = [
        HomeSection(
            key="latest",
            title="Yangi kinolar",
            items=[catalog_service.movie_card(m, access) for m in latest],
        ),
        HomeSection(
            key="popular",
            title="Mashhur kinolar",
            items=[catalog_service.movie_card(m, access) for m in popular],
        ),
        HomeSection(
            key="top_rated",
            title="Eng yuqori baho",
            items=[catalog_service.movie_card(m, access) for m in top_rated],
        ),
        HomeSection(
            key="premium",
            title="Premium kontent",
            items=[catalog_service.movie_card(m, access) for m in premium],
        ),
    ]

    return HomeResponse(
        hero=[catalog_service.movie_card(m, access) for m in featured],
        featured_series=[catalog_service.series_card(s, access) for s in latest_series[:5]],
        sections=sections,
        continue_watching=await catalog_service.continue_watching(db, user.id) if user else [],
        genres=[GenreOut.model_validate(g) for g in genres],
    )


@router.get("/movies", response_model=Paginated[MovieCard])
async def list_movies(
    q: Optional[str] = Query(default=None, max_length=120),
    genre: Optional[str] = None,
    year: Optional[int] = Query(default=None, ge=1900, le=2100),
    country: Optional[str] = None,
    access_level: Optional[str] = Query(default=None, pattern="^(free|basic|pro)$"),
    sort: str = Query(default="newest", pattern="^(newest|oldest|rating|views|title)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=60),
    user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[MovieCard]:
    """Browse the movie catalogue with filters, sorting and pagination."""
    access = await resolve_access(db, user)
    rows, total = await catalog_service.list_movies(
        db,
        q=q,
        genre=genre,
        year=year,
        country=country,
        access_level=access_level,
        sort=sort,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return Paginated.build(
        [MovieCard(**catalog_service.movie_card(m, access)) for m in rows],
        total,
        page,
        page_size,
    )


@router.get("/movies/{slug}", response_model=MovieDetail)
async def movie_detail(
    slug: str,
    user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> MovieDetail:
    access = await resolve_access(db, user)
    stmt = (
        select(Movie)
        .where(Movie.slug == slug)
        .options(selectinload(Movie.genres), selectinload(Movie.video_files))
    )
    movie = (await db.execute(stmt)).scalars().first()
    if movie is None:
        raise NotFoundError("Kino topilmadi", code="movie_not_found")

    payload = catalog_service.movie_card(movie, access)
    level = catalog_service.level_value(movie.access_level)
    allowed = access.can_watch_access_level(level)

    progress = None
    is_favorite = False
    my_rating = None
    if user:
        hist = (
            await db.execute(
                select(WatchHistory).where(
                    WatchHistory.user_id == user.id, WatchHistory.movie_id == movie.id
                )
            )
        ).scalars().first()
        progress = hist.position_seconds if hist else None
        is_favorite = bool(
            (
                await db.execute(
                    select(Favorite.id).where(
                        Favorite.user_id == user.id, Favorite.movie_id == movie.id
                    )
                )
            ).first()
        )
        rating = (
            await db.execute(
                select(Rating).where(Rating.user_id == user.id, Rating.movie_id == movie.id)
            )
        ).scalars().first()
        my_rating = rating.score if rating else None

    return MovieDetail(
        **payload,
        description=movie.description,
        description_ru=movie.description_ru,
        original_title=movie.original_title,
        trailer_url=movie.trailer_url,
        country=movie.country,
        language=movie.language,
        age_rating=movie.age_rating,
        cast=await movie_cast(db, movie.id),
        video_files=[
            VideoFileOut.model_validate(v) for v in movie.video_files if v.status.value == "ready"
        ],
        subtitles=await stream_service.get_subtitles(db, movie_id=movie.id),
        is_favorite=is_favorite,
        my_rating=my_rating,
        watch_progress=progress,
        access_denied_reason=None if allowed else "Bu kontent uchun tarifni yangilang",
    )


@router.get("/series", response_model=Paginated[SeriesCard])
async def list_series(
    q: Optional[str] = Query(default=None, max_length=120),
    genre: Optional[str] = None,
    year: Optional[int] = Query(default=None, ge=1900, le=2100),
    country: Optional[str] = None,
    sort: str = Query(default="newest", pattern="^(newest|oldest|rating|views|title)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=60),
    user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[SeriesCard]:
    access = await resolve_access(db, user)
    rows, total = await catalog_service.list_series(
        db,
        q=q,
        genre=genre,
        year=year,
        country=country,
        sort=sort,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return Paginated.build(
        [SeriesCard(**catalog_service.series_card(s, access)) for s in rows], total, page, page_size
    )


@router.get("/series/{slug}", response_model=SeriesDetail)
async def series_detail(
    slug: str,
    user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> SeriesDetail:
    """Series with seasons/episodes for the player page."""
    access = await resolve_access(db, user)
    stmt = (
        select(Series)
        .where(Series.slug == slug)
        .options(
            selectinload(Series.genres),
            selectinload(Series.seasons).selectinload(Season.episodes).selectinload(Episode.video_files),
        )
    )
    series = (await db.execute(stmt)).scalars().first()
    if series is None:
        raise NotFoundError("Serial topilmadi", code="series_not_found")

    payload = catalog_service.series_card(series, access)
    level = catalog_service.level_value(series.access_level)
    allowed = access.can_watch_access_level(level)

    progress_map = {}
    is_favorite = False
    if user:
        hist_rows = (
            await db.execute(select(WatchHistory).where(WatchHistory.user_id == user.id, WatchHistory.series_id == series.id))
        ).scalars().all()
        progress_map = {h.episode_id: h.position_seconds for h in hist_rows if h.episode_id}
        is_favorite = bool(
            (
                await db.execute(
                    select(Favorite.id).where(Favorite.user_id == user.id, Favorite.series_id == series.id)
                )
            ).first()
        )

    seasons = []
    for season in series.seasons:
        episodes = []
        for episode in season.episodes:
            if not episode.is_published:
                continue
            episodes.append(
                EpisodeOut(
                    id=episode.id,
                    episode_number=episode.episode_number,
                    title=episode.title,
                    title_ru=episode.title_ru,
                    description=episode.description,
                    poster_path=video_service.media_url(episode.poster_path),
                    duration_seconds=episode.duration_seconds,
                    air_date=episode.air_date,
                    video_files=[
                        VideoFileOut.model_validate(v)
                        for v in episode.video_files
                        if v.status.value == "ready"
                    ],
                    watch_progress=progress_map.get(episode.id),
                )
            )
        seasons.append(
            SeasonOut(
                id=season.id,
                season_number=season.season_number,
                title=season.title,
                description=season.description,
                poster_path=video_service.media_url(season.poster_path),
                episodes=episodes,
            )
        )

    return SeriesDetail(
        **payload,
        description=series.description,
        description_ru=series.description_ru,
        trailer_url=series.trailer_url,
        country=series.country,
        age_rating=series.age_rating,
        imdb_rating=series.imdb_rating,
        seasons=seasons,
        cast=[],
        is_favorite=is_favorite,
        access_denied_reason=None if allowed else "Bu kontent uchun tarifni yangilang",
    )


@router.get("/search", response_model=Paginated[MovieCard])
async def search(
    q: Optional[str] = Query(default=None, max_length=120),
    kind: str = Query(default="movie", pattern="^(movie|series)$"),
    genre: Optional[str] = None,
    year: Optional[int] = Query(default=None, ge=1900, le=2100),
    country: Optional[str] = None,
    sort: str = Query(default="newest", pattern="^(newest|oldest|rating|views|title)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=60),
    user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated:
    """Search by title, genre, year, country with sorting and pagination."""
    access = await resolve_access(db, user)
    if kind == "series":
        rows, total = await catalog_service.list_series(
            db, q=q, genre=genre, year=year, country=country, sort=sort,
            limit=page_size, offset=(page - 1) * page_size,
        )
        return Paginated.build(
            [SeriesCard(**catalog_service.series_card(s, access)) for s in rows], total, page, page_size
        )
    rows, total = await catalog_service.list_movies(
        db, q=q, genre=genre, year=year, country=country, sort=sort,
        limit=page_size, offset=(page - 1) * page_size,
    )
    return Paginated.build(
        [MovieCard(**catalog_service.movie_card(m, access)) for m in rows], total, page, page_size
    )


@router.get("/genres", response_model=list[GenreOut])
async def list_genres(db: AsyncSession = Depends(get_db)):
    genres = await catalog_service.list_genres(db)
    return [GenreOut.model_validate(g) for g in genres]

