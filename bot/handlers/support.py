"""/yordam: support info and free-form messages forwarded to the admin chat."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import bot_settings
from keyboards import main_keyboard, support_keyboard
from textsafe import escape_html

logger = logging.getLogger(__name__)
router = Router(name="support")

MAX_TICKET_LENGTH = 3500


class SupportFlow(StatesGroup):
    waiting_message = State()


@router.message(Command("yordam"))
@router.message(F.text == "🆘 Yordam")
async def help_menu(message: Message) -> None:
    await message.answer(
        "🆘 <b>Yordam</b>\n\n"
        "Savollaringiz bormi? Quyidagi tugmalardan foydalaning.\n\n"
        f"📞 Support: {escape_html(bot_settings.SUPPORT_URL)}",
        reply_markup=support_keyboard(),
    )


@router.callback_query(F.data == "write_ticket")
async def start_ticket(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SupportFlow.waiting_message)
    await callback.message.answer("✍️ Murojaatingizni yozing. Bekor qilish: /cancel")
    await callback.answer()


@router.message(SupportFlow.waiting_message)
async def receive_ticket(message: Message, state: FSMContext, bot) -> None:
    await state.clear()
    text = (message.text or "").strip()

    if len(text) < 5:
        await message.answer("Iltimos, murojaatni batafsil yozing (kamida 5 belgi).")
        return
    if len(text) > MAX_TICKET_LENGTH:
        await message.answer(
            f"❌ Murojaat juda uzun (maksimal {MAX_TICKET_LENGTH} belgi). Qisqartirib yuboring."
        )
        return

    if bot_settings.SUPPORT_CHAT_ID:
        # Every user-controlled value is escaped: Telegram renders HTML here, so an
        # unescaped "</b><a href=...>" would inject content into the admin chat.
        try:
            await bot.send_message(
                bot_settings.SUPPORT_CHAT_ID,
                "🆘 <b>Yangi murojaat</b>\n\n"
                f"👤 {escape_html(message.from_user.full_name, limit=100)}\n"
                f"🆔 <code>{message.from_user.id}</code>\n\n"
                f"{escape_html(text, limit=MAX_TICKET_LENGTH)}",
            )
        except TelegramRetryAfter as exc:
            logger.warning("Support forward flood wait %ss", exc.retry_after)
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            logger.warning("Support forward failed: %s", exc)
        except Exception as exc:  # network errors — the user must still get an answer
            logger.warning("Support forward unexpected error: %s", exc)

    await message.answer("✅ Murojaat qabul qilindi. Tez orada javob beramiz.", reply_markup=main_keyboard())
