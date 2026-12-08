"""Risk scoring for WebApp requests.

The frontend is never trusted, but it can *contribute signals*. Each signal
adds (or removes) points; the total decides what happens next:

    0 – 29   allow
   30 – 59   allow, but log and watch
   60 – 79   require step-up (bot confirmation)
   80 – 100  block

A single signal can never block on its own: every individual weight is below
the block threshold, so at least two independent signals are needed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Optional

# ---- thresholds -----------------------------------------------------------
ALLOW_MAX = 29
WATCH_MAX = 59
STEPUP_MAX = 79  # above this -> block
BLOCK_MIN = 80

# ---- individual weights (each < BLOCK_MIN so one signal cannot block) -----
W = {
    "no_init_data": 60,
    "old_client_version": 10,
    "unknown_platform": 25,
    "headless_browser": 55,
    "webdriver_flag": 50,
    "empty_webgl": 25,
    "suspicious_ua": 30,
    "no_accept_language": 15,
    "instant_requests": 40,
    "many_ips": 45,
    "many_accounts_one_ip": 50,
    "ua_changed_mid_session": 35,
    "ip_changed_mid_session": 20,
    "missing_telegram_referer": 15,
    "automation_header": 45,
}

BOT_UA = re.compile(
    r"(headlesschrome|phantomjs|puppeteer|playwright|selenium|"
    r"python-requests|python-urllib|curl/|wget/|scrapy|httpclient|okhttp|"
    r"go-http-client|java/|libwww-perl)",
    re.IGNORECASE,
)

MIN_CLIENT_VERSION = "6.0"

_NOISE = re.compile(r"[^0-9.]")
_BAD_WEBGL = re.compile(r"(swiftshader|software|llvmpipe|mesa offscreen)", re.IGNORECASE)


def _version_tuple(value: str) -> tuple:
    cleaned = _NOISE.sub("", value or "")
    parts = [p for p in cleaned.split(".") if p.isdigit()]
    return tuple(int(p) for p in parts[:3]) or (0,)


@dataclass
class RiskReport:
    score: int = 0
    reasons: Dict[str, int] = field(default_factory=dict)
    verdict: str = "allow"

    def add(self, key: str, points: Optional[int] = None) -> None:
        weight = W.get(key, 0) if points is None else points
        if weight <= 0:
            return
        self.reasons[key] = self.reasons.get(key, 0) + weight
        self.score = min(100, self.score + weight)

    def decide(self) -> str:
        if self.score >= BLOCK_MIN:
            self.verdict = "block"
        elif self.score > WATCH_MAX:
            self.verdict = "stepup"
        elif self.score > ALLOW_MAX:
            self.verdict = "watch"
        else:
            self.verdict = "allow"
        return self.verdict

    def as_dict(self) -> dict:
        return {"score": self.score, "reasons": self.reasons, "verdict": self.verdict}


def score_request(
    *,
    init_data_present: bool,
    headers: dict,
    client_hints: Optional[dict] = None,
    session_ip_changed: bool = False,
    session_ua_changed: bool = False,
    ips_last_hour: int = 1,
    accounts_on_ip: int = 1,
    min_request_interval_ms: Optional[float] = None,
) -> RiskReport:
    """Score one request. `client_hints` are advisory only (never trusted)."""
    report = RiskReport()
    hints = client_hints or {}
    lowered = {k.lower(): v for k, v in headers.items()}

    if not init_data_present:
        # No signature means there is no Telegram identity at all: outright block,
        # never a score that another signal could offset.
        report.add("no_init_data")
        report.score = 100
        report.verdict = "block"
        return report

    ua = str(lowered.get("user-agent", ""))
    if BOT_UA.search(ua):
        report.add("suspicious_ua")

    if not lowered.get("accept-language"):
        report.add("no_accept_language")

    # Telegram opens the WebApp from its own webview
    referer = str(lowered.get("referer", ""))
    if referer and not re.search(r"(telegram\.org|t\.me)", referer, re.I):
        report.add("missing_telegram_referer")

    if re.search(r"(puppeteer|playwright|selenium|webdriver)", ua, re.I):
        report.add("automation_header")

    # ---- client hints (advisory) -----------------------------------------
    platform = str(hints.get("platform") or "").lower()
    if platform and platform not in {
        "android", "ios", "tdesktop", "macos", "web", "weba", "webk", "unknown",
    }:
        report.add("unknown_platform")

    version = str(hints.get("version") or "")
    if version and _version_tuple(version) < _version_tuple(MIN_CLIENT_VERSION):
        report.add("old_client_version")

    if hints.get("webdriver") is True:
        report.add("webdriver_flag")

    webgl = str(hints.get("webgl_renderer") or "")
    if hints.get("webgl_present") is False or (webgl and _BAD_WEBGL.search(webgl)):
        report.add("empty_webgl")

    if hints.get("headless") is True:
        report.add("headless_browser")

    # ---- behaviour -------------------------------------------------------
    if min_request_interval_ms is not None and min_request_interval_ms < 50:
        report.add("instant_requests")
    if ips_last_hour > 4:
        report.add("many_ips")
    if accounts_on_ip > 5:
        report.add("many_accounts_one_ip")

    if session_ip_changed:
        report.add("ip_changed_mid_session")
    if session_ua_changed:
        report.add("ua_changed_mid_session")

    report.decide()
    return report
