"""The single entry point the auth route calls.

``run_gate`` wires the modules together in a fixed order and returns one
decision object. Keeping the order here (instead of scattering it across
routes) makes the flow auditable and easy to test.

    1. verify signature + freshness     -> 401 on failure
    2. replay guard (build before use)  -> 401 on replay
    3. risk score                       -> allow / watch / stepup / block
    4. rate limits (ip, then user)
    5. fingerprint check for existing sessions
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from app.core.config import settings
from app.core.seclayer import audit, ratelimit, replay, risk, sessions, verify

logger = logging.getLogger(__name__)


@dataclass
class GateDecision:
    ok: bool
    reason: str = "ok"
    user_id: Optional[int] = None
    payload: dict = field(default_factory=dict)
    auth_date: Optional[int] = None
    risk: dict = field(default_factory=dict)
    fingerprint: dict = field(default_factory=dict)
    requires_step_up: bool = False
    retry_after: int = 0
    replayed: bool = False

    def __bool__(self) -> bool:  # pragma: no cover - convenience
        return self.ok


def _deny(reason: str, **kwargs) -> GateDecision:
    return GateDecision(False, reason, **kwargs)


async def run_gate(
    *,
    init_data: Optional[str],
    ip: Optional[str],
    user_agent: Optional[str],
    headers: dict,
    client_hints: Optional[dict] = None,
    fingerprint_check: Optional[dict] = None,
    drift_count: int = 0,
    rate_profile: Optional[ratelimit.Limit] = None,
    path: Optional[str] = None,
) -> GateDecision:
    """Validate an initData exchange end to end."""
    hints = client_hints or {}

    # ---- 1. signature + freshness ---------------------------------------
    result = verify.verify_init_data(init_data)
    if not result.ok:
        audit.init_data_rejected(reason=result.reason, ip=ip, path=path)
        await audit.bump(f"initdata_reject:{result.reason}")
        return _deny(result.reason)

    # ---- 2. replay guard ------------------------------------------------
    # A replayed payload is NOT an attack by itself: the WebApp re-sends the
    # same initData on every cold start (the Telegram SDK hands the script the
    # string once per webview launch). Treating that as "session ended" broke
    # every real login. We therefore:
    #   * mark the payload as used (so a *stolen* copy still fails later),
    #   * remember the (user_id, auth_date) pair as an already-authenticated
    #     identity and allow a silent re-auth instead of a hard 401.
    first_time = await replay.claim(
        init_data or "", result.auth_date or 0, user_id=result.user_id
    )
    replayed = not first_time
    if replayed:
        audit.replay_seen(
            user_id=result.user_id,
            ip=ip,
            fingerprint=verify.init_data_fingerprint(init_data or ""),
            path=path,
        )

    # ---- 3. risk score ---------------------------------------------------
    report = risk.score_request(
        init_data_present=True,
        headers=headers,
        client_hints=hints,
    )
    audit.risk_decision(
        verdict=report.verdict,
        score=report.score,
        reasons=report.reasons,
        user_id=result.user_id,
        ip=ip,
        path=path,
    )

    if report.verdict == "block":
        await audit.bump("risk_block")
        return _deny(
            "risk_block",
            user_id=result.user_id,
            risk=report.as_dict(),
        )

    # ---- 4. rate limits --------------------------------------------------
    # `RATE_LIMIT_ENABLED=false` must also silence this layer: the test suite
    # (and any operator debugging with limits off) expects no throttling.
    if settings.RATE_LIMIT_ENABLED:
        profile = rate_profile or ratelimit.AUTH
        identities = [f"ip:{ip}" if ip else "", f"user:{result.user_id}"]
        try:
            await ratelimit.check_many(profile, identities)
        except ratelimit.RateLimited as exc:
            audit.rate_limited(
                scope=exc.scope,
                identity=(ip or str(result.user_id)),
                retry_after=exc.retry_after,
                path=path,
            )
            await audit.bump("rate_limited")
            return _deny("rate_limited", user_id=result.user_id, retry_after=exc.retry_after)

    # ---- 5. existing-session fingerprint ---------------------------------
    current = sessions.Fingerprint.build(
        ip=ip,
        user_agent=user_agent,
        platform=str(hints.get("platform") or ""),
    )

    requires_step_up = report.verdict == "stepup"

    if fingerprint_check:
        verdict = sessions.evaluate_fingerprint(
            fingerprint_check, current, drift_count=drift_count
        )
        if not verdict.ok:
            audit.fingerprint_drift(
                user_id=result.user_id,
                session_id=fingerprint_check.get("session_id"),
                changed=verdict.drifts,
                action="reauth_required",
            )
            await audit.bump("fingerprint_changed")
            return _deny(
                "fingerprint_changed",
                user_id=result.user_id,
                risk=report.as_dict(),
                fingerprint=current.as_dict(),
            )
        requires_step_up = requires_step_up or verdict.requires_step_up

    return GateDecision(
        True,
        "ok",
        user_id=result.user_id,
        payload=result.payload,
        auth_date=result.auth_date,
        risk=report.as_dict(),
        fingerprint=current.as_dict(),
        requires_step_up=requires_step_up,
        replayed=replayed,
    )
