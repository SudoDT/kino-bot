"""Guarded media serving.

`/media` must never be a plain static mount:

* `hls/**`      -> only with a valid short-lived stream token matching the content.
* `receipts/**` -> payment receipts contain PII; only the owner or an admin.
* `temp/**`     -> never served.
* posters/thumbnails/... -> public, but the path is sanitised against traversal.

The same semantics are mirrored by nginx `auth_request` in production; this module
keeps the app itself safe when it is exposed directly (staging, dev, misconfig).
"""
from __future__ import annotations

import mimetypes
import re
from pathlib import Path, PurePosixPath
from typing import Optional

import jwt
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_user
from app.core.config import settings
from app.core.middleware import bearer_token
from app.core.security import decode_stream_token, decode_token
from app.db.session import get_db
from app.models import ManualPaymentRequest, Movie, User

router = APIRouter(tags=["Media"])

PUBLIC_FOLDERS = {"posters", "thumbnails", "advertisements", "movies", "series"}
STREAM_FOLDERS = {"hls"}
PRIVATE_FOLDERS = {"receipts"}
DENIED_FOLDERS = {"temp", "trash", "backups"}

SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._@ -]+$")


class MediaAccessError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message


def resolve_media_path(relative: str) -> tuple[Path, list]:
    """Safely resolve a media path below STORAGE_DIR (rejects traversal)."""
    if not relative or "\\" in relative or "\x00" in relative:
        raise MediaAccessError(400, "invalid_path", "Noto'g'ri yo'l")

    pure = PurePosixPath(relative)
    if pure.is_absolute() or any(part == ".." for part in pure.parts):
        raise MediaAccessError(400, "invalid_path", "Noto'g'ri yo'l")

    parts = [part for part in pure.parts if part not in ("", ".")]
    if not parts or len(parts) > 8:
        raise MediaAccessError(400, "invalid_path", "Noto'g'ri yo'l")
    for part in parts:
        if not SAFE_SEGMENT.match(part):
            raise MediaAccessError(400, "invalid_path", "Noto'g'ri yo'l")

    root = Path(settings.STORAGE_DIR).resolve()
    target = (root / Path(*parts)).resolve()

    if root != target and root not in target.parents:
        raise MediaAccessError(400, "invalid_path", "Noto'g'ri yo'l")
    if not target.is_file():
        raise MediaAccessError(404, "not_found", "Fayl topilmadi")

    return target, parts


def stream_token_claims(request: Request) -> Optional[dict]:
    token = request.query_params.get("token")
    if not token:
        return None
    try:
        return decode_stream_token(token)
    except jwt.PyJWTError:
        return None


def is_admin_request(request: Request) -> bool:
    token = bearer_token(request)
    if not token:
        return False
    try:
        return decode_token(token, expected_type="admin").get("sub") is not None
    except jwt.PyJWTError:
        return False


@router.get("/media/receipts/_auth_check", include_in_schema=False)
async def receipt_auth_check(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Optional[User] = Depends(get_optional_user),
):
    """nginx `auth_request` target for receipts.

    Returns 204 when the caller may read the file referenced by X-Original-URI,
    401/403 otherwise. Mirrors `_authorise_private`.
    """
    original = request.headers.get("x-original-uri") or ""
    parts = [s for s in original.split("?")[0].strip("/").split("/") if s]
    if parts[:1] == ["media"]:
        parts = parts[1:]

    try:
        if not parts or parts[0] != "receipts":
            raise MediaAccessError(403, "forbidden", "Bu fayl sizga tegishli emas")
        await _authorise_private(request, db, user, parts)
    except MediaAccessError as exc:
        return JSONResponse(status_code=exc.status_code, content={"code": exc.code, "message": exc.message})

    return Response(status_code=204)


@router.get("/media/{media_path:path}", include_in_schema=False)
async def serve_media(
    media_path: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Optional[User] = Depends(get_optional_user),
):
    """Single guarded entrypoint for every file under STORAGE_DIR."""
    folder = PurePosixPath(media_path).parts[0] if media_path else ""

    try:
        if folder in DENIED_FOLDERS:
            raise MediaAccessError(404, "not_found", "Fayl topilmadi")

        target, parts = resolve_media_path(media_path)

        # Layer 3: signed URL check (skipped while no key is configured).
        from app.core.media_signing import verify_media_request

        if folder in STREAM_FOLDERS or folder in PUBLIC_FOLDERS:
            requested_path = f"{settings.MEDIA_URL_PREFIX}/{media_path}"
            if not verify_media_request(
                requested_path,
                request.query_params.get("exp"),
                request.query_params.get("sig"),
            ):
                raise MediaAccessError(404, "not_found", "Fayl topilmadi")

        if folder in STREAM_FOLDERS:
            await _authorise_stream(request, db, parts)
        elif folder in PRIVATE_FOLDERS:
            await _authorise_private(request, db, user, parts)
        elif folder not in PUBLIC_FOLDERS:
            raise MediaAccessError(404, "not_found", "Fayl topilmadi")

    except MediaAccessError as exc:
        from app.core.guard import not_found

        # Layer 4: every media rejection is the same 404.
        return not_found()

    media_type, _ = mimetypes.guess_type(str(target))
    no_store = folder in STREAM_FOLDERS | PRIVATE_FOLDERS
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Robots-Tag": "noindex, nofollow",
        "Cache-Control": "no-store" if no_store else "public, max-age=86400",
        "Accept-Ranges": "bytes",
    }
    if media_type:
        headers["Content-Type"] = media_type
    return FileResponse(str(target), headers=headers)


@router.post("/api/v1/media/refresh", include_in_schema=False)
async def refresh_media_signature(
    request: Request,
    user: User = Depends(get_optional_user),
) -> dict:
    """Re-issue signatures for a media path while the player keeps the session alive.

    The player calls this shortly before `exp` so a long viewing session never gets
    a dead URL (Layer 3). Rate limited by GuardMiddleware under /api/v1.
    """
    from app.core.media_signing import sign_media_path, signing_enabled

    if not signing_enabled():
        return {"ok": False, "reason": "signing_disabled"}

    payload = {}
    try:
        payload = await request.json()
    except Exception:
        payload = {}

    paths = payload.get("paths") if isinstance(payload, dict) else None
    if not isinstance(paths, list) or not paths or len(paths) > 20:
        from app.core.guard import not_found

        return not_found()

    result = {}
    for path in paths:
        if not isinstance(path, str) or not path.startswith(settings.MEDIA_URL_PREFIX + "/"):
            continue
        if ".." in path or "\x00" in path:
            continue
        result[path] = sign_media_path(path)
    return {"ok": True, "urls": result, "expires_in": settings.MEDIA_URL_TTL_SECONDS}


async def _authorise_stream(request: Request, db: AsyncSession, parts: list) -> None:
    """HLS files require a stream token bound to the *exact* content folder."""
    claims = stream_token_claims(request)
    if not claims:
        raise MediaAccessError(401, "stream_token_required", "Stream token kerak")

    if claims.get("type") != "stream":
        raise MediaAccessError(403, "invalid_stream_token", "Token turi noto'g'ri")

    movie_id = claims.get("mid")
    episode_id = claims.get("eid")
    if not movie_id and not episode_id:
        raise MediaAccessError(403, "invalid_stream_token", "Token kontentga bog'lanmagan")

    kind = "movies" if movie_id else "episodes"
    content_id = str(movie_id or episode_id)

    # Exact segment comparison -> "..", prefixes and sibling ids cannot match.
    if len(parts) < 4 or parts[0] != "hls" or parts[1] != kind or parts[2] != content_id:
        raise MediaAccessError(403, "stream_token_mismatch", "Token boshqa kontentga tegishli")

    from app.services.subscription_service import resolve_access

    subscriber_id = int(claims.get("sub") or 0)
    subscriber = await db.get(User, subscriber_id) if subscriber_id else None
    if subscriber is None or subscriber.is_banned:
        raise MediaAccessError(403, "subscription_required", "Obuna talab qilinadi")

    access = await resolve_access(db, subscriber)
    level = await _content_access_level(db, movie_id, episode_id)
    if level != "free" and not access.can_watch_access_level(level):
        raise MediaAccessError(403, "subscription_required", "Obuna talab qilinadi")


async def _authorise_private(request: Request, db: AsyncSession, user: Optional[User], parts: list) -> None:
    """Receipts are readable only by their owner or an admin."""
    if is_admin_request(request):
        return
    if user is None:
        raise MediaAccessError(401, "unauthorized", "Avtorizatsiya talab qilinadi")

    relative = "/".join(parts)
    owner_stmt = select(ManualPaymentRequest.user_id).where(
        ManualPaymentRequest.receipt_path == relative
    )
    owner_id = (await db.execute(owner_stmt)).scalars().first()
    if owner_id is None or owner_id != user.id:
        # Same answer for "not yours" and "does not exist" (no enumeration oracle).
        raise MediaAccessError(403, "forbidden", "Bu fayl sizga tegishli emas")


async def _content_access_level(db: AsyncSession, movie_id, episode_id) -> str:
    from app.models import Episode
    from app.services.stream_service import resolve_episode_access

    if movie_id:
        movie = await db.get(Movie, int(movie_id))
        if movie is None:
            raise MediaAccessError(404, "content_not_found", "Kontent topilmadi")
        return str(getattr(movie.access_level, "value", movie.access_level))

    episode = await db.get(Episode, int(episode_id))
    if episode is None:
        raise MediaAccessError(404, "content_not_found", "Qism topilmadi")
    series, _season = await resolve_episode_access(db, episode)
    return str(getattr(series.access_level, "value", series.access_level))
