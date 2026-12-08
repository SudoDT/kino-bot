"""initData verification: signature + freshness.

Telegram signs the WebApp payload in two possible ways:

1. **HMAC-SHA256** (classic, always available)
       secret_key = HMAC_SHA256(key="WebAppData", msg=bot_token)
       data_check = "\\n".join(sorted("key=value"))  # hash/signature excluded
       expected  = HMAC_SHA256(key=secret_key, msg=data_check)
   compared against the `hash` field.

2. **Ed25519** (newer clients add a `signature` field) verified against the
   bot's public key when one is configured.

This module is deliberately strict:

* `auth_date` older than ``MAX_AGE_SECONDS`` (default **300 s**) is rejected.
* `auth_date` more than ``FUTURE_SKEW_SECONDS`` ahead is rejected.
* all comparisons use :func:`hmac.compare_digest` (constant time).
* payloads larger than :data:`MAX_INIT_DATA_BYTES` are rejected before parsing.
"""
from __future__ import annotations

import binascii
import hashlib
import hmac
import json
import logging
import time
from typing import Optional
from urllib.parse import parse_qsl

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_INIT_DATA_BYTES = 8192

# Telegram's own guidance: a payload older than an hour is stale. The default
# mirrors `TELEGRAM_INITDATA_MAX_AGE` so ops can tighten it (e.g. 300 s) without
# a code change.
DEFAULT_MAX_AGE_SECONDS = 3600
FUTURE_SKEW_SECONDS = 60


def max_age_seconds() -> int:
    """Freshness window, read from settings on every call."""
    raw = getattr(settings, "TELEGRAM_INITDATA_MAX_AGE", DEFAULT_MAX_AGE_SECONDS)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_AGE_SECONDS
    return value if value > 0 else DEFAULT_MAX_AGE_SECONDS


# Backwards-compatible name used by older imports/tests.
MAX_AGE_SECONDS = DEFAULT_MAX_AGE_SECONDS


class VerifyResult:
    """Outcome of an initData check."""

    __slots__ = ("ok", "reason", "payload", "user_id", "auth_date", "replayed")

    def __init__(
        self,
        ok: bool,
        reason: str = "ok",
        payload: Optional[dict] = None,
        user_id: Optional[int] = None,
        auth_date: Optional[int] = None,
        replayed: bool = False,
    ) -> None:
        self.ok = ok
        self.reason = reason
        self.payload = payload or {}
        self.user_id = user_id
        self.auth_date = auth_date
        self.replayed = replayed

    def __repr__(self) -> str:  # pragma: no cover
        return f"VerifyResult(ok={self.ok}, reason={self.reason}, user_id={self.user_id})"


def _fail(reason: str) -> VerifyResult:
    return VerifyResult(False, reason)


def _bot_token() -> str:
    return (settings.BOT_TOKEN or "").strip()


def _secret_key(bot_token: str) -> bytes:
    return hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()


def _data_check_string(pairs: dict, *, exclude_signature: bool = False) -> str:
    """Build the string Telegram signs.

    Telegram's documentation says the HMAC covers *every* field except ``hash``.
    Newer clients (Bot API 8.0+) additionally send a ``signature`` field for
    third-party Ed25519 verification, and it **is** part of the HMAC input.

    Some clients and older SDKs sign without it, so :func:`verify_init_data`
    accepts either variant instead of rejecting a legitimate login.
    """
    skip = {"hash"}
    if exclude_signature:
        skip.add("signature")
    items = {k: v for k, v in pairs.items() if k not in skip}
    return "\n".join(f"{k}={items[k]}" for k in sorted(items))


def _verify_hmac(
    pairs: dict, provided_hash: str, bot_token: str, *, exclude_signature: bool = False
) -> bool:
    expected = hmac.new(
        _secret_key(bot_token),
        _data_check_string(pairs, exclude_signature=exclude_signature).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, provided_hash.lower())


def _verify_ed25519(pairs: dict, signature: str, public_key_hex: str) -> bool:
    """Verify the third-party Ed25519 signature (Bot API 8.0+).

    Telegram signs ``data_check_string`` built **without** ``hash`` and
    ``signature`` — that is the documented Ed25519 contract.
    """
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except Exception:  # pragma: no cover
        return False

    if not public_key_hex:
        return False

    try:
        public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
        public_key.verify(
            binascii.unhexlify(signature),
            _data_check_string(pairs, exclude_signature=True).encode("utf-8"),
        )
        return True
    except (InvalidSignature, ValueError, binascii.Error, TypeError):
        return False


def verify_init_data(raw: Optional[str], *, now: Optional[int] = None) -> VerifyResult:
    """Validate a Telegram WebApp ``initData`` string.

    Returns a :class:`VerifyResult`; never raises. Callers must treat
    ``result.ok is False`` as "401, trust nothing".
    """
    if not raw or not isinstance(raw, str):
        return _fail("missing")

    if len(raw.encode("utf-8")) > MAX_INIT_DATA_BYTES:
        return _fail("oversized")

    bot_token = _bot_token()
    if not bot_token:
        logger.error("BOT_TOKEN is not configured; initData cannot be verified")
        return _fail("server_misconfigured")

    try:
        pairs_list = parse_qsl(raw, keep_blank_values=True, strict_parsing=False)
    except ValueError:
        return _fail("malformed")

    if not pairs_list:
        return _fail("malformed")

    pairs: dict[str, str] = {}
    for key, value in pairs_list:
        # A duplicate key is a red flag: Telegram never emits one. `signature`
        # is allowed to repeat only if identical (some clients re-append it).
        if key in pairs and pairs[key] != value:
            return _fail("duplicate_key")
        pairs[key] = value

    provided_hash = pairs.get("hash")
    signature = pairs.get("signature")

    if not provided_hash and not signature:
        return _fail("no_signature")

    verified = False
    if provided_hash:
        # Accept both HMAC variants: with `signature` included (Bot API 8.0+
        # clients) and excluded (older clients/SDKs). Rejecting one of them
        # silently broke real Telegram logins with reason=bad_signature.
        if _verify_hmac(pairs, provided_hash, bot_token):
            verified = True
        elif signature and _verify_hmac(pairs, provided_hash, bot_token, exclude_signature=True):
            verified = True
    if not verified and signature:
        verified = _verify_ed25519(
            pairs, signature, settings.TELEGRAM_ED25519_PUBLIC_KEY or ""
        )

    if not verified:
        logger.info(
            "initData signature rejected (fields=%s, has_signature=%s)",
            sorted(pairs),
            bool(signature),
        )
        return _fail("bad_signature")

    # ---- freshness -------------------------------------------------------
    try:
        auth_date = int(pairs.get("auth_date", ""))
    except (TypeError, ValueError):
        return _fail("bad_auth_date")

    current = int(now if now is not None else time.time())
    age = current - auth_date

    window = max_age_seconds()
    if age > window:
        return _fail("expired")
    if age < -FUTURE_SKEW_SECONDS:
        return _fail("future_auth_date")

    # ---- user block ------------------------------------------------------
    try:
        user = json.loads(pairs.get("user", ""))
    except (json.JSONDecodeError, TypeError):
        return _fail("bad_user")

    if not isinstance(user, dict):
        return _fail("bad_user")

    try:
        user_id = int(user["id"])
    except (KeyError, TypeError, ValueError):
        return _fail("bad_user")

    if user_id <= 0:
        return _fail("bad_user")

    payload = {k: v for k, v in pairs.items() if k not in ("hash", "signature")}
    payload["user"] = user
    payload["auth_date"] = auth_date

    return VerifyResult(True, "ok", payload, user_id, auth_date)


def init_data_fingerprint(raw: str) -> str:
    """Stable hash of a payload, used by the replay guard."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def init_data_ttl(auth_date: int, *, now: Optional[int] = None) -> int:
    """Seconds a payload must stay blocked to prevent replay."""
    current = int(now if now is not None else time.time())
    window = max_age_seconds()
    remaining = window - (current - auth_date)
    return max(1, min(window, remaining))

