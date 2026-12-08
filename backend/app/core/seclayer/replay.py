"""Replay protection for initData payloads.

A captured ``initData`` is valid for five minutes, so an attacker who steals
one could re-use it. Every successful verification therefore burns the payload:
its SHA-256 fingerprint is stored with ``SETNX`` and a TTL equal to the remaining
freshness window.

* Redis path is atomic across workers.
* The in-process fallback is correct for a single worker only (documented).
"""
from __future__ import annotations

import logging
from typing import Optional

from app.core.seclayer import store
from app.core.seclayer.verify import init_data_fingerprint, init_data_ttl

logger = logging.getLogger(__name__)

KEY_PREFIX = "kb:replay:initdata:"


async def claim(raw: str, auth_date: int, *, user_id: Optional[int] = None) -> bool:
    """Mark a payload as used.

    Returns ``True`` the first time a payload is seen and ``False`` for every
    replay. Never raises: if the backing store is broken we fail **closed**
    (treat the payload as a replay) so a broken store cannot become a bypass.
    """
    fingerprint = init_data_fingerprint(raw)
    ttl = init_data_ttl(auth_date)

    try:
        first_time = await store.set_if_absent(KEY_PREFIX + fingerprint, "1", ttl)
    except Exception as exc:  # noqa: BLE001
        logger.error("Replay guard store failure (%s); rejecting payload", type(exc).__name__)
        return False

    if not first_time:
        logger.warning(
            "initData replay blocked: user=%s fingerprint=%s…",
            user_id,
            fingerprint[:12],
        )
    return first_time


async def is_used(raw: str) -> bool:
    """True when this payload has already been consumed (read-only check)."""
    fingerprint = init_data_fingerprint(raw)
    try:
        return await store.get_value(KEY_PREFIX + fingerprint) is not None
    except Exception:  # noqa: BLE001
        return False
