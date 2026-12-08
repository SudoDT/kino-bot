"""Aggregated API v1 router."""
from fastapi import APIRouter

from app.api.v1 import (
    admin_auth,
    admin_content,
    admin_payments,
    admin_studio,
    admin_users,
    admin_verification,
    auth,
    billing,
    catalog,
    meta,
    playback,
    profile,
    stars,
    telegram_webhook,
)

api_router = APIRouter()
api_router.include_router(meta.router)
api_router.include_router(auth.router)
api_router.include_router(catalog.router)
api_router.include_router(playback.router)
api_router.include_router(profile.router)
api_router.include_router(billing.router)
api_router.include_router(stars.router)
api_router.include_router(telegram_webhook.router)

# Admin surface: every route requires an admin JWT with the right role.
api_router.include_router(admin_auth.router, prefix="/admin")
api_router.include_router(admin_users.router, prefix="/admin")
api_router.include_router(admin_content.router, prefix="/admin")
api_router.include_router(admin_payments.router, prefix="/admin")
# Studio: media uploads, transcoding, series/seasons/episodes, ads, channels.
api_router.include_router(admin_studio.router, prefix="/admin")
# Verification (geo + camera) and the unified log viewer.
api_router.include_router(admin_verification.router, prefix="/admin")

__all__ = ["api_router"]



