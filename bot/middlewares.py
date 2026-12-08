"""Anti-flood middleware: per-user token bucket.

A single user cannot flood the bot with hundreds of updates per second, which
would otherwise burn the Telegram API quota and block legitimate users.
Admins (immutable numeric ids from `ADMIN_TELEGRAM_IDS`) are exempt.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from config import bot_settings

logger = logging.getLogger(__name__)


class ThrottlingMiddleware(BaseMiddleware):
    def __init__(self, rate: float | None = None, burst: int | None = None) -> None:
        self.rate = rate if rate is not None else bot_settings.THROTTLE_RATE
        self.burst = burst if burst is not None else bot_settings.THROTTLE_BURST
        # user_id -> (tokens, last_refill_ts)
        self._buckets: Dict[int, tuple[float, float]] = {}
        self._warned: Dict[int, float] = {}

    def _allow(self, user_id: int) -> bool:
        now = time.monotonic()
        tokens, last = self._buckets.get(user_id, (float(self.burst), now))
        tokens = min(self.burst, tokens + (now - last) * (1 / self.rate if self.rate else 1000))
        if tokens < 1:
            self._buckets[user_id] = (tokens, now)
            return False
        self._buckets[user_id] = (tokens - 1, now)
        return True

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        if user.id in bot_settings.ADMIN_TELEGRAM_IDS:
            return await handler(event, data)

        if not self._allow(user.id):
            now = time.monotonic()
            # Warn at most once every 10 seconds so the warning itself is not spam.
            if now - self._warned.get(user.id, 0) > 10:
                self._warned[user.id] = now
                logger.info("Throttled user %s", user.id)
                try:
                    if isinstance(event, CallbackQuery):
                        await event.answer("Juda ko'p so'rov. Birozdan so'ng urinib ko'ring.", show_alert=True)
                    elif isinstance(event, Message):
                        await event.answer("⏳ Juda ko'p so'rov. Iltimos, biroz kuting.")
                except Exception as exc:  # never let a warning break the loop
                    logger.debug("Throttle notice failed: %s", exc)
            return None

        return await handler(event, data)
