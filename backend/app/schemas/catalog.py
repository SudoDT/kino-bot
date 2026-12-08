"""Catalogue schemas: genres, movies, series, seasons, episodes, video renditions."""
from __future__ import annotations

from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class GenreOut(ORMModel):
    id: int
    slug: str
    name_uz: str
    name_ru: str


class PersonOut(ORMModel):
    id: int
    full_name: str
    photo_path: Optional[str] = None
    role: Optional[str] = None
    character_name: Optional[str] = None


class VideoFileOut(ORMModel):
    id: int
    quality: str
    height: Optional[int] = None
    status: str
    duration_seconds: Optional[int] = None
    size_bytes: Optional[int] = None


class SubtitleOut(ORMModel):
    id: int
    language: str
    label: str
    is_default: bool = False
    url: Optional[str] = None


class MovieCard(ORMModel):
    """Lightweight payload for grids / sliders."""

    id: int
    slug: str
    title: str
    title_ru: Optional[str] = None
    poster_path: Optional[str] = None
    backdrop_path: Optional[str] = None
    release_year: Optional[int] = None
    access_level: str
    is_premium: bool = False
    imdb_rating: Optional[float] = None
    average_rating: float = 0.0
    views_count: int = 0
    duration_seconds: Optional[int] = None
    genres: List[GenreOut] = Field(default_factory=list)
    locked: bool = False


class SeriesCard(ORMModel):
    id: int
    slug: str
    title: str
    title_ru: Optional[str] = None
    poster_path: Optional[str] = None
    backdrop_path: Optional[str] = None
    release_year: Optional[int] = None
    access_level: str
    seasons_count: int = 0
    episodes_count: int = 0
    views_count: int = 0
    genres: List[GenreOut] = Field(default_factory=list)
    locked: bool = False


class MovieDetail(MovieCard):
    description: Optional[str] = None
    description_ru: Optional[str] = None
    original_title: Optional[str] = None
    trailer_url: Optional[str] = None
    country: Optional[str] = None
    language: Optional[str] = None
    age_rating: Optional[str] = None
    cast: List[PersonOut] = Field(default_factory=list)
    video_files: List[VideoFileOut] = Field(default_factory=list)
    subtitles: List[SubtitleOut] = Field(default_factory=list)
    is_favorite: bool = False
    my_rating: Optional[int] = None
    watch_progress: Optional[int] = None
    access_denied_reason: Optional[str] = None


class EpisodeOut(ORMModel):
    id: int
    episode_number: int
    title: Optional[str] = None
    title_ru: Optional[str] = None
    description: Optional[str] = None
    poster_path: Optional[str] = None
    duration_seconds: Optional[int] = None
    air_date: Optional[date] = None
    video_files: List[VideoFileOut] = Field(default_factory=list)
    watch_progress: Optional[int] = None


class SeasonOut(ORMModel):
    id: int
    season_number: int
    title: Optional[str] = None
    description: Optional[str] = None
    poster_path: Optional[str] = None
    episodes: List[EpisodeOut] = Field(default_factory=list)


class SeriesDetail(SeriesCard):
    description: Optional[str] = None
    description_ru: Optional[str] = None
    trailer_url: Optional[str] = None
    country: Optional[str] = None
    age_rating: Optional[str] = None
    imdb_rating: Optional[float] = None
    seasons: List[SeasonOut] = Field(default_factory=list)
    cast: List[PersonOut] = Field(default_factory=list)
    is_favorite: bool = False
    access_denied_reason: Optional[str] = None


class HomeSection(BaseModel):
    key: str
    title: str
    items: List[MovieCard] = Field(default_factory=list)


class HomeResponse(BaseModel):
    hero: List[MovieCard] = Field(default_factory=list)
    featured_series: List[SeriesCard] = Field(default_factory=list)
    sections: List[HomeSection] = Field(default_factory=list)
    continue_watching: List[dict] = Field(default_factory=list)
    genres: List[GenreOut] = Field(default_factory=list)


class SearchFilters(BaseModel):
    q: Optional[str] = None
    genre: Optional[str] = None
    year: Optional[int] = None
    country: Optional[str] = None
    access_level: Optional[str] = None
    kind: str = Field(default="all", pattern="^(all|movie|series)$")
    sort: str = Field(default="newest", pattern="^(newest|oldest|rating|views|title)$")
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=60)


class StreamTokenOut(BaseModel):
    token: str
    expires_in: int
    hls_url: Optional[str] = None
    subtitles: List[SubtitleOut] = Field(default_factory=list)
    qualities: List[str] = Field(default_factory=list)
    ad: Optional[dict] = None
