#!/usr/bin/env python3
"""Verify the Telegram bot token stored on the server; prints getMe only."""
from __future__ import annotations

import json
import sys
import warnings

import httpx

warnings.filterwarnings("ignore")

TOKEN = sys.argv[1] if len(sys.argv) > 1 else ""

if not TOKEN:
    print("usage: python scripts/check_bot_token.py <token>")
    raise SystemExit(2)

print(f"token length: {len(TOKEN)}")

try:
    with httpx.Client(timeout=20) as c:
        r = c.get(f"https://api.telegram.org/bot{TOKEN}/getMe")
        data = r.json()
        print("status:", r.status_code)
        if data.get("ok"):
            u = data["result"]
            print(f"OK  @{u['username']}  id={u['id']}  name={u.get('first_name')}")
        else:
            print("FAIL", json.dumps(data, ensure_ascii=False))
except Exception as exc:  # noqa: BLE001
    print("ERROR", type(exc).__name__, exc)
