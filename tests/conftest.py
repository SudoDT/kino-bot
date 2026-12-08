"""Test fixtures: isolated SQLite database, app instance and helpers."""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from typing import AsyncGenerator, Optional
from urllib.parse import urlencode

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

# `app` lives in backend/ — make it importable when running from the repo root.
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TEST_BOT_TOKEN = "123456:TEST-BOT-TOKEN-FOR-KINOBOT-TESTS"

# The database must be configured before app modules import settings.
_tmp_dir = Path(tempfile.mkdtemp(prefix="kinobot-test-"))

# These MUST override anything in .env — a test run must never touch the
# production database, Redis, or the live bot. `setdefault` only sets an
# unset variable, and .env is loaded afterwards by pydantic-settings, so we
# assign directly and rely on `Settings.model_config` ordering below.
_FORCED_ENV = {
    "DATABASE_URL": f"sqlite+aiosqlite:///{(_tmp_dir / 'test.db').as_posix()}",
    "BOT_TOKEN": TEST_BOT_TOKEN,
    "SECRET_KEY": "test-secret-key-please-change-0123456789abcdef",
    "ENV": "test",
    "BCRYPT_ROUNDS": "4",          # keep the suite fast
    "DEBUG": "false",
    "TELEGRAM_ONLY": "true",
    "RATE_LIMIT_ENABLED": "false",
    "STORAGE_DIR": str(_tmp_dir / "storage"),
    "BACKUP_DIR": str(_tmp_dir / "backups"),
    "WEBAPP_URL": "https://kinobot.example.uz",
    # Isolate the security layer: an empty URL forces the in-process fallback,
    # so replay/rate-limit state from production is never read or written.
    "REDIS_URL": "",
    # Media signing is exercised by dedicated tests with an explicit key; an
    # empty global key keeps public poster paths unsigned in fixtures.
    "MEDIA_SIGNING_KEY": "",
    "MEDIA_SIGNING_KEY_OLD": "",
    # The client speaks plain http://testserver, so a `Secure` cookie would be
    # dropped by httpx and refresh-rotation tests could never observe it.
    "COOKIE_SECURE": "false",
}
os.environ.update(_FORCED_ENV)

from app.core.config import settings  # noqa: E402,F401
from app.core.security import hash_password  # noqa: E402
from app.db.session import dispose_engine, get_engine, get_session_factory  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
from app.models import (  # noqa: E402
    AccessLevel,
    Admin,
    AdminRole,
    Base,
    ContentStatus,
    Genre,
    Movie,
    Plan,
    PlanCode,
    User,
)
from app.services.payments import ensure_default_providers  # noqa: E402
from app.services.settings_service import load_settings  # noqa: E402


def sign_init_data(
    user_id: int = 100500,
    bot_token: str = TEST_BOT_TOKEN,
    auth_date: Optional[int] = None,
    username: str = "test_user",
    first_name: str = "Test",
) -> str:
    """Build initData with a valid HMAC-SHA256 signature (Telegram algorithm).

    The `query_id` is unique per call so the security layer's replay guard never
    rejects a fixture minted twice for the same user. That rejection is correct
    in production (a captured payload must not be reusable) but tests need
    several independent logins.
    """
    import hashlib
    import hmac
    import json
    import secrets

    user = json.dumps(
        {"id": user_id, "username": username, "first_name": first_name, "language_code": "uz"},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    pairs = {
        "query_id": f"AAH{secrets.token_hex(8)}",
        "user": user,
        "auth_date": str(int(auth_date if auth_date is not None else time.time())),
    }
    data_check_string = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, data_check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs)


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


def pytest_runtest_logstart(nodeid, location):
    """Diagnostic trace: helps locate a hanging test on Windows."""
    with open(Path(tempfile.gettempdir()) / "kinobot_pytest_trace.txt", "a", encoding="utf-8") as fh:
        fh.write(f"START {nodeid}\n")
        fh.flush()


@pytest_asyncio.fixture(scope="function")
async def db_session():
    """Fresh schema + minimal seed for every test.

    The engine is re-created per test: aiosqlite connections are bound to the event
    loop that opened them, so a cached engine would leak connections across tests.
    """
    await dispose_engine()
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    factory = get_session_factory()
    async with factory() as session:
        session.add_all(
            [
                Plan(
                    code=PlanCode.FREE,
                    name_uz="Bepul",
                    name_ru="Бесплатный",
                    price_per_day=0,
                    max_devices=2,
                    max_quality="360p",
                    min_duration_days=1,
                    has_ads=True,
                    ad_min_seconds=10,
                    ad_max_seconds=20,
                    requires_channel_subscription=True,
                    access_levels="free",
                ),
                Plan(
                    code=PlanCode.BASIC,
                    name_uz="Basic",
                    name_ru="Базовый",
                    price_per_day=1000,
                    max_devices=5,
                    max_quality="720p",
                    min_duration_days=30,
                    has_ads=True,
                    ad_min_seconds=5,
                    ad_max_seconds=10,
                    requires_channel_subscription=False,
                    access_levels="free,basic",
                ),
                Plan(
                    code=PlanCode.PRO,
                    name_uz="Pro",
                    name_ru="Про",
                    price_per_day=2000,
                    max_devices=10,
                    max_quality="1080p",
                    min_duration_days=30,
                    has_ads=False,
                    requires_channel_subscription=False,
                    access_levels="free,basic,pro",
                ),
                Admin(
                    email="admin@test.uz",
                    password_hash=hash_password("AdminTest123!"),
                    full_name="Test Admin",
                    role=AdminRole.SUPER_ADMIN,
                    is_active=True,
                ),
                Genre(slug="action", name_uz="Jangari", name_ru="Боевик"),
                Movie(
                    slug="test-movie",
                    title="Test Movie",
                    access_level=AccessLevel.FREE,
                    status=ContentStatus.PUBLISHED,
                ),
                User(
                    id=1,
                    email="owner@test.uz",
                    password_hash=hash_password("OwnerTest123!"),
                    telegram_id=111,
                    referral_code="OWNERAAA",
                ),
                User(
                    id=2,
                    email="other@test.uz",
                    password_hash=hash_password("OtherTest123!"),
                    telegram_id=222,
                    referral_code="OTHERAAA",
                ),
            ]
        )
        await session.commit()
        await load_settings(session, force=True)
        await ensure_default_providers(session)

    # The seed session is closed so the app's own sessions can write freely.
    yield

    await dispose_engine()

@pytest_asyncio.fixture
async def client(db_session) -> AsyncGenerator[AsyncClient, None]:
    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(
        transport=transport, base_url="http://testserver", follow_redirects=False
    ) as ac:
        yield ac


async def login_telegram(client: AsyncClient, user_id: int = 100500) -> dict:
    """Authenticate via /auth/telegram and return the JSON body."""
    response = await client.post(
        "/api/v1/auth/telegram", json={"initData": sign_init_data(user_id=user_id)}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def auth_headers(client: AsyncClient, user_id: int = 100500) -> dict:
    payload = await login_telegram(client, user_id)
    return {"Authorization": f"Bearer {payload['tokens']['access_token']}"}
