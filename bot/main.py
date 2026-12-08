"""KinoBot Telegram bot (Aiogram 3).

The bot is only a thin client of the same backend: it opens the WebApp, shows
subscription/balance information and forwards manual payment receipts. All
authorisation happens in the backend — the bot never trusts its own state.
"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
from config import bot_settings
from handlers import menu, payments, start, support
from middlewares import ThrottlingMiddleware

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger("kinobot.bot")

COMMANDS = [
    BotCommand(command="start", description="Boshlash"),
    BotCommand(command="kino", description="Kino ko'rish"),
    BotCommand(command="profil", description="Profilim"),
    BotCommand(command="tariflar", description="Tariflar"),
    BotCommand(command="tolov", description="Hisobni to'ldirish"),
    BotCommand(command="yordam", description="Yordam"),
]


async def set_menu(bot: Bot, *, retries: int = 3) -> bool:
    """Attach the WebApp to the persistent menu button.

    Telegram occasionally answers ``ok: true`` while silently keeping the old
    button (observed with the default `commands` type), so we set it, read it
    back, and retry until the ``web_app`` URL actually matches. A failure here
    must be loud: a bot without a WebApp button is useless.
    """
    await bot.set_my_commands(COMMANDS)

    if not bot_settings.WEBAPP_URL.startswith("https://"):
        logger.error(
            "WEBAPP_URL is not HTTPS (%s) — Telegram refuses to open non-TLS WebApps",
            bot_settings.WEBAPP_URL,
        )
        return False

    target = bot_settings.WEBAPP_URL.rstrip("/")
    button = MenuButtonWebApp(
        text="🎬 Kino ko'rish",
        web_app=WebAppInfo(url=bot_settings.WEBAPP_URL),
    )

    for attempt in range(1, retries + 1):
        try:
            await bot.set_chat_menu_button(menu_button=button)
        except Exception as exc:  # noqa: BLE001
            logger.warning("set_chat_menu_button failed (attempt %s): %s", attempt, exc)
            await asyncio.sleep(2 * attempt)
            continue

        try:
            current = await bot.get_chat_menu_button()
        except Exception as exc:  # noqa: BLE001
            logger.warning("get_chat_menu_button failed (attempt %s): %s", attempt, exc)
            await asyncio.sleep(2 * attempt)
            continue

        url = getattr(getattr(current, "web_app", None), "url", None)
        if url and url.rstrip("/") == target:
            logger.info("WebApp menu button ready: %s", target)
            return True

        logger.warning(
            "menu button not applied yet (attempt %s): type=%s url=%s",
            attempt,
            getattr(current, "type", "?"),
            url,
        )
        await asyncio.sleep(2 * attempt)

    logger.error(
        "WebApp menu button could NOT be verified after %s attempts — "
        "check BotFather /setmenubutton manually",
        retries,
    )
    return False



async def main() -> None:
    problems = bot_settings.validate_for_startup()
    if problems:
        raise RuntimeError(
            "Bot configuration problems:\n  - " + "\n  - ".join(problems)
            + "\nSee .env.example (no secrets are printed here)."
        )

    # Non-fatal: the bot starts, but a feature is degraded. Never print values.
    for warning in bot_settings.startup_warnings():
        logger.warning(warning)

    bot = Bot(
        token=bot_settings.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dispatcher = Dispatcher(storage=MemoryStorage())

    # Anti-flood middleware for messages and callbacks (admins are exempt).
    throttling = ThrottlingMiddleware()
    dispatcher.message.middleware(throttling)
    dispatcher.callback_query.middleware(throttling)

    # Routers: order matters (start first, then menu, payments, support)
    dispatcher.include_router(start.router)
    dispatcher.include_router(menu.router)
    dispatcher.include_router(payments.router)
    dispatcher.include_router(support.router)

    await set_menu(bot)
    logger.info(
        "KinoBot bot started (webapp=%s, admins=%s)",
        bot_settings.WEBAPP_URL,
        len(bot_settings.ADMIN_TELEGRAM_IDS),
    )
    try:
        await dispatcher.start_polling(bot, allowed_updates=dispatcher.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped")
