"""KinoBot FastAPI application entrypoint."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.media import router as media_router
from app.api.v1 import api_router
from app.core.config import settings
from app.core.errors import AppError
from app.core.guard import GuardMiddleware
from app.core.logging_setup import install as install_logging
from app.core.middleware import SecurityMiddleware
from app.db.session import dispose_engine
from app.services.payments import ensure_default_providers
from app.services.settings_service import load_settings

# One log tree for the API, the bot and every security decision.
install_logging()

logging.basicConfig(
    level=logging.INFO if not settings.DEBUG else logging.DEBUG,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger("kinobot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.db.session import session_scope

    # Fail fast on an insecure configuration instead of silently using defaults.
    settings.assert_startup_ready()
    settings.ensure_dirs()
    async with session_scope() as db:
        await load_settings(db, force=True)
        await ensure_default_providers(db)
    logger.info("KinoBot backend started (env=%s, telegram_only=%s)", settings.ENV, settings.TELEGRAM_ONLY)
    yield
    await dispose_engine()
    logger.info("KinoBot backend stopped")


app = FastAPI(
    title="KinoBot API",
    version="1.0.0",
    description="Onlayn kino platformasi: Telegram WebApp + admin panel uchun yagona backend.",
    lifespan=lifespan,
    docs_url="/docs" if (not settings.is_production or settings.BOOTSTRAP_PUBLIC_DOCS) else None,
    redoc_url="/redoc" if (not settings.is_production or settings.BOOTSTRAP_PUBLIC_DOCS) else None,
    openapi_url="/openapi.json" if (not settings.is_production or settings.BOOTSTRAP_PUBLIC_DOCS) else None,
)

# --- CORS: only the WebApp domain (+ Telegram origins) may call the API ----------
default_origins = [o for o in [settings.WEBAPP_URL, settings.BACKEND_URL] if o]
extra_origins = list(settings.ALLOWED_ORIGINS) + list(settings.TELEGRAM_ALLOWED_ORIGINS)
allow_origins = sorted({o.rstrip("/") for o in default_origins + extra_origins if o})

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,  # required for the httpOnly refresh cookie
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept-Language", "X-Lang"],
    expose_headers=["X-Request-Id"],
    max_age=600,
)

# --- default-deny authorization gate ---------------------------------------------
app.add_middleware(SecurityMiddleware)
# --- Layer 4/5: uniform 404, WAF, rate limiting, response hardening ---------------
# Added last => runs first (Starlette wraps middlewares in reverse order).
app.add_middleware(GuardMiddleware)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    # Layer 4: auth/permission failures must be indistinguishable from "no such
    # route". EXCEPTION: `verification_required` must reach the panel, otherwise
    # the admin sees a blank 404 instead of the geo/camera lock screen. The code
    # itself leaks nothing — it only says "finish your verification".
    if settings.UNIFORM_404 and exc.status_code in (401, 403):
        if exc.code == "verification_required":
            return JSONResponse(status_code=403, content=exc.to_payload())

        from app.core.guard import not_found

        return not_found()
    return JSONResponse(status_code=exc.status_code, content=exc.to_payload())


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Never echo the full input back: it may contain tokens.
    errors = [
        {"field": ".".join(str(p) for p in err.get("loc", []) if p != "body"), "message": err.get("msg", "")}
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={"code": "validation_error", "message": "Ma'lumotlar xato", "details": {"errors": errors}},
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Layer 4: fold 401/403/404 into one identical response."""
    if settings.UNIFORM_404 and exc.status_code in (401, 403, 404):
        from app.core.guard import not_found

        return not_found()
    return JSONResponse(
        status_code=exc.status_code, content={"code": "error", "message": str(exc.detail)}
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    # Log the stack trace server-side only; the client gets a generic 404 shape so
    # it cannot distinguish an internal error from a missing route.
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    if settings.UNIFORM_404:
        from app.core.guard import not_found

        return not_found()
    return JSONResponse(
        status_code=500,
        content={"code": "internal_error", "message": "Ichki xatolik. Keyinroq urinib ko'ring."},
    )


app.include_router(api_router, prefix=settings.API_V1_PREFIX)

# Media is served by an authorised router, never by a raw StaticFiles mount:
# HLS needs a signed token and receipts contain PII (see app/api/media.py).
app.include_router(media_router)


@app.get("/health", tags=["System"])
@app.get(f"{settings.API_V1_PREFIX}/health", tags=["System"])
async def health() -> dict:
    """Minimal health probe: no version, no env, no dependency details."""
    return {"status": "ok"}


@app.get("/robots.txt", include_in_schema=False)
async def robots() -> Response:
    """Layer 4: nothing should be indexed."""
    return Response(
        content="User-agent: *\nDisallow: /\n",
        media_type="text/plain",
        headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "public, max-age=86400"},
    )
