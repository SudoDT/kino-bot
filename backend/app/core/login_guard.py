"""Brute-force protection for password logins (admin panel).

Two independent counters:
  * per IP     -> stops a single host from spraying many accounts
  * per account-> stops a botnet from spraying one account

State is in-process (shared via Redis when configured). Failed attempts are kept
in memory only; they never touch the database or the logs with credentials.
"""
from __future__ import annotations

import time
from typing import Dict, Tuple

from app.api.deps import rate_limited
from app.core.config import settings
from app.core.errors import RateLimitError

# account key -> (failure count, first failure ts, locked_until ts)
_account_failures: Dict[str, Tuple[int, float, float]] = {}

WINDOW_SECONDS = 15 * 60          # failures are counted within 15 minutes
ACCOUNT_MAX_FAILURES = 5          # then the account is locked
LOCK_SECONDS = 15 * 60            # lock duration after exceeding the limit


def _key(kind: str, value: str) -> str:
    return f"{kind}:{value.strip().lower()[:190]}"


def reset_login_failures(kind: str, value: str) -> None:
    _account_failures.pop(_key(kind, value), None)


def _prune(now: float) -> None:
    if len(_account_failures) < 5000:
        return
    for key, (_count, first_ts, locked_until) in list(_account_failures.items()):
        if locked_until < now and now - first_ts > WINDOW_SECONDS:
            _account_failures.pop(key, None)


async def check_login_allowed(*, ip: str | None, account: str) -> None:
    """Raise RateLimitError when this IP or account must not attempt a login."""
    now = time.time()
    key = _key("acct", account)
    entry = _account_failures.get(key)

    if entry is not None:
        _count, _first_ts, locked_until = entry
        if locked_until > now:
            retry_in = int(locked_until - now)
            raise RateLimitError(
                f"Juda ko'p noto'g'ri urinish. {retry_in // 60 + 1} daqiqadan so'ng urinib ko'ring.",
                code="account_locked",
                details={"retry_after": retry_in},
            )

    if ip:
        # Hard per-IP cap regardless of the account being tried.
        await rate_limited(f"login_ip:{ip}", settings.RATE_LIMIT_LOGIN_PER_MINUTE)


def register_login_failure(*, account: str) -> None:
    now = time.time()
    _prune(now)
    key = _key("acct", account)
    count, first_ts, _locked = _account_failures.get(key, (0, now, 0.0))

    if now - first_ts > WINDOW_SECONDS:
        count, first_ts = 0, now

    count += 1
    locked_until = now + LOCK_SECONDS if count >= ACCOUNT_MAX_FAILURES else 0.0
    _account_failures[key] = (count, first_ts, locked_until)
