"""Password hashing, JWT tokens, Telegram initData validation and crypto helpers."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qsl

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

logger = logging.getLogger(__name__)

ALGORITHM = "HS256"


# ---------------------------------------------------------------------------
# password hashing
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    raw = password.encode("utf-8")[:72]  # bcrypt limit
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=settings.BCRYPT_ROUNDS)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    if not password_hash:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:72], password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def password_problem(password: str) -> Optional[str]:
    """Return an i18n-friendly error key when the password is too weak."""
    if len(password) < settings.PASSWORD_MIN_LENGTH:
        return "password_too_short"
    if password.isdigit() or password.isalpha():
        return "password_too_weak"
    return None


# ---------------------------------------------------------------------------
# opaque tokens / api keys
# ---------------------------------------------------------------------------
def random_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def constant_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a or "", b or "")



# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def create_token(
    subject: str | int,
    *,
    token_type: str = "access",
    expires_delta: Optional[timedelta] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> str:
    if expires_delta is None:
        expires_delta = (
            timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
            if token_type == "access"
            else timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
        )
    issued = _now()
    payload: Dict[str, Any] = {
        "sub": str(subject),
        "type": token_type,
        "iat": int(issued.timestamp()),
        "exp": int((issued + expires_delta).timestamp()),
        "jti": random_token(8),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str, *, expected_type: Optional[str] = None) -> Dict[str, Any]:
    """Decode and validate a JWT. Raises jwt.PyJWTError on failure."""
    payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    if expected_type and payload.get("type") != expected_type:
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def create_stream_token(
    *,
    user_id: int,
    movie_id: Optional[int] = None,
    episode_id: Optional[int] = None,
    session_id: Optional[str] = None,
    expires_seconds: Optional[int] = None,
) -> str:
    seconds = expires_seconds or settings.STREAM_TOKEN_EXPIRE_MINUTES * 60
    payload = {
        "sub": str(user_id),
        "type": "stream",
        "mid": movie_id,
        "eid": episode_id,
        "sid": session_id,
        "exp": int(time.time()) + seconds,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


# ---------------------------------------------------------------------------
# Telegram WebApp initData validation
# ---------------------------------------------------------------------------
def validate_telegram_init_data(
    init_data: str,
    bot_token: Optional[str] = None,
    max_age: Optional[int] = None,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Validate Telegram WebApp initData with HMAC-SHA256 (and optional Ed25519).

    secret_key    = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)
    data_check    = "\n".join(sorted "key=value" pairs excluding `hash`/`signature`)
    expected_hash = HMAC_SHA256(key=secret_key, msg=data_check).hexdigest()

    Returns (ok, data, reason). Never trust identity sent by the frontend alone.
    """
    token = bot_token or settings.BOT_TOKEN
    if not token:
        return False, None, "bot_token_missing"
    if not init_data or not isinstance(init_data, str):
        return False, None, "empty_init_data"
    if len(init_data) > 8192:
        return False, None, "init_data_too_large"

    try:
        pairs = dict(parse_qsl(init_data, strict_parsing=True, keep_blank_values=True))
    except (ValueError, TypeError):
        return False, None, "malformed_init_data"

    received_hash = pairs.get("hash")
    received_signature = pairs.get("signature")
    if not received_hash and not received_signature:
        return False, None, "hash_missing"

    # --- auth_date / replay protection (checked before crypto to fail fast) ---
    max_age = settings.TELEGRAM_INITDATA_MAX_AGE if max_age is None else max_age
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except (TypeError, ValueError):
        return False, None, "invalid_auth_date"
    if auth_date <= 0:
        return False, None, "invalid_auth_date"

    now = time.time()
    if max_age and (now - auth_date) > max_age:
        return False, None, "init_data_expired"
    if auth_date - now > settings.TELEGRAM_INITDATA_FUTURE_SKEW:
        return False, None, "init_data_from_future"

    verified = False

    # --- classic HMAC-SHA256 signature ---------------------------------------
    if received_hash:
        check_pairs = {
            k: v for k, v in pairs.items() if k not in ("hash", "signature")
        }
        data_check_string = "\n".join(f"{k}={check_pairs[k]}" for k in sorted(check_pairs))
        secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        calculated = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if constant_compare(calculated, received_hash):
            verified = True

    # --- optional Ed25519 (third-party / bot-less validation) ----------------
    if not verified and received_signature and settings.TELEGRAM_SUPPORT_ED25519:
        verified = _verify_ed25519_signature(pairs, received_signature, token)

    if not verified:
        return False, None, "invalid_hash"

    # --- user payload --------------------------------------------------------
    user = _safe_json(pairs.get("user"))
    if not isinstance(user, dict) or "id" not in user:
        return False, None, "user_missing"
    try:
        user_id = int(user["id"])
    except (TypeError, ValueError):
        return False, None, "user_missing"
    if user_id <= 0:
        return False, None, "user_missing"

    user["id"] = user_id
    result = {k: v for k, v in pairs.items() if k not in ("hash", "signature")}
    result["user"] = user
    result["auth_date"] = auth_date
    result["chat_type"] = pairs.get("chat_type")
    result["chat_instance"] = pairs.get("chat_instance")
    return True, result, "ok"


def _safe_json(raw: Optional[str]) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None


def _verify_ed25519_signature(pairs: Dict[str, str], signature: str, bot_token: str) -> bool:
    """Verify the Ed25519 `signature` field when present.

    Telegram signs `data_check_string` with the bot's Ed25519 key. The public key is
    derived from the bot token namespace; because not every deployment has the key,
    failure here simply falls back to HMAC verification.
    """
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except Exception:  # pragma: no cover - cryptography always installed
        return False

    public_key_hex = (settings.TELEGRAM_ED25519_PUBLIC_KEY or "").strip()
    if not public_key_hex:
        return False
    try:
        check_pairs = {k: v for k, v in pairs.items() if k not in ("hash", "signature")}
        data_check_string = "\n".join(f"{k}={check_pairs[k]}" for k in sorted(check_pairs))
        public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
        public_key.verify(binascii.unhexlify(signature), data_check_string.encode("utf-8"))
        return True
    except (InvalidSignature, ValueError, binascii.Error, TypeError):
        return False



# ---------------------------------------------------------------------------
# symmetric encryption for provider credentials
# ---------------------------------------------------------------------------
def _fernet() -> Fernet:
    if settings.FERNET_KEY:
        key = settings.FERNET_KEY.encode()
    else:
        digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    if not value:
        return ""
    return _fernet().encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(value: str) -> str:
    if not value:
        return ""
    try:
        return _fernet().decrypt(value.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        logger.warning("Unable to decrypt stored secret (key changed?)")
        return ""


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:3]}{'*' * 6}{value[-2:]}"



def decode_stream_token(token: str) -> Dict[str, Any]:
    return decode_token(token, expected_type="stream")
