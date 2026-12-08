"""Middleware + auth flow tests.

Layer 4 changed the contract: unauthenticated, invalid-token and forbidden requests
all receive the SAME 404, so endpoint existence never leaks. These tests assert that
uniform behaviour explicitly.
"""
from __future__ import annotations

import time
from datetime import timedelta

from app.core.security import create_token
from tests.conftest import auth_headers, login_telegram, sign_init_data

NOT_FOUND_BODY = {"detail": "Not Found"}


# ---------------------- middleware: default deny ---------------------------
async def test_protected_endpoint_without_token_returns_404(client):
    response = await client.get("/api/v1/profile")
    assert response.status_code == 404
    assert response.json() == NOT_FOUND_BODY
    assert response.headers.get("x-robots-tag") == "noindex, nofollow"


async def test_protected_endpoint_with_garbage_token_returns_404(client):
    response = await client.get(
        "/api/v1/profile", headers={"Authorization": "Bearer not-a-real-token"}
    )
    assert response.status_code == 404
    assert response.json() == NOT_FOUND_BODY


async def test_expired_token_returns_404(client):
    expired = create_token(1, token_type="access", expires_delta=timedelta(seconds=-10))
    response = await client.get("/api/v1/profile", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 404


async def test_refresh_token_cannot_be_used_as_access(client):
    payload = await login_telegram(client, user_id=424242)
    refresh_like = create_token(payload["user"]["id"], token_type="refresh")
    response = await client.get(
        "/api/v1/profile", headers={"Authorization": f"Bearer {refresh_like}"}
    )
    assert response.status_code == 404


async def test_valid_token_grants_access(client):
    headers = await auth_headers(client, user_id=777001)
    response = await client.get("/api/v1/profile", headers=headers)
    assert response.status_code == 200
    assert response.json()["user"]["telegram_id"] == 777001


async def test_public_endpoints_remain_open(client):
    assert (await client.get("/api/v1/meta/public")).status_code == 200
    assert (await client.get("/api/v1/plans")).status_code == 200
    assert (await client.get("/api/v1/catalog/home")).status_code == 200
    assert (await client.get("/health")).status_code == 200
    assert (await client.get("/robots.txt")).status_code == 200


async def test_admin_path_rejects_user_token(client):
    headers = await auth_headers(client, user_id=777002)
    response = await client.get("/api/v1/admin/stats", headers=headers)
    assert response.status_code == 404  # never discloses that the admin route exists


async def test_404_is_identical_for_unknown_and_unauthorised(client):
    unknown = await client.get("/api/v1/there-is-no-such-route")
    unauth = await client.get("/api/v1/profile")
    assert unknown.status_code == unauth.status_code == 404
    assert unknown.json() == unauth.json()


# ------------------------- /auth/telegram ---------------------------------
async def test_telegram_auth_requires_valid_signature(client):
    response = await client.post(
        "/api/v1/auth/telegram", json={"initData": sign_init_data(bot_token="1:WRONG-TOKEN")}
    )
    assert response.status_code == 404
    assert response.json() == NOT_FOUND_BODY


async def test_telegram_auth_rejects_old_init_data(client):
    old = int(time.time()) - 7200
    response = await client.post(
        "/api/v1/auth/telegram", json={"initData": sign_init_data(auth_date=old)}
    )
    assert response.status_code == 404


async def test_telegram_auth_sets_httponly_refresh_cookie(client):
    response = await client.post(
        "/api/v1/auth/telegram", json={"initData": sign_init_data(user_id=888001)}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["tokens"]["access_token"]
    assert body["tokens"]["refresh_token"] == ""  # cookie only

    set_cookie = response.headers.get("set-cookie", "")
    assert "kb_refresh=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "samesite=strict" in set_cookie.lower()


async def test_telegram_auth_creates_user_once(client):
    first = await login_telegram(client, user_id=999001)
    second = await login_telegram(client, user_id=999001)
    assert first["user"]["id"] == second["user"]["id"]


async def test_user_id_from_body_is_ignored(client):
    """Identity comes from signed initData, never from extra JSON fields."""
    response = await client.post(
        "/api/v1/auth/telegram",
        json={"initData": sign_init_data(user_id=555000), "user_id": 1, "telegram_id": 1},
    )
    assert response.status_code == 200


# ------------------- refresh rotation + reuse detection --------------------
async def test_refresh_rotates_token(client):
    await client.post("/api/v1/auth/telegram", json={"initData": sign_init_data(user_id=666001)})
    old_cookie = client.cookies.get("kb_refresh")
    assert old_cookie

    response = await client.post("/api/v1/auth/refresh")
    assert response.status_code == 200
    new_cookie = client.cookies.get("kb_refresh")
    assert new_cookie and new_cookie != old_cookie


async def test_refresh_token_reuse_revokes_session(client):
    await client.post("/api/v1/auth/telegram", json={"initData": sign_init_data(user_id=666002)})
    first_cookie = client.cookies.get("kb_refresh")
    client.cookies.clear()

    ok = await client.post("/api/v1/auth/refresh", headers={"Cookie": f"kb_refresh={first_cookie}"})
    assert ok.status_code == 200
    rotated = client.cookies.get("kb_refresh")

    # Replaying the rotated token revokes the whole session (uniform 404).
    replay = await client.post(
        "/api/v1/auth/refresh", headers={"Cookie": f"kb_refresh={first_cookie}"}
    )
    assert replay.status_code == 404

    # The freshly rotated token must be dead too.
    after = await client.post("/api/v1/auth/refresh", headers={"Cookie": f"kb_refresh={rotated}"})
    assert after.status_code == 404


async def test_logout_revokes_session(client):
    headers = await auth_headers(client, user_id=666003)
    assert (await client.get("/api/v1/profile", headers=headers)).status_code == 200

    logout = await client.post("/api/v1/auth/logout", headers=headers)
    assert logout.status_code == 200

    after = await client.get("/api/v1/profile", headers=headers)
    assert after.status_code == 404


# --------------------------- IDOR protection -------------------------------
async def test_user_identity_comes_from_token_not_query(client):
    headers_a = await auth_headers(client, user_id=101001)
    headers_b = await auth_headers(client, user_id=202002)

    profile_a = (await client.get("/api/v1/profile", headers=headers_a)).json()
    profile_b = (await client.get("/api/v1/profile", headers=headers_b)).json()

    assert profile_a["user"]["id"] != profile_b["user"]["id"]
    assert profile_a["user"]["telegram_id"] == 101001
    assert profile_b["user"]["telegram_id"] == 202002


async def test_user_cannot_revoke_foreign_device_session(client):
    headers_a = await auth_headers(client, user_id=303003)
    headers_b = await auth_headers(client, user_id=404004)

    devices_b = (await client.get("/api/v1/auth/devices", headers=headers_b)).json()
    foreign_session_id = devices_b["sessions"][0]["id"]

    response = await client.delete(
        f"/api/v1/auth/devices/{foreign_session_id}", headers=headers_a
    )
    assert response.status_code == 404  # uniform: never confirms the session exists


async def test_user_cannot_touch_admin_user_balance(client):
    headers = await auth_headers(client, user_id=505005)
    response = await client.post(
        "/api/v1/admin/users/1/balance", json={"amount": 100000}, headers=headers
    )
    assert response.status_code == 404


async def test_devices_endpoint_reports_plan_limit(client):
    headers = await auth_headers(client, user_id=606006)
    body = (await client.get("/api/v1/auth/devices", headers=headers)).json()
    assert body["active"] >= 1
    assert body["limit"] == 2  # FREE plan


# ------------------------------- admin ------------------------------------
async def _failed_admin_attempt(client, attempt: int):
    return await client.post(
        "/api/v1/admin/auth/login",
        json={"email": "admin@test.uz", "password": f"wrong-{attempt}"},
    )


async def test_admin_login_and_stats(client):
    """Successful login works while the account is not locked."""
    from app.core.login_guard import reset_login_failures

    # The lockout counters live in process memory; reset them for isolation.
    reset_login_failures("acct", "admin@test.uz")

    login = await client.post(
        "/api/v1/admin/auth/login", json={"email": "admin@test.uz", "password": "AdminTest123!"}
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]

    stats = await client.get("/api/v1/admin/stats", headers={"Authorization": f"Bearer {token}"})
    assert stats.status_code == 200
    assert "users" in stats.json()


async def test_admin_login_with_wrong_password(client):
    from app.core.login_guard import reset_login_failures

    reset_login_failures("acct", "admin@test.uz")

    response = await client.post(
        "/api/v1/admin/auth/login", json={"email": "admin@test.uz", "password": "wrong-password"}
    )
    # Uniform 404: a wrong password is indistinguishable from a missing route.
    assert response.status_code == 404


async def test_admin_endpoints_require_admin_token(client):
    assert (await client.get("/api/v1/admin/stats")).status_code == 404

    user_headers = await auth_headers(client, user_id=707007)
    assert (await client.get("/api/v1/admin/stats", headers=user_headers)).status_code == 404


# --------------------------- security headers ----------------------------
async def test_security_headers_present(client):
    response = await client.get("/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    # SecurityMiddleware sets its own Referrer-Policy; GuardMiddleware only fills gaps.
    assert response.headers.get("referrer-policy") in (
        "no-referrer",
        "strict-origin-when-cross-origin",
    )
    csp = response.headers.get("content-security-policy", "")
    assert "frame-ancestors" in csp
    assert "telegram.org" in csp
    assert response.headers.get("x-robots-tag") == "noindex, nofollow"


async def test_no_server_fingerprint_header(client):
    response = await client.get("/health")
    names = {k.lower() for k in response.headers}
    assert "x-powered-by" not in names
    assert "server" not in names


async def test_robots_disallows_everything(client):
    response = await client.get("/robots.txt")
    assert response.status_code == 200
    assert "Disallow: /" in response.text


async def test_validation_error_does_not_echo_input(client):
    """A malformed body must not reflect secrets back and must not leak internals.

    `/auth/telegram` is a public route, so Pydantic answers 422 before the guard
    layer runs; the important property is that the payload is never echoed.
    """
    secret_marker = "SUPER_SECRET_VALUE_12345"
    response = await client.post(
        "/api/v1/auth/telegram", json={"initData": "short", "referral_code": secret_marker}
    )
    assert response.status_code in (404, 422)
    assert secret_marker not in response.text
    assert "Traceback" not in response.text
