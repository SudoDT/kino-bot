"""Video storage, FFmpeg HLS transcoding and temporary signed stream URLs."""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.base import utcnow
from app.models import QUALITY_HEIGHT, VideoFile, VideoStatus

logger = logging.getLogger(__name__)

QUALITY_ORDER = ["240p", "360p", "720p", "1080p"]
BITRATES = {"240p": 350, "360p": 700, "720p": 2200, "1080p": 4500}


def storage_root() -> Path:
    return Path(settings.STORAGE_DIR)


def hls_dir_for(kind: str, content_id: int, quality: str) -> Path:
    return storage_root() / "hls" / kind / str(content_id) / quality


def media_url(relative_path: Optional[str]) -> Optional[str]:
    """Public URL for a stored file.

    Layer 3: the URL is signed (`?exp=..&sig=..`) so it cannot be reused forever.
    Done here so every API payload (posters, thumbnails, ads, subtitles) gets a
    short-lived link without touching each serialiser.
    """
    if not relative_path:
        return None
    from app.core.media_signing import sign_media_path

    cleaned = relative_path.replace("\\", "/").lstrip("/")
    return sign_media_path(f"{settings.MEDIA_URL_PREFIX}/{cleaned}")


def ffmpeg_available() -> bool:
    return shutil.which(settings.FFMPEG_BIN) is not None


def probe_duration(path: Path) -> Optional[int]:
    """Return media duration in seconds using ffprobe when available."""
    if shutil.which(settings.FFPROBE_BIN) is None:
        return None
    try:
        result = subprocess.run(
            [
                settings.FFPROBE_BIN,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        data = json.loads(result.stdout or "{}")
        return int(float(data.get("format", {}).get("duration", 0))) or None
    except Exception:  # pragma: no cover - depends on ffprobe presence
        return None


def build_ffmpeg_command(source: Path, out_dir: Path, quality: str) -> List[str]:
    height = QUALITY_HEIGHT[quality]
    bitrate = BITRATES[quality]
    playlist = out_dir / "index.m3u8"
    return [
        settings.FFMPEG_BIN,
        "-y",
        "-i",
        str(source),
        "-vf",
        f"scale=-2:{height}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-profile:v",
        "main",
        "-crf",
        "21",
        "-maxrate",
        f"{bitrate}k",
        "-bufsize",
        f"{bitrate * 2}k",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ac",
        "2",
        "-hls_time",
        str(settings.HLS_SEGMENT_SECONDS),
        "-hls_playlist_type",
        "vod",
        "-hls_segment_filename",
        str(out_dir / "seg_%05d.ts"),
        "-f",
        "hls",
        str(playlist),
    ]


async def transcode_quality(source: Path, kind: str, content_id: int, quality: str) -> Tuple[bool, str]:
    """Run FFmpeg for a single quality. Returns (success, message)."""
    out_dir = hls_dir_for(kind, content_id, quality)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not ffmpeg_available():
        return False, "FFmpeg topilmadi. Serverga o'rnating: apt install -y ffmpeg"

    cmd = build_ffmpeg_command(source, out_dir, quality)
    try:
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await process.communicate()
        if process.returncode != 0:
            return False, (stderr.decode("utf-8", "ignore")[-1500:] or "FFmpeg xatosi")
        return True, "ok"
    except FileNotFoundError:
        return False, "FFmpeg bajariladigan fayl topilmadi"
    except Exception as exc:  # pragma: no cover
        return False, str(exc)


async def transcode_content(
    db: AsyncSession,
    *,
    kind: str,  # "movies" | "episodes"
    content_id: int,
    source_path: Path,
    qualities: Optional[List[str]] = None,
) -> List[VideoFile]:
    """Transcode a source file into all requested qualities and persist VideoFile rows."""
    qualities = qualities or settings.TRANSCODE_QUALITIES
    is_movie = kind == "movies"
    duration = probe_duration(source_path)

    existing = (
        await db.execute(
            select(VideoFile).where(
                VideoFile.movie_id == content_id if is_movie else VideoFile.episode_id == content_id
            )
        )
    ).scalars().all()
    by_quality = {row.quality: row for row in existing}
    rows: List[VideoFile] = []

    for quality in qualities:
        ok, message = await transcode_quality(source_path, kind, content_id, quality)
        row = by_quality.get(quality)
        if row is None:
            row = VideoFile(
                movie_id=content_id if is_movie else None,
                episode_id=None if is_movie else content_id,
                quality=quality,
            )
            db.add(row)
        row.height = QUALITY_HEIGHT.get(quality)
        row.bitrate_kbps = BITRATES.get(quality)
        row.source_path = str(source_path).replace("\\", "/")
        row.duration_seconds = duration
        if ok:
            row.status = VideoStatus.READY
            row.hls_path = f"hls/{kind}/{content_id}/{quality}/index.m3u8"
            row.error_message = None
            row.processed_at = utcnow()
            try:
                row.size_bytes = sum(
                    f.stat().st_size for f in hls_dir_for(kind, content_id, quality).glob("*") if f.is_file()
                )
            except OSError:
                row.size_bytes = None
        else:
            row.status = VideoStatus.FAILED
            row.error_message = message
            logger.warning("Transcode failed (%s %s %s): %s", kind, content_id, quality, message)
        rows.append(row)

    ready = [r.quality for r in rows if r.status == VideoStatus.READY]
    if ready:
        write_master_playlist(kind, content_id, ready)
    await db.commit()
    for row in rows:
        await db.refresh(row)
    return rows



def master_playlist(qualities: List[str]) -> str:
    lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    for quality in [q for q in QUALITY_ORDER if q in qualities]:
        height = QUALITY_HEIGHT[quality]
        bandwidth = BITRATES[quality] * 1000
        lines.append(f"#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},RESOLUTION={int(height * 16 / 9)}x{height}")
        lines.append(f"{quality}/index.m3u8")
    return "\n".join(lines) + "\n"


def write_master_playlist(kind: str, content_id: int, qualities: List[str]) -> str:
    """Create master.m3u8 and return its relative storage path."""
    base = storage_root() / "hls" / kind / str(content_id)
    base.mkdir(parents=True, exist_ok=True)
    (base / "master.m3u8").write_text(master_playlist(qualities), encoding="utf-8")
    return f"hls/{kind}/{content_id}/master.m3u8"
