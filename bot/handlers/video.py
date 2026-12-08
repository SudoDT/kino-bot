"""Bot video intake: receive a file, stage it, hand back a WebApp publish link.

Why the bot does not ask for metadata
-------------------------------------
A chat window cannot render a title field, a genre multi-select and a poster
picker. Instead the bot does the one thing it is good at — moving a large file —
and then links the admin to the panel, where the metadata form lives.

Flow
----
1. admin sends a video (or a document with a video mime type)
2. the bot asks the backend to open a staging row -> gets a token
3. the bot streams the file with ``getFile`` + the upload URL
4. the bot replies with a WebApp button carrying the staging id and token

Size limits are enforced twice: by Telegram (2 GB for bots) and by the backend
while writing, so a mismatched header cannot fill the disk.
"""
from __future__ import annotations

import logging
from typing import Optional

import httpx
from aiogram import F, Router
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from api import post
from config import bot_settings

logger = logging.getLogger(__name__)
router = Router(name="video")

# Telegram Bot API caps bot downloads at 20 MB via getFile for some accounts and
# 2 GB for others; we warn rather than refuse, because the backend limit wins.
SOFT_WARN_MB = 1900


def _is_admin(user_id: int) -> bool:
    return user_id in bot_settings.ADMIN_TELEGRAM_IDS


def _publish_keyboard(staging_id: int, token: str) -> Optional[InlineKeyboardMarkup]:
    """WebApp button that opens the publish form for this upload."""
    url = f"{bot_settings.WEBAPP_URL.rstrip('/')}/admin/staging/{staging_id}?token={token}"
    if not url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📝 Kinoni joylashtirish", web_app=WebAppInfo(url=url))]
        ]
    )


async def _stream_to_backend(
    bot, *, file_id: str, upload_url: str, filename: str, mime: str
) -> bool:
    """Download from Telegram and forward to the staging upload endpoint.

    Streamed in chunks so a 2 GB file never sits in memory.
    """
    headers = {"Accept": "application/json"}
    if bot_settings.BOT_API_SECRET:
        headers["X-Bot-Secret"] = bot_settings.BOT_API_SECRET

    try:
        file = await bot.get_file(file_id)
        source = f"{bot_settings.telegram_file_base}/{file.file_path}"
    except Exception as exc:  # noqa: BLE001
        logger.warning("getFile failed: %s", type(exc).__name__)
        return False

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=15.0)) as client:
            with source  # noqa: F841  (kept explicit for readability)
            async with client.stream("GET", source) as download:
                if download.status_code != 200:
                    logger.warning("telegram download -> %s", download.status_code)
                    return False

                async def chunks():
                    async for block in download.aiter_raw(1024 * 256):
                        if block:
                            yield block

                response = await client.post(
                    upload_url,
                    files={"file": (filename, chunks(), mime)},
                    headers=headers,
                    timeout=httpx.Timeout(3600.0, connect=15.0),
                )
        return response.status_code < 400
    except Exception as exc:  # noqa: BLE001
        logger.warning("staging upload failed: %s", type(exc).__name__)
        return False
