"""Sliding-window rate limits per user, IP and device.

Uses fixed windows in Redis (`INCR` + `EXPIRE`) which is atomic and cheap.
Limits are intentionally generous for reads and tight for auth/money actions.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from app.core.seclayer import store

logger = logging.getLogger(__name__)

KEY_PREFIX = "kb:rl:"


@dataclass(frozen=True)
class Limit:
    scope: str
    max_requests: int
    window_seconds: int

    def key(self, identity: str, bucket: Optional[int] = None) -> str:
        if bucket is None:
            import time

            bucket = int(time.time()) // self.window_seconds
        return f"{KEY_PREFIX}{self.scope}:{identity}:{bucket}"


# ---- profiles -------------------------------------------------------------
AUTH = Limit("auth", 8, 60)            # initData exchange
REFRESH = Limit("refresh", 20, 60)
READ = Limit("read", 240, 60)          # catalogue, profile
SEARCH = Limit("search", 60, 60)
MONEY = Limit("money", 15, 300)        # top-up, receipts, subscription
UPLOAD = Limit("upload", 10, 300)
ADMIN = Limit("admin", 120, 60)
STEPUP = Limit("stepup", 6, 300)


class RateLimited(Exception):
    """Raised when a limit is exceeded; carries the retry delay."""

    def __init__(self, scope: str, retry_after: int) -> None:
        self.scope = scope
        self.retry_after = max(1, int(retry_after))
        super().__init__(f"rate limit exceeded for {scope}")


async def hit(limit: Limit, identity: str) -> int:
    """Register one request and return the new count for this window."""
    if not identity:
        identity = "anonymous"
    return await store.increment(limit.key(identity), limit.window_seconds)


async def check(limit: Limit, identity: str) -> None:
    """Raise :class:`RateLimited` when the caller is over the limit."""
    count = await hit(limit, identity)
    if count > limit.max_requests:
        # seconds left in the current window
        import time

        window = limit.window_seconds
        left = window - (int(time.time()) % window)
        logger.info(
            "Rate limit hit: scope=%s identity=%s count=%s/%s",
            limit.scope,
            identity[:24],
            count,
            limit.max_requests,
        )
        raise RateLimited(limit.scope, left)


async def check_many(limit: Limit, identities: list[str]) -> None:
    """Apply one limit to several identities (e.g. user + ip + device)."""
    for identity in identities:
        if identity:
            await check(limit, identity)


async def remaining(limit: Limit, identity: str) -> int:
    raw = await store.get_value(limit.key(identity))
    used = int(raw) if raw and raw.isdigit() else 0
    return max(0, limit.max_requests - used)
