"""Session fingerprinting and single-active-session policy.

Design
------
* One user has **one** active WebApp session. A new login revokes the previous
  one so a stolen access token dies as soon as the real user signs in.
* Every session carries a fingerprint:
      - ``ip_24``  : /24 (IPv4) or /48 (IPv6) prefix — tolerant of mobile
                     network roaming but still narrow enough to spot hopping
      - ``ua_hash``: SHA-256 of the user agent
      - ``platform``: Telegram's reported platform
* If the fingerprint drifts mid-session the request is flagged. A single drift
  is tolerated (mobile networks change IP), two independent drifts require
  re-authentication.
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

TOLERATED_DRIFTS = 1


def ip_prefix(ip: Optional[str]) -> str:
    """Coarse network prefix for a client IP (/24 v4, /48 v6)."""
    if not ip:
        return "unknown"
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return "unknown"
    network = 24 if addr.version == 4 else 48
    try:
        return str(ipaddress.ip_network(f"{addr}/{network}", strict=False))
    except ValueError:
        return "unknown"


def ua_hash(user_agent: Optional[str]) -> str:
    return hashlib.sha256((user_agent or "").encode("utf-8")).hexdigest()[:32]


@dataclass
class Fingerprint:
    ip_24: str = "unknown"
    ua_hash: str = ""
    platform: str = ""

    @classmethod
    def build(cls, *, ip: Optional[str], user_agent: Optional[str], platform: Optional[str]) -> "Fingerprint":
        return cls(ip_prefix(ip), ua_hash(user_agent), (platform or "").lower()[:24])

    def drift_against(self, other: "Fingerprint") -> tuple[int, list[str]]:
        """Count independent differences and name them."""
        changed: list[str] = []
        if self.ip_24 != other.ip_24 and "unknown" not in (self.ip_24, other.ip_24):
            changed.append("ip")
        if self.ua_hash and other.ua_hash and self.ua_hash != other.ua_hash:
            changed.append("ua")
        if self.platform and other.platform and self.platform != other.platform:
            changed.append("platform")
        return len(changed), changed

    def as_dict(self) -> dict:
        return {"ip_24": self.ip_24, "ua_hash": self.ua_hash, "platform": self.platform}


@dataclass
class SessionVerdict:
    ok: bool = True
    reason: str = "ok"
    drifts: list[str] = field(default_factory=list)
    requires_step_up: bool = False
    requires_reauth: bool = False


def evaluate_fingerprint(
    stored: dict,
    current: Fingerprint,
    *,
    drift_count: int = 0,
) -> SessionVerdict:
    """Compare the current request against the stored session fingerprint."""
    previous = Fingerprint(
        ip_24=stored.get("ip_24", "unknown"),
        ua_hash=stored.get("ua_hash", ""),
        platform=stored.get("platform", ""),
    )

    count, changed = current.drift_against(previous)
    total = drift_count + count

    if count == 0:
        return SessionVerdict(True, "ok", [], False, False)

    if total <= TOLERATED_DRIFTS:
        logger.info("Session fingerprint drift tolerated: %s", changed)
        return SessionVerdict(True, "drift_tolerated", changed, False, False)

    # Two or more independent changes, or a repeat drift -> force re-login.
    logger.warning("Session fingerprint changed beyond tolerance: %s", changed)
    return SessionVerdict(False, "fingerprint_changed", changed, True, True)


def should_revoke_previous(current_session_id: Optional[int], new_session_id: int) -> bool:
    """Single-session policy: any different session must be revoked."""
    return current_session_id is not None and current_session_id != new_session_id
