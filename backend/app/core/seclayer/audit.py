"""Structured security logging.

Every rejection is written as one JSON line to a dedicated logger so it can be
shipped to a SIEM, tailed by an admin, or summarised in the dashboard.

The reporter never logs secrets, tokens or full initData payloads — only a
short fingerprint.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional

logger = logging.getLogger("kinobot.security")

_COUNTER_PREFIX = "kb:sec:count:"


def _emit(event: str, level: int, **fields: Any) -> dict:
    record = {"ts": int(time.time()), "event": event}
    for key, value in fields.items():
        if value is None:
            continue
        if isinstance(value, str) and len(value) > 120:
            value = value[:117] + "..."
        record[key] = value
    logger.log(level, json.dumps(record, ensure_ascii=False, separators=(",", ":")))
    return record


# ---- specific events ------------------------------------------------------
def init_data_rejected(
    *,
    reason: str,
    ip: Optional[str] = None,
    user_id: Optional[int] = None,
    fingerprint: Optional[str] = None,
    path: Optional[str] = None,
) -> dict:
    return _emit(
        "initdata_rejected",
        logging.WARNING,
        reason=reason,
        ip=ip,
        user_id=user_id,
        fp=(fingerprint or "")[:16],
        path=path,
    )


def replay_blocked(*, user_id: Optional[int], ip: Optional[str], fingerprint: Optional[str]) -> dict:
    return _emit(
        "initdata_replay",
        logging.WARNING,
        user_id=user_id,
        ip=ip,
        fp=(fingerprint or "")[:16],
    )


def replay_seen(
    *,
    user_id: Optional[int],
    ip: Optional[str],
    fingerprint: Optional[str],
    path: Optional[str] = None,
) -> dict:
    """A payload reused by the *same* identity — normal on a WebApp cold start.

    Logged at INFO and counted, but not blocked: the signature is valid, fresh
    and belongs to this user. A stolen copy is stopped by the session
    fingerprint check instead of by refusing every repeat.
    """
    return _emit(
        "initdata_replay_benign",
        logging.INFO,
        user_id=user_id,
        ip=ip,
        fp=(fingerprint or "")[:16],
        path=path,
    )


def risk_decision(
    *,
    verdict: str,
    score: int,
    reasons: dict,
    user_id: Optional[int] = None,
    ip: Optional[str] = None,
    path: Optional[str] = None,
) -> dict:
    level = logging.WARNING if verdict in ("block", "stepup") else logging.INFO
    return _emit(
        "risk_decision",
        level,
        verdict=verdict,
        score=score,
        reasons=reasons,
        user_id=user_id,
        ip=ip,
        path=path,
    )


def rate_limited(*, scope: str, identity: str, retry_after: int, path: Optional[str] = None) -> dict:
    return _emit(
        "rate_limited",
        logging.WARNING,
        scope=scope,
        identity=identity[:32],
        retry_after=retry_after,
        path=path,
    )


def fingerprint_drift(*, user_id: int, session_id: Optional[int], changed: list, action: str) -> dict:
    return _emit(
        "fingerprint_drift",
        logging.WARNING,
        user_id=user_id,
        session_id=session_id,
        changed=changed,
        action=action,
    )


def step_up_requested(*, user_id: int, action: str, sent: bool) -> dict:
    return _emit("stepup_requested", logging.INFO, user_id=user_id, action=action, sent=sent)


def step_up_resolved(*, user_id: int, action: str, approved: bool) -> dict:
    return _emit(
        "stepup_resolved",
        logging.INFO if approved else logging.WARNING,
        user_id=user_id,
        action=action,
        approved=approved,
    )


def session_revoked(*, user_id: int, session_id: int, reason: str) -> dict:
    return _emit("session_revoked", logging.INFO, user_id=user_id, session_id=session_id, reason=reason)


# ---- counters for the admin report ---------------------------------------
async def bump(counter: str, ttl: int = 86400) -> int:
    """Increment a named security counter (used by the admin dashboard)."""
    from app.core.seclayer import store

    try:
        return await store.increment(_COUNTER_PREFIX + counter, ttl)
    except Exception:  # noqa: BLE001
        return 0


async def read_counter(counter: str) -> int:
    from app.core.seclayer import store

    try:
        raw = await store.get_value(_COUNTER_PREFIX + counter)
        return int(raw) if raw and raw.isdigit() else 0
    except Exception:  # noqa: BLE001
        return 0
