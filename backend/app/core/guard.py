"""Layer 4 + 5: uniform 404, security headers, WAF and rate limiting.

* **Uniform 404** — unauthenticated callers, bad tokens, unknown paths and forbidden
  paths all get the same body/headers, so endpoint existence never leaks.
* **WAF** — scanner paths and oversized bodies get the same 404 and an exponential
  IP block.
* **Rate limiting** — per-IP and per-user buckets, different ceilings per route
  class, always TTL-bounded.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Dict, List, Optional, Tuple

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.core.config import settings
from app.core.middleware import client_ip
from app.core.security import decode_token

logger = logging.getLogger(__name__)

NOT_FOUND_BODY = {"detail": "Not Found"}
INTERNAL_MARKERS = ("file or directory", "Traceback", "/srv/", "/home/", "sqlalchemy")

SCANNER_PATHS = re.compile(
    r"(?:^|/)("
    r"\.env|\.git|\.svn|\.hg|\.aws|\.docker|\.kube|"
    r"wp-login|wp-admin|wp-content|xmlrpc|"
    r"phpmyadmin|pma|adminer|admin\.php|"
    r"server-status|actuator|"
    r"config\.php|backup\.(?:sql|zip|tar|gz)|db\.(?:sql|dump)|"
    r"\.DS_Store|\.idea|\.vscode|"
    r"vendor/phpunit|shell\.php|eval-stdin"
    r")",
    re.IGNORECASE,
)

SCANNER_AGENTS = re.compile(
    r"(sqlmap|nikto|nmap|masscan|zgrab|nuclei|wpscan|dirbuster|gobuster|feroxbuster|"
    r"acunetix|nessus|openvas|netsparker|appscan|hydra|w3af)",
    re.IGNORECASE,
)


class IpBlockList:
    """Exponential IP blocks with TTL so memory stays bounded."""

    def __init__(self) -> None:
        self._blocks: Dict[str, Tuple[int, float]] = {}
        self._hits: Dict[str, List[float]] = {}

    def record_hit(self, ip: str, window: int = 60) -> int:
        now = time.time()
        hits = self._hits.setdefault(ip, [])
        hits[:] = [ts for ts in hits if now - ts <= window]
        hits.append(now)
        if len(self._hits) > 5000:
            for key, values in list(self._hits.items()):
                if not values or now - values[-1] > 600:
                    self._hits.pop(key, None)
        return len(hits)

    def block(self, ip: str) -> int:
        level, _until = self._blocks.get(ip, (0, 0.0))
        ladder = settings.WAF_BLOCK_SECONDS or [60, 600, 3600]
        seconds = ladder[min(level, len(ladder) - 1)]
        self._blocks[ip] = (min(level + 1, len(ladder)), time.time() + seconds)
        return int(seconds)

    def remaining(self, ip: str) -> int:
        _level, until = self._blocks.get(ip, (0, 0.0))
        left = int(until - time.time())
        return left if left > 0 else 0

    def is_whitelisted(self, ip: Optional[str]) -> bool:
        return bool(ip) and ip in set(settings.WAF_WHITELIST_IPS)


class Buckets:
    """Sliding-window counters with TTL pruning."""

    def __init__(self) -> None:
        self._data: Dict[str, List[float]] = {}

    def hit(self, key: str, limit: int, window: int = 60) -> Tuple[bool, int]:
        now = time.time()
        bucket = self._data.setdefault(key, [])
        bucket[:] = [ts for ts in bucket if now - ts <= window]
        if len(bucket) >= limit:
            return False, max(1, int(window - (now - bucket[0])))
        bucket.append(now)
        if len(self._data) > 20_000:
            for k, v in list(self._data.items()):
                if not v or now - v[-1] > 300:
                    self._data.pop(k, None)
        return True, 0


blocklist = IpBlockList()
buckets = Buckets()


def _route_class(path: str) -> Tuple[str, int]:
    """Return (scope, per-minute limit) for a path.

    Every branch must return, otherwise rate limiting crashes the request.
    """
    if path.startswith("/api/v1/auth"):
        return "auth", settings.RATE_LIMIT_AUTH_PER_MINUTE
    if path.startswith("/api/v1/catalog/search"):
        return "search", settings.RATE_LIMIT_SEARCH_PER_MINUTE
    if path.startswith("/media/") or path.startswith("/api/v1/stream") or path.endswith("/stream"):
        return "media", settings.RATE_LIMIT_MEDIA_PER_MINUTE
    return "api", settings.RATE_LIMIT_API_PER_MINUTE


class GuardMiddleware(BaseHTTPMiddleware):
    """Uniform 404 + WAF + rate limiting in a single pass."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        ip = client_ip(request)

        if settings.WAF_ENABLED and ip and not _is_trusted(ip):
            remaining = blocklist.remaining(ip)
            if remaining:
                return not_found(retry_after=remaining)

            if SCANNER_PATHS.search(path) or SCANNER_AGENTS.search(
                request.headers.get("user-agent", "")
            ):
                blocklist.record_hit(ip)
                seconds = blocklist.block(ip)
                logger.warning("WAF blocked scanner: ip=%s path=%s block=%ss", ip, path, seconds)
                return not_found()

            declared = request.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > settings.WAF_MAX_BODY_BYTES:
                blocklist.record_hit(ip)
                logger.warning("WAF blocked oversized body: ip=%s size=%s", ip, declared)
                return not_found()

        if settings.RATE_LIMIT_ENABLED:
            scope, limit = _route_class(path)
            if ip:
                allowed, retry = buckets.hit(f"{scope}:ip:{ip}", limit)
                if not allowed:
                    logger.info("Rate limited (ip): ip=%s scope=%s", ip, scope)
                    return not_found(retry_after=retry)

            user_id = _user_id_from_bearer(request)
            if user_id is not None:
                allowed, retry = buckets.hit(
                    f"{scope}:user:{user_id}", settings.RATE_LIMIT_USER_PER_MINUTE
                )
                if not allowed:
                    logger.info("Rate limited (user): user=%s scope=%s", user_id, scope)
                    return not_found(retry_after=retry)

        return harden(await call_next(request))


def _is_trusted(ip: str) -> bool:
    from app.api.deps import is_trusted_proxy

    return blocklist.is_whitelisted(ip) or is_trusted_proxy(ip)


def _user_id_from_bearer(request: Request) -> Optional[int]:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    try:
        payload = decode_token(header.split(" ", 1)[1].strip(), expected_type="access")
        return int(payload.get("sub"))
    except Exception:
        return None


def not_found(retry_after: int = 0) -> JSONResponse:
    """The single rejection shape used across the whole application."""
    headers = {
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    if retry_after:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(status_code=404, content=NOT_FOUND_BODY, headers=headers)


def harden(response: Response) -> Response:
    """Strip fingerprints and add the security headers on every response.

    Must never raise: header mutation on an already-sent response would turn a
    normal reply into a 500, so every step is defensive.
    """
    try:
        headers = response.headers
    except AttributeError:  # pragma: no cover - non-Response object
        return response

    for name in ("server", "x-powered-by", "x-aspnet-version", "x-runtime"):
        try:
            if name in headers:
                del headers[name]
        except (KeyError, TypeError):  # pragma: no cover - immutable header view
            pass

    defaults = {
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
        "Cross-Origin-Opener-Policy": "same-origin",
        "X-Permitted-Cross-Domain-Policies": "none",
        "Content-Security-Policy": (
            "default-src 'self'; "
            "img-src 'self' data: https:; "
            "media-src 'self' blob: https:; "
            "script-src 'self' https://telegram.org; "
            "style-src 'self' 'unsafe-inline'; "
            "connect-src 'self' https:; "
            "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org https://*.t.me"
        ),
    }
    if settings.is_production:
        defaults["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    for name, value in defaults.items():
        try:
            if name.lower() not in {k.lower() for k in headers.keys()}:
                headers[name] = value
        except (TypeError, AttributeError):  # pragma: no cover
            pass

    # Never let an internal error payload (path/traceback) reach the client.
    if response.status_code >= 500:
        body = getattr(response, "body", None) or b""
        if isinstance(body, (bytes, bytearray)) and any(
            marker.encode() in body for marker in INTERNAL_MARKERS
        ):
            return not_found()

    return response

    return "api", settings.RATE_LIMIT_API_PER_MINUTE
