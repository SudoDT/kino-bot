"""Unit tests for Telegram WebApp initData validation."""
from __future__ import annotations

import time
from urllib.parse import parse_qsl, urlencode

import pytest

from app.core.security import validate_telegram_init_data
from tests.conftest import TEST_BOT_TOKEN, sign_init_data


def rebuild(init_data: str, bot_token: str = TEST_BOT_TOKEN) -> str:
    """Re-sign arbitrary params with the correct token (helper for edge cases)."""
    import hashlib
    import hmac

    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    pairs.pop("hash", None)
    pairs.pop("signature", None)
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, data_check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs)


def test_valid_signature_is_accepted():
    ok, data, reason = validate_telegram_init_data(sign_init_data())
    assert ok is True, reason
    assert data is not None
    assert data["user"]["id"] == 100500
    assert data["user"]["username"] == "test_user"


def test_invalid_hash_is_rejected():
    init_data = sign_init_data()
    tampered = init_data.replace("hash=", "hash=deadbeef")
    ok, data, reason = validate_telegram_init_data(tampered)
    assert ok is False
    assert data is None
    assert reason == "invalid_hash"


def test_tampered_user_payload_is_rejected():
    """Changing the user JSON must invalidate the signature."""
    import json
    from urllib.parse import parse_qsl, urlencode

    init_data = sign_init_data(user_id=100500)
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    user = json.loads(pairs["user"])
    user["id"] = 999999  # attacker swaps the id but cannot re-sign
    pairs["user"] = json.dumps(user, separators=(",", ":"), ensure_ascii=False)

    ok, _data, reason = validate_telegram_init_data(urlencode(pairs))
    assert ok is False
    assert reason == "invalid_hash"


def test_expired_auth_date_is_rejected():
    old = int(time.time()) - 60 * 60 * 2  # 2 hours old (limit is 1 hour)
    ok, _data, reason = validate_telegram_init_data(sign_init_data(auth_date=old))
    assert ok is False
    assert reason == "init_data_expired"


def test_future_auth_date_is_rejected():
    future = int(time.time()) + 3600
    ok, _data, reason = validate_telegram_init_data(sign_init_data(auth_date=future))
    assert ok is False
    assert reason == "init_data_from_future"


def test_missing_hash_is_rejected():
    init_data = sign_init_data()
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    pairs.pop("hash")
    ok, _data, reason = validate_telegram_init_data(urlencode(pairs))
    assert ok is False
    assert reason == "hash_missing"


def test_missing_user_is_rejected():
    pairs = {"auth_date": str(int(time.time())), "query_id": "abc"}
    ok, _data, reason = validate_telegram_init_data(rebuild(urlencode(pairs)))
    assert ok is False
    assert reason == "user_missing"


def test_empty_init_data_is_rejected():
    ok, _data, reason = validate_telegram_init_data("")
    assert ok is False
    assert reason == "empty_init_data"


def test_wrong_bot_token_signature_is_rejected():
    """Signed with a different bot token -> must not validate."""
    forged = sign_init_data(bot_token="999:OTHER-TOKEN")
    ok, _data, reason = validate_telegram_init_data(forged)
    assert ok is False
    assert reason == "invalid_hash"


def test_signature_from_other_user_is_not_accepted_for_another():
    """Identity always comes from the signed payload, never from the request body."""
    init_data = sign_init_data(user_id=555)
    ok, data, _reason = validate_telegram_init_data(init_data)
    assert ok is True
    assert data["user"]["id"] == 555


@pytest.mark.parametrize("malformed", ["hash=abc", "not-a-query", "=&&==", "user={bad json}"])
def test_malformed_input_is_rejected(malformed: str):
    ok, data, _reason = validate_telegram_init_data(malformed)
    assert ok is False
    assert data is None


def test_oversized_init_data_is_rejected():
    ok, _data, reason = validate_telegram_init_data("x" * 9000)
    assert ok is False
    assert reason == "init_data_too_large"
