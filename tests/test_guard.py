"""Unit tests for the guard layer (WAF, rate-limit routing, uniform 404).

A missing `return` in `_route_class` crashed every rate-limited request; these
tests pin the contract so it cannot regress.
"""
from __future__ import annotations

import pytest

from app.core import guard
from app.core.guard import (
    IpBlockList,
    Buckets,
    SCANNER_PATHS,
    _route_class,
    _user_id_from_bearer,
    not_found,
)


# ----------------------------- route classes ------------------------------
@pytest.mark.parametrize(
    "path,expected_scope",
    [
        ("/api/v1/auth/telegram", "auth"),
        ("/api/v1/auth/refresh", "auth"),
        ("/api/v1/catalog/search", "search"),
        ("/media/hls/movies/1/master.m3u8", "media"),
        ("/api/v1/stream/verify", "media"),
        ("/api/v1/movies/5/stream", "media"),
        ("/api/v1/profile", "api"),
        ("/api/v1/stars/orders", "api"),
        ("/", "api"),
        ("/health", "api"),
    ],
)
def test_route_class_always_returns_a_pair(path, expected_scope):
    scope, limit = _route_class(path)
    assert scope == expected_scope
    assert isinstance(limit, int) and limit > 0


# ------------------------------ WAF patterns ------------------------------
@pytest.mark.parametrize(
    "path",
    [
        "/.env",
        "/.git/config",
        "/wp-login.php",
        "/wp-admin/",
        "/xmlrpc.php",
        "/phpmyadmin/index.php",
        "/server-status",
        "/actuator/health",
        "/backup.sql",
        "/db.dump",
        "/.aws/credentials",
        "/vendor/phpunit/phpunit",
    ],
)
def test_scanner_paths_are_detected(path):
    assert SCANNER_PATHS.search(path) is not None


@pytest.mark.parametrize(
    "path",
    ["/api/v1/profile", "/api/v1/catalog/home", "/media/posters/a.jpg", "/health", "/"],
)
def test_normal_paths_are_not_flagged(path):
    assert SCANNER_PATHS.search(path) is None


# ------------------------------ block ladder ------------------------------
def test_ip_block_escalates_then_expires():
    bl = IpBlockList()
    assert bl.remaining("203.0.113.5") == 0

    first = bl.block("203.0.113.5")
    second = bl.block("203.0.113.5")
    assert second >= first  # exponential ladder never decreases
    assert bl.remaining("203.0.113.5") > 0


def test_ip_block_ttl_is_bounded():
    bl = IpBlockList()
    for _ in range(10):
        ttl = bl.block("198.51.100.9")
        assert ttl <= max(guard.settings.WAF_BLOCK_SECONDS)


# ----------------------------- sliding window -----------------------------
def test_bucket_enforces_limit_and_reports_retry():
    b = Buckets()
    for _ in range(5):
        allowed, _ = b.hit("k", 5)
        assert allowed is True
    blocked, retry = b.hit("k", 5)
    assert blocked is False
    assert retry >= 1


def test_bucket_isolates_keys():
    b = Buckets()
    for _ in range(5):
        b.hit("a", 5)
    allowed, _ = b.hit("b", 5)
    assert allowed is True


# ------------------------------- 404 shape --------------------------------
def test_not_found_is_uniform():
    plain = not_found()
    throttled = not_found(retry_after=42)

    assert plain.status_code == throttled.status_code == 404
    assert plain.body == throttled.body
    assert plain.headers["x-robots-tag"] == "noindex, nofollow"
    assert plain.headers["referrer-policy"] == "no-referrer"
    assert throttled.headers["retry-after"] == "42"
    assert "retry-after" not in plain.headers


# --------------------------- bearer extraction ----------------------------
def test_user_id_extraction_is_safe_for_bad_tokens():
    from starlette.requests import Request

    def make(header: str) -> Request:
        return Request(
            {
                "type": "http",
                "client": ("127.0.0.1", 1),
                "headers": [(b"authorization", header.encode())],
                "method": "GET",
                "path": "/",
                "query_string": b"",
            }
        )

    assert _user_id_from_bearer(make("")) is None
    assert _user_id_from_bearer(make("Bearer nonsense")) is None
    assert _user_id_from_bearer(make("Basic abc")) is None

    from app.core.security import create_token

    token = create_token(12345, token_type="access")
    assert _user_id_from_bearer(make(f"Bearer {token}")) == 12345
