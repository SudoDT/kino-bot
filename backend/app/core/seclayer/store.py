"""Shared async Redis client with a graceful in-process fallback.

The security layer must never crash when Redis is down: it degrades to an
in-process store and logs a warning. That keeps the app usable while still
preferring the shared, atomic Redis path.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

_client: Any = None
_checked = False
_lock: Optional[asyncio.Lock] = None
_loop_id: Optional[int] = None


def _current_loop_id() -> Optional[int]:
    try:
        return id(asyncio.get_running_loop())
    except RuntimeError:
        return None


def _reset_if_loop_changed() -> None:
    """Drop a client bound to a closed event loop.

    The Redis client keeps an internal pool tied to the loop that created it.
    Reusing it from a different loop raises ``RuntimeError: Event loop is closed``.
    Production runs one loop per worker so this never triggers, but test suites
    and ``asyncio.run()`` calls do change loops.
    """
    global _client, _checked, _lock, _loop_id

    current = _current_loop_id()
    if current is None:
        return
    if _loop_id is not None and _loop_id != current:
        _client = None
        _checked = False
        _lock = None
    _loop_id = current


async def _redis():
    global _client, _checked, _lock

    _reset_if_loop_changed()

    if _checked:
        return _client

    if _lock is None:
        _lock = asyncio.Lock()

    async with _lock:
        if _checked:
            return _client
        _checked = True

        if not settings.REDIS_URL:
            logger.info("Redis not configured; security layer uses in-process state")
            _client = None
            return None

        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=3,
                socket_timeout=3,
                health_check_interval=30,
            )
            await client.ping()
            _client = client
            logger.info("Security layer connected to Redis")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis unavailable for security layer: %s", type(exc).__name__)
            _client = None

    return _client


# ---------------------------------------------------------------------------
# in-process fallback (single worker only)
# ---------------------------------------------------------------------------
class _MemoryStore:
    """Minimal TTL map used when Redis is unavailable."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float]] = {}
        self._lock = asyncio.Lock()

    def _sweep(self) -> None:
        now = time.time()
        if len(self._data) < 5000:
            return
        for key, (_value, expiry) in list(self._data.items()):
            if expiry <= now:
                self._data.pop(key, None)

    async def set(self, key: str, value: str, ttl: int, *, nx: bool = False) -> bool:
        async with self._lock:
            self._sweep()
            now = time.time()
            existing = self._data.get(key)
            if nx and existing is not None and existing[1] > now:
                return False
            self._data[key] = (str(value), now + ttl)
            return True

    async def get(self, key: str) -> Optional[str]:
        async with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            value, expiry = entry
            if expiry <= time.time():
                self._data.pop(key, None)
                return None
            return value

    async def incr(self, key: str, ttl: int) -> int:
        async with self._lock:
            now = time.time()
            value, expiry = self._data.get(key, ("0", now + ttl))
            if expiry <= now:
                value, expiry = "0", now + ttl
            count = int(value) + 1
            self._data[key] = (str(count), expiry)
            return count

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._data.pop(key, None)


_memory = _MemoryStore()


# ---------------------------------------------------------------------------
# public helpers
# ---------------------------------------------------------------------------
async def set_if_absent(key: str, value: str, ttl: int) -> bool:
    """Atomically set `key` only when absent. True = this call won the race."""
    client = await _redis()
    if client is not None:
        try:
            return bool(await client.set(key, value, ex=ttl, nx=True))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis SETNX failed (%s); falling back to memory", type(exc).__name__)
    return await _memory.set(key, value, ttl, nx=True)


async def get_value(key: str) -> Optional[str]:
    client = await _redis()
    if client is not None:
        try:
            return await client.get(key)
        except Exception:  # noqa: BLE001
            pass
    return await _memory.get(key)


async def increment(key: str, ttl: int) -> int:
    """Increment a counter that expires after `ttl` seconds."""
    client = await _redis()
    if client is not None:
        try:
            count = await client.incr(key)
            if count == 1:
                await client.expire(key, ttl)
            return int(count)
        except Exception:  # noqa: BLE001
            pass
    return await _memory.incr(key, ttl)


async def forget(key: str) -> None:
    client = await _redis()
    if client is not None:
        try:
            await client.delete(key)
            return
        except Exception:  # noqa: BLE001
            pass
    await _memory.delete(key)


async def redis_available() -> bool:
    return (await _redis()) is not None
