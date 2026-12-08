"""Rotating signing keys (keyring) — our own crypto, no third parties.

Why a keyring
-------------
A single `SECRET_KEY` means one leak compromises every past and future token.
This module keeps an **ordered set** of keys:

    kid (key id)  derived from the key itself → JWT header carries it
    primary       the only key used to *sign*
    accepted      primary + previous keys, used only to *verify*

Rotation therefore needs no downtime:

1. operator adds a new key with :func:`rotate` (or sets `SECRET_KEY_NEXT`)
2. new tokens are signed with it immediately
3. tokens signed with older keys stay valid until they expire
4. `SECRET_KEY_OLD` can be dropped once the longest TTL has passed

Storage
-------
Keys live in `SECRET_KEY` (primary), `SECRET_KEY_NEXT` (staged),
`SECRET_KEY_OLD` (still accepted) and `SECRET_KEY_RING` (comma-separated list
for a longer chain). Nothing is written to disk by this module — the operator
owns the secret store.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Dict, List, Optional, Tuple

from app.core.config import settings

logger = logging.getLogger(__name__)

MIN_KEY_LENGTH = 32


def _kid(key: str) -> str:
    """Stable, non-reversible key id: first 16 hex chars of SHA-256."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _normalise(raw: Optional[str]) -> str:
    return (raw or "").strip()


def all_keys() -> List[Tuple[str, str]]:
    """Ordered ``(kid, key)`` pairs. The first entry is the signing key."""
    seen: Dict[str, str] = {}

    def add(raw: Optional[str]) -> None:
        key = _normalise(raw)
        if len(key) < MIN_KEY_LENGTH:
            return
        kid = _kid(key)
        if kid not in seen:
            seen[kid] = key

    # ring first (may contain several), then explicit slots
    for part in (settings.SECRET_KEY_RING or "").split(","):
        add(part)
    add(settings.SECRET_KEY)
    add(settings.SECRET_KEY_NEXT)
    add(settings.SECRET_KEY_OLD)

    if not seen:
        # Fail closed: never fall back to a weak default.
        raise RuntimeError(
            "No usable signing key: set SECRET_KEY to a random value of at least "
            f"{MIN_KEY_LENGTH} characters"
        )

    return list(seen.items())


def signing_key() -> Tuple[str, str]:
    """The ``(kid, key)`` pair new tokens are signed with."""
    return all_keys()[0]


def key_for(kid: Optional[str]) -> Optional[str]:
    """Look up a verification key by ``kid``. ``None`` when unknown."""
    if not kid:
        return None
    for candidate_kid, key in all_keys():
        if hmac.compare_digest(candidate_kid, kid):
            return key
    return None


def key_count() -> int:
    try:
        return len(all_keys())
    except RuntimeError:
        return 0


def rotation_warnings() -> List[str]:
    """Operator hints: staged key not promoted, old key still accepted, etc."""
    warnings: List[str] = []
    if _normalise(settings.SECRET_KEY_NEXT):
        warnings.append(
            "SECRET_KEY_NEXT is set but not promoted: new tokens are signed with "
            "SECRET_KEY. Move SECRET_KEY_NEXT into SECRET_KEY, then set "
            "SECRET_KEY_OLD to the previous value to keep old tokens valid."
        )
    if _normalise(settings.SECRET_KEY_OLD):
        warnings.append(
            "SECRET_KEY_OLD is still accepted for verification. Remove it once "
            "the longest token TTL has elapsed."
        )
    return warnings


def health() -> dict:
    """Safe summary for /health and the admin panel (never prints a key)."""
    try:
        keys = all_keys()
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc), "keys": 0}

    primary_kid = keys[0][0]
    return {
        "ok": True,
        "keys": len(keys),
        "primary_kid": primary_kid,
        "kdis": [kid for kid, _key in keys],
        "warnings": rotation_warnings(),
    }
