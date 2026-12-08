"""Create tables, seed plans/genres/settings and the first super admin.

Usage (from the backend folder):
    python -m app.seed            # schema + defaults
    python -m app.seed --demo     # also create demo content

Idempotent: safe to run multiple times.
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from sqlalchemy import select

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import dispose_engine, session_scope
from app.models import (
    Admin,
    AdminRole,
    Genre,
    MandatoryChannel,
    ManualPaymentCard,
    Plan,
    PlanCode,
    Setting,
    StarProduct,
    StarProductKind,
)
from app.services.payments import ensure_default_providers
from app.services.settings_service import DEFAULTS, load_settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
logger = logging.getLogger("seed")

PLAN_SEED = [
    {
        "code": PlanCode.FREE,
        "name_uz": "Bepul",
        "name_ru": "Бесплатный",
        "description_uz": "Bepul kinolar, 240p-360p sifat, 2 qurilma.",
        "description_ru": "Бесплатные фильмы, качество 240p-360p, 2 устройства.",
        "price_per_day": 0,
        "max_devices": 2,
        "max_quality": "360p",
        "min_duration_days": 1,
        "has_ads": True,
        "ad_min_seconds": 10,
        "ad_max_seconds": 20,
        "requires_channel_subscription": True,
        "access_levels": "free",
        "sort_order": 1,
    },
    {
        "code": PlanCode.BASIC,
        "name_uz": "Basic",
        "name_ru": "Базовый",
        "description_uz": "720p sifatgacha, 5 qurilma, qisqa reklama.",
        "description_ru": "До 720p, 5 устройств, короткая реклама.",
        "price_per_day": 1000,
        "max_devices": 5,
        "max_quality": "720p",
        "min_duration_days": 30,
        "has_ads": True,
        "ad_min_seconds": 5,
        "ad_max_seconds": 10,
        "requires_channel_subscription": False,
        "access_levels": "free,basic",
        "sort_order": 2,
    },
    {
        "code": PlanCode.PRO,
        "name_uz": "Pro",
        "name_ru": "Про",
        "description_uz": "1080p, barcha kontent, reklamasiz, 10 qurilma.",
        "description_ru": "1080p, весь контент, без рекламы, 10 устройств.",
        "price_per_day": 2000,
        "max_devices": 10,
        "max_quality": "1080p",
        "min_duration_days": 30,
        "has_ads": False,
        "ad_min_seconds": 0,
        "ad_max_seconds": 0,
        "requires_channel_subscription": False,
        "access_levels": "free,basic,pro",
        "sort_order": 3,
    },
]

GENRE_SEED = [
    ("action", "Jangari", "Боевик"),
    ("comedy", "Komediya", "Комедия"),
    ("drama", "Drama", "Драма"),
    ("thriller", "Triller", "Триллер"),
    ("fantasy", "Fantastika", "Фантастика"),
    ("horror", "Qo'rqinchli", "Ужасы"),
    ("animation", "Multfilm", "Мультфильм"),
    ("documentary", "Hujjatli", "Документальный"),
    ("romance", "Melodrama", "Мелодрама"),
    ("adventure", "Sarguzasht", "Приключения"),
]


STAR_PRODUCT_SEED = [
    {
        "code": "stars_100",
        "title_uz": "100 Stars",
        "title_ru": "100 звёзд",
        "description": "Balansni 100 Stars bilan to'ldirish",
        "kind": StarProductKind.TOPUP.value,
        "stars_amount": 100,
        "credit_uzs": 15_000,
        "sort_order": 1,
    },
    {
        "code": "stars_500",
        "title_uz": "500 Stars",
        "title_ru": "500 звёзд",
        "description": "Balansni 500 Stars bilan to'ldirish",
        "kind": StarProductKind.TOPUP.value,
        "stars_amount": 500,
        "credit_uzs": 80_000,
        "sort_order": 2,
    },
    {
        "code": "pro_30d_stars",
        "title_uz": "PRO 30 kun (Stars)",
        "title_ru": "PRO 30 дней (звёзды)",
        "description": "PRO tarifi 30 kunga, Telegram Stars orqali avtomatik yangilanadi",
        "kind": StarProductKind.SUBSCRIPTION.value,
        "stars_amount": 300,
        "plan_code": "pro",
        "duration_days": 30,
        # Telegram requires exactly 30 days (2592000 s) for Star subscriptions.
        "subscription_period": 2_592_000,
        "sort_order": 10,
    },
]


async def seed_star_products(db) -> None:
    """Idempotently create the Stars catalogue."""
    for item in STAR_PRODUCT_SEED:
        exists = (
            await db.execute(select(StarProduct).where(StarProduct.code == item["code"]))
        ).scalars().first()
        if exists:
            continue
        db.add(StarProduct(**item))
    await db.commit()
    logger.info("Telegram Stars products ready")


async def create_admin(db) -> None:
    existing = (
        await db.execute(select(Admin).where(Admin.email == settings.FIRST_ADMIN_EMAIL))
    ).scalars().first()
    if existing:
        logger.info("Admin already exists: %s", settings.FIRST_ADMIN_EMAIL)
        return

    # Never bootstrap an account with a default or known password.
    password = settings.FIRST_ADMIN_PASSWORD
    if not password or len(password) < 12:
        raise RuntimeError(
            "FIRST_ADMIN_PASSWORD must be set in .env (min 12 chars) before creating the "
            "first admin. Generate one with: python scripts/gen_secrets.py"
        )

    db.add(
        Admin(
            email=settings.FIRST_ADMIN_EMAIL,
            password_hash=hash_password(password),
            full_name="Super Admin",
            role=AdminRole.SUPER_ADMIN,
            is_active=True,
        )
    )
    await db.commit()
    logger.info("Super admin created: %s (rotate the password after first login)", settings.FIRST_ADMIN_EMAIL)


async def seed_plans(db) -> None:
    for item in PLAN_SEED:
        exists = (await db.execute(select(Plan).where(Plan.code == item["code"]))).scalars().first()
        if not exists:
            db.add(Plan(**item))
    await db.commit()
    logger.info("Plans ready")


async def seed_genres(db) -> None:
    for slug, name_uz, name_ru in GENRE_SEED:
        exists = (await db.execute(select(Genre).where(Genre.slug == slug))).scalars().first()
        if not exists:
            db.add(Genre(slug=slug, name_uz=name_uz, name_ru=name_ru))
    await db.commit()
    logger.info("Genres ready")


async def seed_settings(db) -> None:
    for key, value in DEFAULTS.items():
        exists = (await db.execute(select(Setting).where(Setting.key == key))).scalars().first()
        if exists:
            continue
        if isinstance(value, bool):
            stype, stored = "bool", ("true" if value else "false")
        elif isinstance(value, int):
            stype, stored = "int", str(value)
        else:
            stype, stored = "string", str(value)
        db.add(Setting(key=key, value=stored, value_type=stype, group=key.split(".")[0]))
    await db.commit()
    await load_settings(db, force=True)
    logger.info("Settings ready")


async def seed_misc(db) -> None:
    if not (await db.execute(select(ManualPaymentCard))).scalars().first():
        db.add(
            ManualPaymentCard(
                card_number="8600 1234 5678 9012",
                card_holder="KINOBOT ADMIN",
                bank_name="Uzcard",
                phone="+998 90 000 00 00",
                is_active=True,
            )
        )
    if not (await db.execute(select(MandatoryChannel))).scalars().first():
        db.add(
            MandatoryChannel(
                chat_id="@kinobot_kanal",
                title="KinoBot yangiliklari",
                invite_link="https://t.me/kinobot_kanal",
                is_active=False,
                for_plan="free",
            )
        )
    await db.commit()
    logger.info("Payment cards / channels ready")


async def seed_demo_content(db) -> None:
    """A couple of published titles so the UI is not empty in development."""
    from app.models import AccessLevel, ContentStatus, Episode, Movie, Person, Season, Series

    if (await db.execute(select(Movie))).scalars().first():
        logger.info("Demo content already present")
        return

    action = (await db.execute(select(Genre).where(Genre.slug == "action"))).scalars().first()
    drama = (await db.execute(select(Genre).where(Genre.slug == "drama"))).scalars().first()

    movie = Movie(
        slug="demo-oyat",
        title="Demo: O'yat",
        title_ru="Демо: Оят",
        description="KinoBot platformasini sinash uchun demo kontent.",
        description_ru="Демо-контент для проверки платформы KinoBot.",
        release_year=2026,
        country="Uzbekistan",
        language="uz",
        age_rating="12+",
        imdb_rating=7.8,
        access_level=AccessLevel.FREE,
        status=ContentStatus.PUBLISHED,
        is_featured=True,
        duration_seconds=5400,
    )
    if action:
        movie.genres.append(action)
    if drama:
        movie.genres.append(drama)
    db.add(movie)

    series = Series(
        slug="demo-serial",
        title="Demo: Serial",
        description="Ko'p qismli demo serial.",
        release_year=2026,
        country="Uzbekistan",
        access_level=AccessLevel.PRO,
        status=ContentStatus.PUBLISHED,
        is_featured=True,
    )
    db.add(series)
    await db.flush()

    season = Season(series_id=series.id, season_number=1, title="1-mavsum")
    db.add(season)
    await db.flush()

    for number in range(1, 4):
        db.add(
            Episode(
                season_id=season.id,
                episode_number=number,
                title=f"{number}-qism",
                description="Demo qism",
                duration_seconds=2400,
                is_published=True,
            )
        )
    for name in ("Demo Aktyor", "Demo Rejissyor"):
        exists = (await db.execute(select(Person).where(Person.full_name == name))).scalars().first()
        if not exists:
            db.add(Person(full_name=name))

    await db.commit()
    logger.info("Demo content created")


async def main(demo: bool = False) -> None:
    settings.ensure_dirs()
    from app.db.session import get_engine
    from app.models import Base

    async with get_engine().begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database schema ready")

    async with session_scope() as db:
        await seed_plans(db)
        await seed_genres(db)
        await seed_settings(db)
        await seed_misc(db)
        await seed_star_products(db)
        await ensure_default_providers(db)
        await create_admin(db)
        if demo:
            await seed_demo_content(db)

    await dispose_engine()
    logger.info("Seed completed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="KinoBot database bootstrap")
    parser.add_argument("--demo", action="store_true", help="create demo movies/series")
    args = parser.parse_args()
    asyncio.run(main(demo=args.demo))

    logger.info("Super admin created: %s — change the password in .env!", settings.FIRST_ADMIN_EMAIL)
