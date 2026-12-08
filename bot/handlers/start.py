"""/start: welcomes the user and optionally verifies mandatory channel membership."""
from __future__ import annotations

import asyncio
import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, Message

from api import get
from keyboards import WELCOME, channels_keyboard, main_keyboard, webapp_button
from textsafe import escape_html, sanitize_start_payload

logger = logging.getLogger(__name__)
router = Router(name="start")

# Short-lived membership cache: avoids hammering getChatMember on every click
# while still re-checking often enough that leaving a channel is noticed.
MEMBERSHIP_TTL_SECONDS = 120
_membership_cache: dict[tuple[int, str], tuple[bool, float]] = {}


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, bot) -> None:
    # The deep-link payload is user-controlled: validate + escape it.
    payload = sanitize_start_payload(command.args)
    text = WELCOME
    if payload:
        text += f"\n\n🎁 Taklif kodi: <code>{escape_html(payload, limit=64)}</code>"

    await message.answer(text, reply_markup=main_keyboard())
    await message.answer(
        "Kinoni hoziroq ochish uchun tugma:",
        reply_markup=webapp_button(),
    )


@router.message(Command("kino"))
@router.message(F.text == "🎬 Kino ko'rish")
async def open_webapp(message: Message) -> None:
    await message.answer("🍿 Kino kutubxonasi:", reply_markup=webapp_button())


async def _is_member(bot, chat_id: str, user_id: int) -> bool | None:
    """Return True/False for membership, or None when the check is impossible.

    `None` (bot is not an admin, channel missing, Telegram error) must NOT be
    treated as "member" — the caller decides the fail-safe behaviour.
    """
    key = (user_id, str(chat_id))
    cached = _membership_cache.get(key)
    now = time.time()
    if cached and now - cached[1] < MEMBERSHIP_TTL_SECONDS:
        return cached[0]

    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramRetryAfter as exc:
        logger.warning("getChatMember flood wait %ss (%s)", exc.retry_after, chat_id)
        await asyncio.sleep(min(exc.retry_after, 5))
        return None
    except (TelegramBadRequest, TelegramForbiddenError) as exc:
        logger.warning("getChatMember failed for %s: %s", chat_id, exc)
        return None
    except Exception as exc:  # network/transport — never crash the handler
        logger.warning("getChatMember unexpected error for %s: %s", chat_id, exc)
        return None

    is_member = member.status not in {"left", "kicked"}
    _membership_cache[key] = (is_member, now)
    return is_member


@router.callback_query(F.data == "check_membership")
async def check_membership(callback: CallbackQuery, bot) -> None:
    """Verify channel membership through the Bot API."""
    channels = await get("/mandatory-channels") or []
    if not isinstance(channels, list):
        channels = []

    missing: list[dict] = []
    unverified: list[dict] = []

    for channel in channels:
        if not isinstance(channel, dict) or not channel.get("chat_id"):
            continue
        result = await _is_member(bot, channel["chat_id"], callback.from_user.id)
        if result is False:
            missing.append(channel)
        elif result is None:
            unverified.append(channel)

    if missing:
        await callback.answer("Avval kanallarga obuna bo'ling", show_alert=True)
        await callback.message.answer(
            "📢 Hali obuna bo'lmagan kanallar:", reply_markup=channels_keyboard(missing)
        )
        return

    if unverified:
        # Fail-safe, not fail-open: we could not verify, so we do not grant access
        # silently. The user is told to contact support instead of being blocked
        # with no explanation.
        logger.warning(
            "Membership unverified for user=%s channels=%s",
            callback.from_user.id,
            [c.get("chat_id") for c in unverified],
        )
        await callback.answer("Tekshirib bo'lmadi", show_alert=True)
        await callback.message.answer(
            "⚠️ Obunani tekshirib bo'lmadi (bot kanalda admin emas yoki kanal topilmadi).\n"
            "Iltimos, yordam xizmatiga murojaat qiling yoki keyinroq qayta urinib ko'ring.",
        )
        return

    await callback.answer("Rahmat! ✅")
    await callback.message.answer(
        "✅ Obuna tasdiqlandi. Kinolarni tomosha qilishingiz mumkin!",
        reply_markup=webapp_button(),
    )
