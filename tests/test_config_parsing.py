"""Config parsing tests: list fields must accept JSON, CSV and single values."""

from __future__ import annotations

from app.core.config import Settings


def test_list_fields_accept_json_array():
    s = Settings(ALLOWED_ORIGINS='["http://a.uz","https://b.uz"]')
    assert s.ALLOWED_ORIGINS == ["http://a.uz", "https://b.uz"]


def test_list_fields_accept_csv():
    s = Settings(TRUSTED_HOSTS="a.uz, 127.0.0.1")
    assert s.TRUSTED_HOSTS == ["a.uz", "127.0.0.1"]


def test_list_fields_accept_single_value():
    s = Settings(TRUSTED_PROXIES="10.0.0.0/8")
    assert s.TRUSTED_PROXIES == ["10.0.0.0/8"]


def test_list_fields_accept_empty_brackets():
    s = Settings(WAF_WHITELIST_IPS="[]")
    assert s.WAF_WHITELIST_IPS == []


def test_list_fields_accept_unquoted_brackets():
    """A hand-written .env may do this; it must not crash startup."""
    s = Settings(ALLOWED_ORIGINS="[http://a.uz, https://b.uz]")
    assert s.ALLOWED_ORIGINS == ["http://a.uz", "https://b.uz"]


def test_int_list_field():
    s = Settings(ADMIN_TELEGRAM_IDS=[123, 456])
    assert s.ADMIN_TELEGRAM_IDS == [123, 456]
    s2 = Settings(ADMIN_TELEGRAM_IDS="123,456")
    assert s2.ADMIN_TELEGRAM_IDS == [123, 456]



def test_postgres_url_with_sslmode_is_normalised_for_asyncpg():
    """asyncpg only understands `ssl=`, not libpq's `sslmode=`."""
    s = Settings(DATABASE_URL="postgresql+asyncpg://u:p@127.0.0.1:5432/db?sslmode=disable")
    assert "sslmode" not in s.DATABASE_URL
    assert "ssl=disable" in s.DATABASE_URL


def test_postgres_url_without_params_is_untouched():
    url = "postgresql+asyncpg://u:p@127.0.0.1:5432/db"
    assert Settings(DATABASE_URL=url).DATABASE_URL == url


def test_sqlite_url_is_untouched():
    url = "sqlite+aiosqlite:///./x.db"
    assert Settings(DATABASE_URL=url).DATABASE_URL == url


def test_libpq_only_params_are_dropped():
    s = Settings(
        DATABASE_URL=(
            "postgresql+asyncpg://u:p@h:5432/db"
            "?sslmode=require&channel_binding=prefer&application_name=kb"
        )
    )
    assert "channel_binding" not in s.DATABASE_URL
    assert "ssl=require" in s.DATABASE_URL
    assert "application_name=kb" in s.DATABASE_URL
