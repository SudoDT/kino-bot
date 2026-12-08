"""Bot configuration validation: fatal vs. degraded startup states."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BOT_DIR = Path(__file__).resolve().parent.parent / "bot"
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))


def _settings(**kwargs):
    from config import BotSettings

    base = dict(
        BOT_TOKEN="123456:AAHrealtokenvalue",
        BACKEND_URL="http://127.0.0.1:8000",
        SUPPORT_CHAT_ID=-1001234567890,
        BOT_API_SECRET="s3cret",
    )
    base.update(kwargs)
    return BotSettings(**base)


def test_valid_config_has_no_problems_or_warnings():
    s = _settings()
    assert s.validate_for_startup() == []
    assert s.startup_warnings() == []


def test_empty_token_is_fatal():
    s = _settings(BOT_TOKEN="")
    assert any("BOT_TOKEN" in p for p in s.validate_for_startup())


def test_placeholder_token_is_fatal():
    s = _settings(BOT_TOKEN="123456:test-token-placeholder")
    assert any("placeholder" in p for p in s.validate_for_startup())


def test_non_https_backend_is_fatal():
    s = _settings(BACKEND_URL="http://evil.example.com")
    assert any("BACKEND_URL" in p for p in s.validate_for_startup())


def test_missing_support_chat_is_a_warning_not_fatal():
    """The bot must still start; only receipt forwarding is degraded."""
    s = _settings(SUPPORT_CHAT_ID=0)
    assert s.validate_for_startup() == []
    warnings = s.startup_warnings()
    assert any("SUPPORT_CHAT_ID" in w for w in warnings)


def test_missing_bot_api_secret_is_a_warning():
    s = _settings(BOT_API_SECRET="")
    assert s.validate_for_startup() == []
    assert any("BOT_API_SECRET" in w for w in s.startup_warnings())


def test_validation_never_prints_the_token():
    s = _settings(BOT_TOKEN="123456:SUPERSECRETVALUE")
    blob = " ".join(s.validate_for_startup() + s.startup_warnings())
    assert "SUPERSECRETVALUE" not in blob
