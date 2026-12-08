"""One-time step-up confirmation through the Telegram bot.

Money and security actions (top-up approval, withdrawal, settings change) must
be confirmed by the account owner inside Telegram, not by whoever holds an
access token.

Flow
----
1. ``request_confirmation`` creates a random token (TTL 60 s) and sends the
   user an inline keyboard: ``[✅ Tasdiqlash] [❌ Bekor qilish]``.
2. The bot's callback handler calls ``resolve`` with the token and the choice.
3. ``consume`` verifies the token once and returns the stored action payload.

Tokens live in Redis, so any worker can resolve them.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Optional

import httpx

from app.core.config import settings
from app.core.seclayer import store

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "kb:stepup:"
TOKEN_TTL_SECONDS = 60
CALLBACK_PREFIX = "kbstep"


def _key(token: str) -> str:
    return TOKEN_PREFIX + hashlib.sha256(token.encode()).hexdigest()[:40]


@dataclass
class StepUpRequest:
    token: str
    user_id: int
    action: str
    chat_id: Optional[int] = None
    sent: bool = False


def _make_token() -> str:
    return secrets.token_urlsafe(24)


async def _send_telegram(chat_id: int, text: str, token: str) -> bool:
    """Send the confirmation prompt. Returns True when Telegram accepted it."""
    bot_token = (settings.BOT_TOKEN or "").strip()
    if not bot_token or not chat_id:
        return False

    keyboard = {
        "inline_keyboard": [[
            {"text": "✅ Tasdiqlash", "callback_data": f"{CALLBACK_PREFIX}:ok:{token}"},
            {"text": "❌ Bekor qilish", "callback_data": f"{CALLBACK_PREFIX}:no:{token}"},
        ]]
    }

    try:
        async with httpx.AsyncClient(timeout=12) as client:
            resp = await client.post(
                f"{settings.TELEGRAM_API_BASE}/bot{bot_token}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "reply_markup": keyboard,
                },
            )
            if resp.status_code != 200:
                logger.warning("stepup sendMessage failed: %s", resp.status_code)
                return False
            return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("stepup sendMessage error: %s", type(exc).__name__)
        return False


async def request_confirmation(
    *,
    user_id: int,
    chat_id: Optional[int],
    action: str,
    description: str,
) -> StepUpRequest:
    """Create a one-time confirmation and try to deliver it via the bot."""
    token = _make_token()
    payload = {
        "user_id": int(user_id),
        "action": action,
        "created": int(time.time()),
    }
    await store.set_if_absent(_key(token), json.dumps(payload), TOKEN_TTL_SECONDS)

    text = (
        "🔐 <b>Amalni tasdiqlang</b>\n\n"
        f"{description}\n\n"
        f"<i>Kod {TOKEN_TTL_SECONDS} soniya amal qiladi.</i>"
    )
    sent = await _send_telegram(int(chat_id), text, token) if chat_id else False

    return StepUpRequest(token=token, user_id=user_id, action=action, chat_id=chat_id, sent=sent)


async def resolve(token: str, approved: bool) -> Optional[dict]:
    """Record the user's answer. Returns the stored payload on success."""
    raw = await store.get_value(_key(token))
    if raw is None:
        logger.info("stepup resolve: unknown or expired token")
        return None

    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None

    payload["approved"] = bool(approved)
    payload["resolved_at"] = int(time.time())

    # Re-store briefly so `consume` can read the answer exactly once.
    await store.set_if_absent(_key(token) + ":result", json.dumps(payload), 90)
    await store.forget(_key(token))
    return payload


async def consume(token: str, *, user_id: int, action: str) -> Optional[dict]:
    """Verify the confirmation once and return it. None = not approved/expired."""
    raw = await store.get_value(_key(token) + ":result")
    if raw is None:
        return None

    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None

    if not payload.get("approved"):
        return None
    if int(payload.get("user_id", 0)) != int(user_id):
        logger.warning("stepup consume: user mismatch")
        return None
    if payload.get("action") != action:
        logger.warning("stepup consume: action mismatch")
        return None

    await store.forget(_key(token) + ":result")
    return payload


def parse_callback(data: str) -> Optional[tuple[str, bool, str]]:
    """Parse ``kbstep:ok:<token>`` from a Telegram callback button."""
    parts = (data or "").split(":")
    if len(parts) != 3 or parts[0] != CALLBACK_PREFIX or parts[1] not in ("ok", "no"):
        return None
    return parts[2], parts[1] == "ok", parts[1]
