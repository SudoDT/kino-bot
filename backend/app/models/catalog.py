"""Catalogue models: genres, people, movies, series, seasons, episodes, video files."""
from __future__ import annotations

import enum
from datetime import date, datetime
from typing import List, Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class AccessLevel(str, enum.Enum):
    FREE = "free"
    BASIC = "basic"
    PRO = "pro"


class ContentStatus(str, enum.Enum):
    DRAFT = "draft"
    PROCESSING = "processing"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class VideoStatus(str, enum.Enum):
    UPLOADED = "uploaded"
    TRANSCODING = "transcoding"
    READY = "ready"
    FAILED = "failed"


QUALITY_HEIGHT = {"240p": 240, "360p": 360, "720p": 720, "1080p": 1080}


class Genre(TimestampMixin, Base):
    __tablename__ = "genres"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name_uz: Mapped[str] = mapped_column(String(80), nullable=False)
    name_ru: Mapped[str] = mapped_column(String(80), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Person(TimestampMixin, Base):
    """Actors / directors / producers used for cast information and search."""

    __tablename__ = "people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    photo_path: Mapped[Optional[str]] = mapped_column(String(512))
    birth_date: Mapped[Optional[date]] = mapped_column(Date)
    bio: Mapped[Optional[str]] = mapped_column(Text)


class MoviePerson(Base):
    __tablename__ = "movie_people"
    __table_args__ = (UniqueConstraint("movie_id", "person_id", "role", name="uq_movie_person_role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(32), default="actor")  # actor|director|producer|writer
    character_name: Mapped[Optional[str]] = mapped_column(String(160))
    order_index: Mapped[int] = mapped_column(Integer, default=0)


class MovieGenre(Base):
    __tablename__ = "movie_genres"

    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True)
    genre_id: Mapped[int] = mapped_column(ForeignKey("genres.id", ondelete="CASCADE"), primary_key=True)



class Movie(TimestampMixin, Base):
    __tablename__ = "movies"
    __table_args__ = (
        Index("ix_movies_status_created", "status", "created_at"),
        Index("ix_movies_access", "access_level"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    title_ru: Mapped[Optional[str]] = mapped_column(String(255))
    original_title: Mapped[Optional[str]] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)
    description_ru: Mapped[Optional[str]] = mapped_column(Text)

    poster_path: Mapped[Optional[str]] = mapped_column(String(512))
    backdrop_path: Mapped[Optional[str]] = mapped_column(String(512))
    trailer_url: Mapped[Optional[str]] = mapped_column(String(512))

    release_year: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    country: Mapped[Optional[str]] = mapped_column(String(80), index=True)
    language: Mapped[Optional[str]] = mapped_column(String(32), default="uz")
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer)
    age_rating: Mapped[Optional[str]] = mapped_column(String(16))  # 0+, 12+, 16+, 18+
    imdb_rating: Mapped[Optional[float]] = mapped_column(Float)
    access_level: Mapped[AccessLevel] = mapped_column(
        Enum(AccessLevel, native_enum=False, length=10), default=AccessLevel.FREE, nullable=False
    )
    status: Mapped[ContentStatus] = mapped_column(
        Enum(ContentStatus, native_enum=False, length=12), default=ContentStatus.DRAFT, nullable=False
    )
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_premium: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    publish_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    views_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rating_sum: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rating_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    genres: Mapped[List["Genre"]] = relationship(secondary="movie_genres", lazy="selectin")
    video_files: Mapped[List["VideoFile"]] = relationship(
        back_populates="movie", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def average_rating(self) -> float:
        return round(self.rating_sum / self.rating_count, 1) if self.rating_count else 0.0


class Season(TimestampMixin, Base):
    __tablename__ = "seasons"
    __table_args__ = (UniqueConstraint("series_id", "season_number", name="uq_season_number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    season_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(160))
    description: Mapped[Optional[str]] = mapped_column(Text)
    poster_path: Mapped[Optional[str]] = mapped_column(String(512))
    release_year: Mapped[Optional[int]] = mapped_column(Integer)

    series: Mapped["Series"] = relationship(back_populates="seasons")
    episodes: Mapped[List["Episode"]] = relationship(
        back_populates="season",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="Episode.episode_number",
    )


class Episode(TimestampMixin, Base):
    __tablename__ = "episodes"
    __table_args__ = (UniqueConstraint("season_id", "episode_number", name="uq_episode_number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id", ondelete="CASCADE"), index=True)
    episode_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255))
    title_ru: Mapped[Optional[str]] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)
    poster_path: Mapped[Optional[str]] = mapped_column(String(512))
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer)
    air_date: Mapped[Optional[date]] = mapped_column(Date)
    is_published: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    season: Mapped["Season"] = relationship(back_populates="episodes")
    video_files: Mapped[List["VideoFile"]] = relationship(
        back_populates="episode", cascade="all, delete-orphan", lazy="selectin"
    )


class VideoFile(TimestampMixin, Base):
    """A transcoded rendition of a movie or an episode (HLS)."""

    __tablename__ = "video_files"
    __table_args__ = (
        UniqueConstraint("movie_id", "episode_id", "quality", name="uq_video_rendition"),
        Index("ix_video_files_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[Optional[int]] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    episode_id: Mapped[Optional[int]] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), index=True)

    quality: Mapped[str] = mapped_column(String(10), default="720p", nullable=False)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    bitrate_kbps: Mapped[Optional[int]] = mapped_column(Integer)

    source_path: Mapped[Optional[str]] = mapped_column(String(512))
    hls_path: Mapped[Optional[str]] = mapped_column(String(512))  # relative: hls/movie/1/720p/index.m3u8
    size_bytes: Mapped[Optional[int]] = mapped_column(Integer)
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer)

    status: Mapped[VideoStatus] = mapped_column(
        Enum(VideoStatus, native_enum=False, length=14), default=VideoStatus.UPLOADED, nullable=False
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    movie: Mapped[Optional["Movie"]] = relationship(back_populates="video_files")
    episode: Mapped[Optional["Episode"]] = relationship(back_populates="video_files")


class Subtitle(TimestampMixin, Base):
    __tablename__ = "subtitles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[Optional[int]] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    episode_id: Mapped[Optional[int]] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), index=True)
    language: Mapped[str] = mapped_column(String(8), default="uz", nullable=False)  # uz|ru|en
    label: Mapped[str] = mapped_column(String(64), default="O'zbekcha")
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)



class SeriesGenre(Base):
    __tablename__ = "series_genres"

    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), primary_key=True)
    genre_id: Mapped[int] = mapped_column(ForeignKey("genres.id", ondelete="CASCADE"), primary_key=True)


class Series(TimestampMixin, Base):
    __tablename__ = "series"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    title_ru: Mapped[Optional[str]] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)
    description_ru: Mapped[Optional[str]] = mapped_column(Text)
    poster_path: Mapped[Optional[str]] = mapped_column(String(512))
    backdrop_path: Mapped[Optional[str]] = mapped_column(String(512))
    trailer_url: Mapped[Optional[str]] = mapped_column(String(512))
    release_year: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    country: Mapped[Optional[str]] = mapped_column(String(80), index=True)
    age_rating: Mapped[Optional[str]] = mapped_column(String(16))
    imdb_rating: Mapped[Optional[float]] = mapped_column(Float)
    access_level: Mapped[AccessLevel] = mapped_column(
        Enum(AccessLevel, native_enum=False, length=10), default=AccessLevel.FREE, nullable=False
    )
    status: Mapped[ContentStatus] = mapped_column(
        Enum(ContentStatus, native_enum=False, length=12), default=ContentStatus.DRAFT, nullable=False
    )
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    views_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    seasons: Mapped[List["Season"]] = relationship(
        back_populates="series",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="Season.season_number",
    )
    genres: Mapped[List["Genre"]] = relationship(secondary="series_genres", lazy="selectin")
