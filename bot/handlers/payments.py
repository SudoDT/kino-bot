"""Manual payment receipts.

Two paths exist and both must reach the backend so the admin can approve them:
  * WebApp upload  -> POST /wallet/manual-receipt (multipart)
  * Bot photo/PDF  -> forwarded to the support chat AND reported to the backend
                      as a support ticket so nothing is lost if the chat admin
                      is offline.
"""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from api import format_money, post
from config import bot_settings
from keyboards import main_keyboard
from textsafe import escape_html

logger = logging.getLogger(__name__)
router = Router(name="payments")

MIN_AMOUNT = 1_000
MAX_AMOUNT = 100_000_000


class ReceiptFlow(StatesGroup):
    waiting_amount = State()
    waiting_receipt = State()


@router.callback_query(F.data == "payment_receipt")
async def ask_amount(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(ReceiptFlow.waiting_amount)
    await callback.message.answer(
        f"💰 To'lov summasini so'mda kiriting "
        f"({format_money(MIN_AMOUNT)} — {format_money(MAX_AMOUNT)}).\n"
        "Bekor qilish uchun /cancel"
    )
    await callback.answer()


@router.message(ReceiptFlow.waiting_amount)
async def got_amount(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", "").replace("\u00a0", "")

    if not raw.isdigit():
        await message.answer("Iltimos, faqat raqam kiriting (masalan: 50000).")
        return

    amount = int(raw)
    if amount < MIN_AMOUNT:
        await message.answer(f"Minimal summa {format_money(MIN_AMOUNT)}.")
        return
    if amount > MAX_AMOUNT:
        await message.answer(f"Maksimal summa {format_money(MAX_AMOUNT)}.")
        return

    await state.update_data(amount=amount)
    await state.set_state(ReceiptFlow.waiting_receipt)
    await message.answer("📸 Endi to'lov chekini rasm yoki PDF sifatida yuboring.")


@router.message(ReceiptFlow.waiting_receipt, F.photo | F.document)
async def got_receipt(message: Message, state: FSMContext, bot) -> None:
    """Receipt photo/PDF.

    The state filter and the content filters are separate arguments on purpose:
    aiogram ANDs them internally. Writing `ReceiptFlow.waiting_receipt & F.photo`
    raises `TypeError: unsupported operand type(s) for &: 'State' and 'NoneType'`
    whenever *any* message arrives that matches neither photo nor document.
    """
    data = await state.get_data()
    amount = int(data.get("amount", 0))
    await state.clear()

    document = message.document
    if document is not None:
        mime = (document.mime_type or "").lower()
        allowed = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
        if mime not in allowed:
            await message.answer(
                "❌ Faqat JPG, PNG, WEBP yoki PDF yuborilishi mumkin.", reply_markup=main_keyboard()
            )
            return
        if (document.file_size or 0) > 8 * 1024 * 1024:
            await message.answer("❌ Fayl hajmi 8 MB dan oshmasligi kerak.", reply_markup=main_keyboard())
            return

    user = message.from_user
    safe_name = escape_html(user.full_name, limit=100)
    file_id = message.photo[-1].file_id if message.photo else document.file_id  # type: ignore[union-attr]

    # 1) Notify the support chat (fast path for a human admin).
    chat_delivered = False
    if bot_settings.SUPPORT_CHAT_ID:
        caption = (
            "🧾 <b>Yangi to'lov cheki</b>\n\n"
            f"👤 {safe_name}\n"
            f"🆔 <code>{user.id}</code>\n"
            f"💵 Summa: <b>{format_money(amount)}</b>"
        )
        try:
            if message.photo:
                await bot.send_photo(bot_settings.SUPPORT_CHAT_ID, file_id, caption=caption)
            else:
                await bot.send_document(bot_settings.SUPPORT_CHAT_ID, file_id, caption=caption)
            chat_delivered = True
        except TelegramRetryAfter as exc:
            logger.warning("Receipt forward flood wait %ss", exc.retry_after)
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            logger.warning("Receipt forward failed: %s", exc)
        except Exception as exc:
            logger.warning("Receipt forward unexpected error: %s", exc)

    # 2) Persist a support ticket in the backend so the payment is not lost when the
    #    chat message is missed. Nothing is credited here — only the admin API can.
    ticket = await post(
        "/profile/support/tickets",
        {
            "subject": f"To'lov cheki: {amount}",
            "message": (
                f"Telegram foydalanuvchi {user.id} ({user.full_name}) to'lov chekini yubordi.\n"
                f"Summa: {amount} so'm\nfile_id: {file_id}"
            ),
            "source": "telegram",
            "telegram_id": user.id,
        },
    )

    if chat_delivered or ticket:
        await message.answer(
            "✅ Chek adminga yuborildi. Tasdiqlangach balansingiz qo'shiladi (odatda 30 daqiqa).",
            reply_markup=main_keyboard(),
        )
    else:
        await message.answer(
            "⚠️ Chekni yuborib bo'lmadi. Iltimos, WebApp orqali qayta yuboring yoki yordam xizmatiga yozing.",
            reply_markup=main_keyboard(),
        )


@router.message(ReceiptFlow.waiting_receipt)
async def wrong_receipt_type(message: Message) -> None:
    """Any non-photo/document input in this state gets a clear hint (no silent hang)."""
    await message.answer(
        "📸 Iltimos, chekni rasm yoki PDF fayl sifatida yuboring. Bekor qilish: /cancel"
    )


@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Bekor qilindi.", reply_markup=main_keyboard())
