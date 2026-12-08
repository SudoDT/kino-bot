"""Security middleware: default-deny route guard, security headers, safe errors.

Philosophy
----------
Every API path is closed unless explicitly listed in `PUBLIC_ROUTES` or intentionally
public (catalogue metadata, plans, payment webhooks). Requests without a valid Bearer
JWT get a generic 401 so internal reasons are never leaked to the client.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional, Pattern, Tuple

import jwt
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from app.core.config import settings
from app.core.security import decode_token

logger = logging.getLogger(__name__)

GENERIC_UNAUTHORIZED = {"code": "unauthorized", "message": "Avtorizatsiya talab qilinadi"}

# Exact paths that never need a user token. Keep this list minimal.
PUBLIC_ROUTES: Tuple[str, ...] = (
    "/health",
    "/api/v1/health",
    "/api/v1/meta/public",
    "/api/v1/auth/telegram",
    "/api/v1/auth/refresh",
    "/api/v1/auth/logout",
    "/api/v1/plans",
    "/api/v1/genres",
    "/api/v1/mandatory-channels",
    "/api/v1/stars/products",
    # Public advertisement feed + impression counters used by the WebApp player.
    "/api/v1/ads",
    "/api/v1/payments/payme",
    "/api/v1/payments/click/prepare",
    "/api/v1/payments/click/complete",
    "/api/v1/admin/auth/login",
    # Machine-to-machine: guarded by the X-Bot-Secret header, not by a user JWT.
    # The router is mounted under /profile (see app/api/v1/profile.py).
    "/api/v1/profile/support/tickets",
    # Telegram webhook: guarded by X-Telegram-Bot-Api-Secret-Token.
    "/api/v1/telegram/webhook",
    "/openapi.json",
)

# Static assets only. Media files are NOT a public prefix: they go through the
# authorised router in app/api/media.py (HLS tokens, receipts ownership).
PUBLIC_PREFIXES: Tuple[str, ...] = ("/static/", "/assets/")

# GET-only public catalogue endpoints (public metadata, no user data).
PUBLIC_GET_PATTERNS: Tuple[Pattern[str], ...] = (
    re.compile(r"^/api/v1/catalog/home/?$"),
    re.compile(r"^/api/v1/catalog/movies/?$"),
    re.compile(r"^/api/v1/catalog/movies/[^/]+/?$"),
    re.compile(r"^/api/v1/catalog/series/?$"),
    re.compile(r"^/api/v1/catalog/series/[^/]+/?$"),
    re.compile(r"^/api/v1/catalog/search/?$"),
    re.compile(r"^/api/v1/catalog/genres/?$"),
    # nginx auth_request target: the signed stream token is the credential.
    re.compile(r"^/api/v1/stream/verify/?$"),
)

ALWAYS_ALLOWED_PREFIXES: Tuple[str, ...] = ("/docs", "/redoc", "/openapi.json", "/health")


def docs_allowed() -> bool:
    return (not settings.is_production) or settings.BOOTSTRAP_PUBLIC_DOCS


def is_public_path(path: str, method: str) -> bool:
    """Return True when the request may proceed without a verified session."""
    normalized = path.rstrip("/") or "/"

    # Provider callbacks: /api/v1/payments/webhooks/<provider>. Each provider
    # verifies its own signature, so the route existing is not a secret.
    if path.startswith("/api/v1/payments/webhooks/"):
        return True

    # Ad impression/click counters are fire-and-forget from the player.
    if path.startswith("/api/v1/ads/"):
        return True

    if normalized in PUBLIC_ROUTES:
        return True

    if any(path.startswith(prefix) for prefix in PUBLIC_PREFIXES):
        return True

    if any(path.startswith(prefix) for prefix in ALWAYS_ALLOWED_PREFIXES):
        return docs_allowed() and not path.startswith("/api/")

    # Telegram bot webhook is guarded by its own secret-token header.
    if normalized.startswith("/api/v1/telegram/webhook"):
        return True

    if method.upper() == "GET" and any(p.match(path) for p in PUBLIC_GET_PATTERNS):
        return True

    if method.upper() == "OPTIONS":  # CORS preflight
        return True

    return False


def bearer_token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        token = header.split(" ", 1)[1].strip()
        return token or None
    return None




class SecurityMiddleware(BaseHTTPMiddleware):
    """Deny-by-default authorization gate plus hardened response headers."""

    def __init__(self, app: ASGIApp, public_routes: Optional[List[str]] = None) -> None:
        super().__init__(app)
        self.public_routes = tuple(public_routes) if public_routes else PUBLIC_ROUTES

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        method = request.method.upper()

        if path.startswith("/api/") and not is_public_path(path, method):
            token = bearer_token(request)
            if not token:
                return self._unauthorized()

            try:
                payload = decode_token(token, expected_type="access")
            except jwt.ExpiredSignatureError:
                logger.info("Rejected expired token: path=%s ip=%s", path, client_ip(request))
                return self._unauthorized()
            except jwt.PyJWTError:
                # Admin tokens are accepted only under /api/v1/admin/...
                if path.startswith("/api/v1/admin") and is_admin_token(token):
                    return self._harden(await call_next(request))
                logger.warning("Rejected malformed token: path=%s ip=%s", path, client_ip(request))
                return self._unauthorized()

            if path.startswith("/api/v1/admin") and not is_admin_token(token):
                return self._forbidden()

            if not payload.get("sub"):
                return self._unauthorized()

        return self._harden(await call_next(request))

    @staticmethod
    def _unauthorized() -> JSONResponse:
        """Same answer as "not found" — the endpoint's existence never leaks."""
        if settings.UNIFORM_404:
            from app.core.guard import not_found

            return not_found()
        return JSONResponse(status_code=401, content=GENERIC_UNAUTHORIZED)

    @staticmethod
    def _forbidden() -> JSONResponse:
        if settings.UNIFORM_404:
            from app.core.guard import not_found

            return not_found()
        return JSONResponse(
            status_code=403, content={"code": "forbidden", "message": "Ruxsat yo'q"}
        )

    @staticmethod
    def _harden(response):
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        # NOTE: no X-Frame-Options here. The WebApp must be embeddable by Telegram,
        # so clickjacking is controlled by CSP `frame-ancestors` (which correctly
        # whitelists telegram.org and is the modern, granular mechanism).
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "img-src 'self' data: https:; "
            "media-src 'self' blob: https:; "
            "script-src 'self' https://telegram.org; "
            "style-src 'self' 'unsafe-inline'; "
            "connect-src 'self' https:; "
            "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org https://*.t.me;",
        )
        if settings.is_production:
            headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains; preload"
            )
        return response


def client_ip(request: Request) -> Optional[str]:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None

def is_admin_token(token: str) -> bool:
    try:
        decode_token(token, expected_type="admin")
        return True
    except jwt.PyJWTError:
        return False
