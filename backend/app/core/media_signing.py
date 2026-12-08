"""Layer 3: signed media URLs.

Every media URL is `path?exp=<ts>&sig=<hmac>` where

    sig = HMAC-SHA256(MEDIA_SIGNING_KEY, f"{path}:{exp}")

Properties that matter for playback:
  * one signature per **file**, not per byte range, so `Range` seeking keeps working
  * the TTL (default 600 s) is longer than a viewing session; the client refreshes it
  * **not** bound to the IP (mobile networks change IP mid-stream)
  * invalid/expired signatures produce the same uniform 404
  * `MEDIA_SIGNING_KEY_OLD` is accepted during a key rollover

Nginx can verify the same scheme with `secure_link` (MD5-based, see deploy/nginx).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Optional
from urllib.parse import quote, urlencode

from app.core.config import settings

logger = logging.getLogger(__name__)


def _keys() -> list:
    keys = []
    if settings.MEDIA_SIGNING_KEY:
        keys.append(settings.MEDIA_SIGNING_KEY.encode())
    if settings.MEDIA_SIGNING_KEY_OLD:
        keys.append(settings.MEDIA_SIGNING_KEY_OLD.encode())
    return keys


def _signature(path: str, exp: int, key: bytes) -> str:
    message = f"{path}:{exp}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def signing_enabled() -> bool:
    return bool(settings.MEDIA_SIGNING_KEY)


def sign_media_path(path: str, *, ttl: Optional[int] = None) -> str:
    """Return `path?exp=..&sig=..` for a relative media path.

    When no key is configured (local development) the path is returned unchanged so
    the developer keeps working, and a warning is logged once.
    """
    if not signing_enabled():
        return path

    keys = _keys()
    ttl = ttl or settings.MEDIA_URL_TTL_SECONDS
    exp = int(time.time()) + ttl
    sig = _signature(path, exp, keys[0])
    return f"{path}?{urlencode({'exp': exp, 'sig': sig})}"


def verify_media_request(path: str, exp: Optional[str], sig: Optional[str]) -> bool:
    """Verify a media signature. Never raises; logs only the path."""
    if not signing_enabled():
        return True

    if not exp or not sig:
        logger.info("media signature missing for %s", path)
        return False
    try:
        exp_int = int(exp)
    except (TypeError, ValueError):
        logger.info("media signature has a non-numeric exp for %s", path)
        return False

    if exp_int < int(time.time()):
        logger.info("media signature expired for %s", path)
        return False

    for key in _keys():
        if hmac.compare_digest(sig, _signature(path, exp_int, key)):
            return True

    logger.info("media signature invalid for %s", path)
    return False


def absolute_media_url(base_url: str, relative_path: Optional[str], *, ttl: Optional[int] = None) -> Optional[str]:
    """Build a fully-qualified signed URL (used for posters/ads in the API)."""
    if not relative_path:
        return None
    cleaned = relative_path.replace("\\", "/").lstrip("/")
    full_path = f"{settings.MEDIA_URL_PREFIX}/{quote(cleaned)}"
    signed = sign_media_path(full_path, ttl=ttl)
    return f"{base_url.rstrip('/')}{signed}"
