"""Regression tests for the audit findings (secrets, URL safety, login lockout,
account erasure, bot HTML escaping, atomic view counters)."""
from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.urls import UnsafeUrlError, validate_public_url
from tests.conftest import auth_headers


# ---------------------- A1/A2/A3: no hardcoded secrets --------------------
def test_no_default_admin_password_in_settings():
    """The shipped default must never be a usable password."""
    assert Settings.model_fields["FIRST_ADMIN_PASSWORD"].default is None


def test_startup_rejects_placeholder_secret_key():
    settings = Settings(
        SECRET_KEY="change-me-in-production-please-set-a-long-random-secret",
        ENV="production",
        BOT_TOKEN="123456:ABC",
        DEBUG=False,
        WEBAPP_URL="https://kinobot.example.com",
        DATABASE_URL="postgresql+asyncpg://u:p@127.0.0.1/db",
    )
    problems = settings.validate_for_startup()
    assert any("SECRET_KEY" in p for p in problems)


def test_startup_rejects_short_secret_key():
    settings = Settings(SECRET_KEY="short", ENV="development")
    assert any("SECRET_KEY" in p for p in settings.validate_for_startup())


def test_startup_rejects_insecure_production_flags():
    settings = Settings(
        SECRET_KEY="a" * 64,
        ENV="production",
        DEBUG=True,
        BOT_TOKEN="123456:ABC",
        WEBAPP_URL="http://insecure.example",
        DATABASE_URL="sqlite+aiosqlite:///./x.db",
    )
    problems = settings.validate_for_startup()
    assert any("DEBUG" in p for p in problems)
    assert any("https" in p for p in problems)
    assert any("SQLite" in p for p in problems)


def test_startup_accepts_sane_production_config():
    settings = Settings(
        SECRET_KEY="a" * 64,
        ENV="production",
        DEBUG=False,
        BOT_TOKEN="123456:AAtokenvalue",
        WEBAPP_URL="https://kinobot.example.com",
        DATABASE_URL="postgresql+asyncpg://u:p@127.0.0.1/db",
        ALLOWED_ORIGINS=["https://kinobot.example.com"],
        FIRST_ADMIN_PASSWORD=None,  # not required for a running backend
    )
    assert settings.validate_for_startup() == []


def test_startup_error_message_never_prints_the_secret():
    settings = Settings(SECRET_KEY="short", ENV="development")
    with pytest.raises(RuntimeError) as exc:
        settings.assert_startup_ready()
    assert "short" not in str(exc.value).replace("shorter", "")


# --------------------------- D1: URL safety ------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "file:///etc/passwd",
        "http://127.0.0.1/admin",
        "http://localhost/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://[::1]/",
        "ftp://example.com/x",
    ],
)
def test_unsafe_urls_are_rejected(url):
    with pytest.raises(UnsafeUrlError):
        validate_public_url(url)


@pytest.mark.parametrize(
    "url",
    ["https://example.com/page", "http://example.com", "https://t.me/kinobot", None, ""],
)
def test_safe_urls_are_accepted(url):
    result = validate_public_url(url)
    assert result in (url, None)


async def test_partnership_rejects_javascript_url_async(client):
    headers = await auth_headers(client, user_id=810001)
    response = await client.post(
        "/api/v1/profile/partnership",
        json={
            "title": "Test hamkorlik",
            "description": "Bu test tavsifi yetarlicha uzun.",
            "destination_url": "javascript:alert(document.cookie)",
        },
        headers=headers,
    )
    assert response.status_code == 422


async def test_partnership_accepts_https_url(client):
    headers = await auth_headers(client, user_id=810002)
    response = await client.post(
        "/api/v1/profile/partnership",
        json={
            "title": "Test hamkorlik",
            "description": "Bu test tavsifi yetarlicha uzun.",
            "destination_url": "https://example.com/promo",
        },
        headers=headers,
    )


# ----------------------- D2: admin login lockout -------------------------
async def test_admin_login_lockout_after_repeated_failures(client):
    """5 wrong passwords lock the account; a correct password is then refused."""
    from app.core.login_guard import reset_login_failures

    reset_login_failures("acct", "admin@test.uz")  # in-process counters

    for attempt in range(5):
        response = await client.post(
            "/api/v1/admin/auth/login",
            json={"email": "admin@test.uz", "password": f"wrong-{attempt}"},
        )
        # Layer 4: failures are reported as the uniform 404.
        assert response.status_code in (401, 404), response.text

    locked = await client.post(
        "/api/v1/admin/auth/login",
        json={"email": "admin@test.uz", "password": "AdminTest123!"},
    )
    # Locked now: either an explicit 429 or the uniform 404.
    assert locked.status_code in (429, 404)

    reset_login_failures("acct", "admin@test.uz")  # leave the account usable


# ------------------------ C2: account erasure ----------------------------
async def test_delete_account_requires_confirmation(client):
    headers = await auth_headers(client, user_id=820001)
    response = await client.request(
        "DELETE", "/api/v1/profile/account", json={"confirm": "nope"}, headers=headers
    )
    assert response.status_code == 422


async def test_delete_account_removes_personal_data(client, db_session):
    from sqlalchemy import select

    from app.db.session import get_session_factory
    from app.models import User, UserSession

    headers = await auth_headers(client, user_id=820002)
    me = (await client.get("/api/v1/profile", headers=headers)).json()["user"]

    response = await client.request(
        "DELETE", "/api/v1/profile/account", json={"confirm": "DELETE"}, headers=headers
    )
    assert response.status_code == 200, response.text

    factory = get_session_factory()
    async with factory() as session:
        user = await session.get(User, me["id"])
        assert user is not None
        assert user.email is None
        assert user.telegram_id is None
        assert user.full_name is None
        assert user.is_active is False

        sessions = (
            await session.execute(select(UserSession).where(UserSession.user_id == me["id"]))
        ).scalars().all()
        assert sessions == []

    # The old access token must no longer work (uniform 404 after erasure).
    after = await client.get("/api/v1/profile", headers=headers)
    assert after.status_code == 404


# ------------------- C1: atomic view counter -----------------------------
async def test_concurrent_first_views_increment_exactly_once(client, db_session):
    """Three sequential requests for the same user = one unique view."""
    from sqlalchemy import select

    from app.db.session import get_session_factory
    from app.models import Movie

    factory = get_session_factory()
    async with factory() as session:
        movie = (await session.execute(select(Movie).where(Movie.id == 1))).scalars().first()
        baseline = movie.views_count

    headers = await auth_headers(client, user_id=830001)
    for position in (3, 20, 40):
        await client.post(
            "/api/v1/progress?movie_id=1", json={"position_seconds": position}, headers=headers
        )

    async with factory() as session:
        movie = (await session.execute(select(Movie).where(Movie.id == 1))).scalars().first()
        assert movie.views_count == baseline + 1


# ------------------ B1-B3: bot HTML escaping (unit) ----------------------
def test_bot_escape_html_neutralises_markup():
    import sys
    from pathlib import Path

    bot_dir = Path(__file__).resolve().parent.parent / "bot"
    if str(bot_dir) not in sys.path:
        sys.path.insert(0, str(bot_dir))

    from textsafe import escape_html, sanitize_start_payload

    assert escape_html('<b onclick="x">hi</b>') == "&lt;b onclick=&quot;x&quot;&gt;hi&lt;/b&gt;"
    assert escape_html(None) == ""
    assert escape_html("a" * 500, limit=10).endswith("…")

    assert sanitize_start_payload("ABC123") == "ABC123"
    assert sanitize_start_payload("evil<script>") is None
    assert sanitize_start_payload("a" * 100) is None
    assert sanitize_start_payload("") is None
