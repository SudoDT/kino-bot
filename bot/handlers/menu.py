"""Reply-keyboard menu: profile, plans, referral, partnership."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from api import format_money
from config import bot_settings
from keyboards import PAYMENT_HINT, webapp_button

router = Router(name="menu")


@router.message(Command("profil"))
@router.message(F.text == "👤 Profil")
async def show_profile(message: Message) -> None:
    """Profile is rendered by the WebApp (single source of truth = backend)."""
    await message.answer(
        "👤 <b>Profilingiz</b>\n\n"
        "Balans, obuna, qurilmalar va tarixni WebApp orqali ko'ring:",
        reply_markup=webapp_button("👤 Profilni ochish"),
    )


@router.message(Command("tariflar"))
@router.message(F.text == "💳 Tariflar")
async def show_plans(message: Message) -> None:
    await message.answer(
        "💳 <b>Tariflar</b>\n\n"
        "• <b>Bepul</b> — 240p/360p, 2 qurilma, reklama bilan\n"
        "• <b>Basic</b> — 720p, 5 qurilma, qisqa reklama\n"
        "• <b>Pro</b> — 1080p, 10 qurilma, reklamasiz\n\n"
        "Narxlar va tarifni yangilash WebApp ichida:",
        reply_markup=webapp_button("💳 Tarifni tanlash"),
    )


@router.message(F.text == "🎁 Referal")
async def show_referral(message: Message) -> None:
    link = f"https://t.me/{bot_settings.BOT_USERNAME or 'kinobot_bot'}?start={message.from_user.id}"
    await message.answer(
        "🎁 <b>Referal dasturi</b>\n\n"
        f"Sizning havolangiz:\n<code>{link}</code>\n\n"
        "Do'stlaringiz shu havola orqali kirsa, bonus olasiz!",
        reply_markup=webapp_button("🎁 Referal statistikasi"),
    )


@router.message(F.text == "🤝 Hamkorlik")
async def show_partnership(message: Message) -> None:
    await message.answer(
        "🤝 <b>Hamkorlik va reklama</b>\n\n"
        "Kanalingiz yoki brendingizni KinoBot auditoriyasiga ko'rsating.\n"
        "So'rovni WebApp ichida qoldiring:",
        reply_markup=webapp_button("🤝 So'rov yuborish"),
    )


@router.message(Command("tolov"))
@router.message(F.text == "💰 Hisobni to'ldirish")
async def show_topup(message: Message) -> None:
    await message.answer(PAYMENT_HINT, reply_markup=webapp_button("💰 Hisobni to'ldirish"))
