"""Live end-to-end check against a running server (used for manual verification).

Usage:
    python scripts/live_check.py [http://127.0.0.1:8000]

Signs initData with the configured BOT_TOKEN (like Telegram does), authenticates,
and verifies that protected endpoints behave correctly.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sys
import time
from urllib.parse import urlencode

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
API = f"{BASE}/api/v1"


def sign_init_data(bot_token: str, user_id: int, username: str = "live_check") -> str:
    user = json.dumps(
        {"id": user_id, "username": username, "first_name": "Live", "language_code": "uz"},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    pairs = {
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": user,
        "auth_date": str(int(time.time())),
    }
    check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs)


def main() -> int:
    # Allow running from the repo root or the backend folder.
    import os
    from pathlib import Path

    backend_dir = Path(__file__).resolve().parent.parent / "backend"
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
    os.chdir(backend_dir)  # so the relative SQLite path in .env resolves

    from app.core.config import settings

    if not settings.BOT_TOKEN:
        print("BOT_TOKEN is empty in .env — cannot sign initData")
        return 2

    print(f"Target API: {API}")
    failures = 0

    def check(label: str, condition: bool, detail: str = "") -> None:
        nonlocal failures
        status = "PASS" if condition else "FAIL"
        if not condition:
            failures += 1
        print(f"  [{status}] {label} {detail}")

    with httpx.Client(timeout=20) as client:
        print("\n1) Default-deny")
        r = client.get(f"{API}/profile")
        check("no token -> 401", r.status_code == 401, f"({r.status_code})")
        check("generic message", r.json().get("code") == "unauthorized", r.text[:80])

        r = client.get(f"{API}/profile", headers={"Authorization": "Bearer nope"})
        check("bad token -> 401", r.status_code == 401, f"({r.status_code})")

        print("\n2) Public endpoints")
        r = client.get(f"{API}/meta/public")
        check("meta public -> 200", r.status_code == 200, f"({r.status_code})")
        check("telegram_only flag", r.json().get("telegram_only") is True)
        r = client.get(f"{API}/health")
        check("health -> 200", r.status_code == 200, f"({r.status_code})")
        r = client.get(f"{API}/catalog/home")
        check("catalog home -> 200", r.status_code == 200, f"({r.status_code})")

        print("\n3) initData rejection")
        r = client.post(f"{API}/auth/telegram", json={"initData": "auth_date=1&user=%7B%22id%22%3A9%7D&hash=bad"})
        check("forged signature -> 401", r.status_code == 401, f"({r.status_code})")

        old = sign_init_data(settings.BOT_TOKEN, 424242)
        old_pairs = dict(pair.split("=", 1) for pair in old.split("&"))
        old_pairs["auth_date"] = str(int(time.time()) - 7200)
        check_str = "\n".join(f"{k}={old_pairs[k]}" for k in sorted(k for k in old_pairs if k != "hash"))
        secret = hmac.new(b"WebAppData", settings.BOT_TOKEN.encode(), hashlib.sha256).digest()
        old_pairs["hash"] = hmac.new(secret, check_str.encode(), hashlib.sha256).hexdigest()
        r = client.post(f"{API}/auth/telegram", json={"initData": urlencode(old_pairs)})
        check("expired auth_date -> 401", r.status_code == 401, f"({r.status_code})")

        print("\n4) Successful Telegram auth")
        init_data = sign_init_data(settings.BOT_TOKEN, 424242)
        r = client.post(f"{API}/auth/telegram", json={"initData": init_data, "device_name": "live-check"})
        if r.status_code != 200:
            print(f"  [FAIL] auth failed: {r.status_code} {r.text[:300]}")
            return 1
        payload = r.json()
        token = payload["tokens"]["access_token"]
        check("access token issued", bool(token))
        check("refresh token NOT in body", payload["tokens"]["refresh_token"] == "")
        check("refresh cookie set", "kb_refresh" in r.headers.get("set-cookie", ""))
        check("cookie is HttpOnly", "HttpOnly" in r.headers.get("set-cookie", ""))

        headers = {"Authorization": f"Bearer {token}"}
        r = client.get(f"{API}/profile", headers=headers)
        check("profile with token -> 200", r.status_code == 200, f"({r.status_code})")
        me_id = r.json()["user"]["telegram_id"] if r.status_code == 200 else None
        check("identity from initData", me_id == 424242, f"({me_id})")

        print("\n5) Authorization boundaries")
        r = client.get(f"{API}/admin/stats", headers=headers)
        check("user token on admin path -> 403", r.status_code == 403, f"({r.status_code})")

        print("\n6) Refresh rotation + reuse")
        cookie = client.cookies.get("kb_refresh")
        r1 = client.post(f"{API}/auth/refresh")
        check("refresh -> 200", r1.status_code == 200, f"({r1.status_code})")
        r2 = client.post(f"{API}/auth/refresh", headers={"Cookie": f"kb_refresh={cookie}"})
        check("replayed token -> 401", r2.status_code == 401, f"({r2.status_code})")

    summary = "ALL CHECKS PASSED" if failures == 0 else f"{failures} CHECK(S) FAILED"
    print("\n" + summary)
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
