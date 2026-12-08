"""One-time signed WebApp links (Layer 1b).

Each bot button press mints:

    payload = base64url(json{uid, exp, nonce}) + "." + hmac_sha256(payload, LINK_SIGNING_KEY)

The nonce is stored with a TTL and consumed atomically on first use, so a forwarded
link is useless. `LINK_SIGNING_KEY_OLD` is accepted for verification during rotation.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

DEFAULT_TTL = 300  # seconds
_NONCE_MEMORY: dict = {}


def _prune_memory() -> None:
    if len(_NONCE_MEMORY) < 2000:
        return
    now = time.time()
    for key, expiry in list(_NONCE_MEMORY.items()):
        if expiry <= now:
            _NONCE_MEMORY.pop(key, None)


class NonceStore:
    """Consume-once nonce storage with TTL (Redis when available)."""

    def __init__(self) -> None:
        self._redis = None
        self._redis_checked = False

    def _client(self):
        if self._redis_checked:
            return self._redis
        self._redis_checked = True
        if not settings.REDIS_URL:
            return None
        try:
            import redis.asyncio as aioredis

            self._redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        except Exception:  # pragma: no cover - optional dependency
            logger.warning("Redis unavailable; using in-process nonce store")
            self._redis = None
        return self._redis

    async def store(self, nonce: str, ttl: int) -> None:
        client = self._client()
        if client is not None:
            await client.set(f"wlink:{nonce}", "1", ex=ttl, nx=True)
            return
        _prune_memory()
        _NONCE_MEMORY[nonce] = time.time() + ttl

    async def consume(self, nonce: str) -> bool:
        """Return True exactly once per nonce (atomic with Redis)."""
        client = self._client()
        if client is not None:
            key = f"wlink:{nonce}"
            getdel = getattr(client, "getdel", None)
            if getdel is not None:
                return await getdel(key) is not None
            value = await client.get(key)
            if value is not None:
                await client.delete(key)
            return value is not None

        _prune_memory()
        expiry = _NONCE_MEMORY.pop(nonce, None)
        return expiry is not None and expiry > time.time()


nonce_store = NonceStore()


def _keys() -> list:
    keys = []
    if settings.LINK_SIGNING_KEY:
        keys.append(settings.LINK_SIGNING_KEY.encode())
    if settings.LINK_SIGNING_KEY_OLD:
        keys.append(settings.LINK_SIGNING_KEY_OLD.encode())
    return keys


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _sign(payload_b64: str, key: bytes) -> str:
    return _b64(hmac.new(key, payload_b64.encode(), hashlib.sha256).digest())


async def create_webapp_link(user_id: int, *, ttl: Optional[int] = None) -> str:
    """Mint a one-time signed token for a WebApp URL."""
    if not settings.LINK_SIGNING_KEY:
        raise RuntimeError("LINK_SIGNING_KEY is not configured")

    ttl = ttl or settings.WEBAPP_LINK_TTL_SECONDS or DEFAULT_TTL
    nonce = secrets.token_urlsafe(16)  # 128 bit of entropy
    payload = {"uid": int(user_id), "exp": int(time.time()) + ttl, "nonce": nonce}
    payload_b64 = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())

    await nonce_store.store(nonce, ttl)
    return f"{payload_b64}.{_sign(payload_b64, _keys()[0])}"


def parse_webapp_link(token: str) -> Optional[dict]:
    """Verify signature + expiry. Returns the payload or None (never raises)."""
    if not token or not isinstance(token, str) or len(token) > 512:
        logger.info("webapp link rejected: empty or oversized")
        return None
    if "." not in token:
        logger.info("webapp link rejected: malformed")
        return None

    keys = _keys()
    if not keys:
        logger.error("LINK_SIGNING_KEY is not configured; all links rejected")
        return None

    payload_b64, _, signature = token.partition(".")
    expected = _sign(payload_b64, keys[0])
    matched = hmac.compare_digest(signature, expected)
    if not matched:
        # Rotation window: accept a link signed with the previous key.
        for key in keys[1:]:
            if hmac.compare_digest(signature, _sign(payload_b64, key)):
                matched = True
                break
    if not matched:
        logger.info("webapp link rejected: bad signature")
        return None

    try:
        payload = json.loads(_unb64(payload_b64))
    except (ValueError, TypeError):
        logger.info("webapp link rejected: undecodable payload")
        return None

    if not isinstance(payload, dict) or set(payload) != {"uid", "exp", "nonce"}:
        logger.info("webapp link rejected: unexpected fields")
        return None
    if not isinstance(payload["uid"], int) or not isinstance(payload["exp"], int):
        return None
    if not isinstance(payload["nonce"], str) or len(payload["nonce"]) < 16:
        return None
    if payload["exp"] < int(time.time()):
        logger.info("webapp link rejected: expired")
        return None

    return payload


async def claim_webapp_link(token: str) -> Optional[dict]:
    """Verify *and* consume a link; returns the payload on first use only."""
    payload = parse_webapp_link(token)
    if payload is None:
        return None
    if not await nonce_store.consume(payload["nonce"]):
        logger.info("webapp link rejected: nonce already used")
        return None
    return payload


async def verify_link_for_user(token: str, init_data_user_id: int) -> Optional[dict]:
    """The link's uid must match the identity proven by initData (IDOR guard)."""
    payload = await claim_webapp_link(token)
    if payload is None:
        return None
    if int(payload["uid"]) != int(init_data_user_id):
        logger.warning(
            "webapp link uid mismatch: link=%s initData=%s", payload["uid"], init_data_user_id
        )
        return None
    return payload

    return _b64(hmac.new(key, payload_b64.encode(), hashlib.sha256).digest())
