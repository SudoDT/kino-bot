"""Unit tests for the security layer (verify / replay / risk / sessions).

Run with:
    python -m pytest tests/test_seclayer.py -v
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.parse

import pytest

from app.core.seclayer import ratelimit, replay, risk, sessions, verify

BOT_TOKEN = "123456:TEST-TOKEN-FOR-SECLAYER-UNIT-TESTS"


def _sign(uid: int = 42, *, age: int = 5, token: str = BOT_TOKEN, tamper: bool = False) -> str:
    """Build a valid Telegram initData string (same algorithm Telegram uses)."""
    user = json.dumps(
        {"id": uid, "username": "u", "first_name": "T", "language_code": "uz"},
        separators=(",", ":"),
    )
    pairs = {
        "query_id": f"AAH{int(time.time() * 1000)}",
        "user": user,
        "auth_date": str(int(time.time()) - age),
    }
    dcs = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    if tamper:
        pairs["hash"] = "0" * 64
    return urllib.parse.urlencode(pairs)


@pytest.fixture(autouse=True)
def _bot_token(monkeypatch):
    monkeypatch.setattr(verify.settings, "BOT_TOKEN", BOT_TOKEN, raising=False)
    yield


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------
class TestVerifyInitData:
    def test_valid_payload_accepted(self):
        result = verify.verify_init_data(_sign(uid=777))
        assert result.ok is True
        assert result.user_id == 777
        assert result.reason == "ok"

    def test_missing_payload_rejected(self):
        assert verify.verify_init_data(None).reason == "missing"
        assert verify.verify_init_data("").reason == "missing"

    def test_oversized_payload_rejected(self):
        assert verify.verify_init_data("a" * 9000).reason == "oversized"

    def test_garbage_rejected(self):
        assert verify.verify_init_data("not-a-query-string").reason in (
            "no_signature",
            "malformed",
        )

    def test_bad_signature_rejected(self):
        assert verify.verify_init_data(_sign(tamper=True)).reason == "bad_signature"

    def test_wrong_bot_token_rejected(self):
        payload = _sign(token="999999:OTHER-BOT-TOKEN")
        assert verify.verify_init_data(payload).reason == "bad_signature"

    @pytest.mark.parametrize("age", [301, 600, 3600, 86400])
    def test_expired_auth_date_rejected(self, age):
        assert verify.verify_init_data(_sign(age=age)).reason == "expired"

    @pytest.mark.parametrize("age", [0, 1, 60, 299, 300])
    def test_fresh_auth_date_accepted(self, age):
        assert verify.verify_init_data(_sign(age=age)).ok is True

    def test_future_auth_date_rejected(self):
        # more than the allowed skew ahead of now
        assert verify.verify_init_data(_sign(age=-120)).reason == "future_auth_date"

    def test_small_clock_drift_tolerated(self):
        # 30 s in the future is inside the skew window
        assert verify.verify_init_data(_sign(age=-30)).ok is True

    def test_duplicate_key_rejected(self):
        payload = _sign(uid=5) + "&user=%7B%22id%22%3A9%7D"
        assert verify.verify_init_data(payload).reason == "duplicate_key"

    def test_missing_user_rejected(self):
        user = json.dumps({"id": 0}, separators=(",", ":"))
        pairs = {"query_id": "x", "user": user, "auth_date": str(int(time.time()))}
        dcs = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        pairs["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
        assert verify.verify_init_data(urllib.parse.urlencode(pairs)).reason == "bad_user"

    def test_missing_bot_token_fails_closed(self, monkeypatch):
        monkeypatch.setattr(verify.settings, "BOT_TOKEN", "", raising=False)
        assert verify.verify_init_data(_sign()).reason == "server_misconfigured"

    def test_fingerprint_is_stable(self):
        payload = _sign()
        assert verify.init_data_fingerprint(payload) == verify.init_data_fingerprint(payload)

    def test_ttl_is_bounded(self):
        now = int(time.time())
        assert verify.init_data_ttl(now, now=now) == verify.MAX_AGE_SECONDS
        assert verify.init_data_ttl(now - 299, now=now) == 1
        assert verify.init_data_ttl(now - 9999, now=now) == 1


# ---------------------------------------------------------------------------
# replay guard
# ---------------------------------------------------------------------------
class TestReplayGuard:
    @pytest.mark.asyncio
    async def test_first_use_accepted_second_rejected(self):
        payload = _sign(uid=1001)
        auth_date = int(time.time())
        first = await replay.claim(payload, auth_date, user_id=1001)
        second = await replay.claim(payload, auth_date, user_id=1001)
        assert first is True
        assert second is False

    @pytest.mark.asyncio
    async def test_different_payloads_are_independent(self):
        a = _sign(uid=1002)
        b = _sign(uid=1003)
        now = int(time.time())
        assert await replay.claim(a, now, user_id=1002) is True
        assert await replay.claim(b, now, user_id=1003) is True

    @pytest.mark.asyncio
    async def test_is_used_reflects_state(self):
        payload = _sign(uid=1004)
        now = int(time.time())
        assert await replay.is_used(payload) is False
        await replay.claim(payload, now, user_id=1004)
        assert await replay.is_used(payload) is True

    def test_stale_payload_gets_short_ttl(self):
        """A payload older than the window is already invalid, so its replay
        entry may expire immediately — documented contract."""
        old_auth = int(time.time()) - 9999
        assert verify.init_data_ttl(old_auth) == 1


# ---------------------------------------------------------------------------
# risk scoring
# ---------------------------------------------------------------------------
class TestRiskScoring:
    def test_clean_telegram_request_is_allowed(self):
        report = risk.score_request(
            init_data_present=True,
            headers={
                "user-agent": "Mozilla/5.0 (Linux; Android 13) Telegram-Android/10.2",
                "accept-language": "uz,en;q=0.9",
                "referer": "https://web.telegram.org/",
            },
            client_hints={"platform": "android", "version": "10.2"},
        )
        assert report.verdict == "allow"
        assert report.score <= risk.ALLOW_MAX

    def test_headless_browser_is_blocked(self):
        report = risk.score_request(
            init_data_present=True,
            headers={"user-agent": "Mozilla/5.0 HeadlessChrome/120.0", "accept-language": "en"},
            client_hints={"webdriver": True, "headless": True},
        )
        assert report.verdict == "block"
        assert report.score >= 80

    def test_single_signal_never_blocks(self):
        """Every *combinable* weight must stay below the block threshold.

        ``no_init_data`` is excluded on purpose: a missing signature is not a
        risk signal but a hard failure, handled by an early return.
        """
        for key, weight in risk.W.items():
            if key == "no_init_data":
                continue
            assert weight < risk.BLOCK_MIN, f"{key} alone would block ({weight})"

    def test_missing_init_data_is_max_risk(self):
        report = risk.score_request(init_data_present=False, headers={})
        assert report.verdict == "block"

    def test_old_client_version_adds_points(self):
        base = risk.score_request(
            init_data_present=True,
            headers={"accept-language": "uz", "user-agent": "Telegram"},
            client_hints={"platform": "android", "version": "10.2"},
        )
        old = risk.score_request(
            init_data_present=True,
            headers={"accept-language": "uz", "user-agent": "Telegram"},
            client_hints={"platform": "android", "version": "3.0"},
        )
        assert old.score > base.score

    def test_unknown_platform_flagged(self):
        report = risk.score_request(
            init_data_present=True,
            headers={"accept-language": "uz", "user-agent": "Telegram"},
            client_hints={"platform": "botnet-9000"},
        )
        assert "unknown_platform" in report.reasons

    def test_swiftshader_webgl_flagged(self):
        report = risk.score_request(
            init_data_present=True,
            headers={"accept-language": "uz", "user-agent": "Telegram"},
            client_hints={"webgl_renderer": "Google SwiftShader"},
        )
        assert "empty_webgl" in report.reasons

    @pytest.mark.parametrize(
        "ua", ["python-requests/2.31", "curl/8.0", "Playwright/1.40", "Go-http-client/2.0"]
    )
    def test_bot_user_agents_flagged(self, ua):
        report = risk.score_request(
            init_data_present=True,
            headers={"user-agent": ua, "accept-language": "en"},
        )
        assert report.score > 0

    @pytest.mark.parametrize(
        "score,expected",
        [(0, "allow"), (25, "allow"), (45, "watch"), (70, "stepup"), (90, "block"), (100, "block")],
    )
    def test_verdict_thresholds(self, score, expected):
        report = risk.RiskReport(score=score)
        assert report.decide() == expected


# ---------------------------------------------------------------------------
# session fingerprint
# ---------------------------------------------------------------------------
class TestSessionFingerprint:
    def test_same_subnet_does_not_drift(self):
        a = sessions.Fingerprint.build(ip="203.0.113.10", user_agent="UA", platform="android")
        b = sessions.Fingerprint.build(ip="203.0.113.99", user_agent="UA", platform="android")
        count, changed = a.drift_against(b)
        assert count == 0 and changed == []

    def test_ipv6_uses_48_prefix(self):
        assert sessions.ip_prefix("2001:db8:1234:5678::1") == "2001:db8:1234::/48"

    def test_different_network_drifts(self):
        a = sessions.Fingerprint.build(ip="203.0.113.10", user_agent="UA", platform="android")
        b = sessions.Fingerprint.build(ip="198.51.100.10", user_agent="UA", platform="android")
        count, changed = a.drift_against(b)
        assert count == 1 and changed == ["ip"]

    def test_full_change_counts_three(self):
        a = sessions.Fingerprint.build(ip="203.0.113.10", user_agent="UA1", platform="android")
        b = sessions.Fingerprint.build(ip="198.51.100.10", user_agent="UA2", platform="ios")
        count, changed = a.drift_against(b)
        assert count == 3
        assert set(changed) == {"ip", "ua", "platform"}

    def test_one_drift_tolerated(self):
        stored = sessions.Fingerprint.build(
            ip="203.0.113.10", user_agent="UA", platform="android"
        ).as_dict()
        current = sessions.Fingerprint.build(
            ip="198.51.100.10", user_agent="UA", platform="android"
        )
        verdict = sessions.evaluate_fingerprint(stored, current)
        assert verdict.ok is True
        assert verdict.requires_reauth is False

    def test_two_drifts_require_reauth(self):
        stored = sessions.Fingerprint.build(
            ip="203.0.113.10", user_agent="UA1", platform="android"
        ).as_dict()
        current = sessions.Fingerprint.build(
            ip="198.51.100.10", user_agent="UA2", platform="android"
        )
        verdict = sessions.evaluate_fingerprint(stored, current)
        assert verdict.ok is False
        assert verdict.requires_reauth is True
        assert verdict.reason == "fingerprint_changed"

    def test_repeat_drift_exceeds_tolerance(self):
        stored = sessions.Fingerprint.build(
            ip="203.0.113.10", user_agent="UA", platform="android"
        ).as_dict()
        current = sessions.Fingerprint.build(
            ip="198.51.100.10", user_agent="UA", platform="android"
        )
        verdict = sessions.evaluate_fingerprint(stored, current, drift_count=1)
        assert verdict.ok is False

    def test_unknown_ip_never_drifts(self):
        a = sessions.Fingerprint.build(ip=None, user_agent="UA", platform="android")
        b = sessions.Fingerprint.build(ip="203.0.113.10", user_agent="UA", platform="android")
        count, _changed = a.drift_against(b)
        assert count == 0

    def test_single_session_policy(self):
        assert sessions.should_revoke_previous(5, 9) is True
        assert sessions.should_revoke_previous(9, 9) is False
        assert sessions.should_revoke_previous(None, 9) is False


# ---------------------------------------------------------------------------
# rate limiter
# ---------------------------------------------------------------------------
class TestRateLimiter:
    """These exercise `ratelimit.check` directly.

    They are independent of `RATE_LIMIT_ENABLED`: that flag only gates the
    *gate* wrapper, while the primitives must always work when called.
    """

    @pytest.mark.asyncio
    async def test_limit_enforced(self):
        limit = ratelimit.Limit("unit-test", 3, 60)
        identity = f"test-{time.time()}"

        for _ in range(3):
            await ratelimit.check(limit, identity)

        with pytest.raises(ratelimit.RateLimited) as exc:
            await ratelimit.check(limit, identity)
        assert exc.value.retry_after >= 1

    @pytest.mark.asyncio
    async def test_different_identities_are_independent(self):
        limit = ratelimit.Limit("unit-test-2", 2, 60)
        a = f"a-{time.time()}"
        b = f"b-{time.time()}"

        await ratelimit.check(limit, a)
        await ratelimit.check(limit, a)
        await ratelimit.check(limit, b)  # b has its own budget

    @pytest.mark.asyncio
    async def test_remaining_decreases(self):
        limit = ratelimit.Limit("unit-test-3", 5, 60)
        identity = f"r-{time.time()}"

        before = await ratelimit.remaining(limit, identity)
        await ratelimit.check(limit, identity)
        after = await ratelimit.remaining(limit, identity)
        assert after == before - 1

    @pytest.mark.asyncio
    async def test_check_many_applies_to_all(self):
        limit = ratelimit.Limit("unit-test-4", 1, 60)
        suffix = str(time.time())

        await ratelimit.check_many(limit, [f"ip:{suffix}", f"user:{suffix}"])

        with pytest.raises(ratelimit.RateLimited):
            await ratelimit.check_many(limit, [f"ip:{suffix}"])

    def test_profiles_are_sane(self):
        assert ratelimit.AUTH.max_requests < ratelimit.READ.max_requests
        assert ratelimit.MONEY.window_seconds >= 60
        assert ratelimit.AUTH.window_seconds == 60


# ---------------------------------------------------------------------------
# step-up confirmation
# ---------------------------------------------------------------------------
class TestStepUp:
    @pytest.mark.asyncio
    async def test_request_resolve_consume(self):
        from app.core.seclayer import stepup

        req = await stepup.request_confirmation(
            user_id=555, chat_id=None, action="withdraw", description="Test"
        )
        assert len(req.token) >= 20
        assert req.sent is False  # no chat_id -> nothing sent

        resolved = await stepup.resolve(req.token, approved=True)
        assert resolved is not None
        assert resolved["approved"] is True

        consumed = await stepup.consume(req.token, user_id=555, action="withdraw")
        assert consumed is not None

        # one-time: a second consume must fail
        assert await stepup.consume(req.token, user_id=555, action="withdraw") is None

    @pytest.mark.asyncio
    async def test_denied_confirmation_cannot_be_consumed(self):
        from app.core.seclayer import stepup

        req = await stepup.request_confirmation(
            user_id=556, chat_id=None, action="topup", description="Test"
        )
        await stepup.resolve(req.token, approved=False)
        assert await stepup.consume(req.token, user_id=556, action="topup") is None

    @pytest.mark.asyncio
    async def test_wrong_user_cannot_consume(self):
        from app.core.seclayer import stepup

        req = await stepup.request_confirmation(
            user_id=557, chat_id=None, action="settings", description="Test"
        )
        await stepup.resolve(req.token, approved=True)
        assert await stepup.consume(req.token, user_id=999, action="settings") is None

    @pytest.mark.asyncio
    async def test_wrong_action_cannot_consume(self):
        from app.core.seclayer import stepup

        req = await stepup.request_confirmation(
            user_id=558, chat_id=None, action="settings", description="Test"
        )
        await stepup.resolve(req.token, approved=True)
        assert await stepup.consume(req.token, user_id=558, action="withdraw") is None

    def test_callback_parsing(self):
        from app.core.seclayer import stepup

        assert stepup.parse_callback("kbstep:ok:TOKEN123") == ("TOKEN123", True, "ok")
        assert stepup.parse_callback("kbstep:no:TOKEN123") == ("TOKEN123", False, "no")
        assert stepup.parse_callback("kbstep:maybe:TOKEN") is None
        assert stepup.parse_callback("other:ok:TOKEN") is None
        assert stepup.parse_callback("") is None



