"""Shared keyboards and message texts."""
from __future__ import annotations

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

from config import bot_settings


def main_keyboard() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🎬 Kino ko'rish", web_app=WebAppInfo(url=bot_settings.WEBAPP_URL))],
        [
            KeyboardButton(text="💳 Tariflar"),
            KeyboardButton(text="💰 Hisobni to'ldirish"),
        ],
        [
            KeyboardButton(text="👤 Profil"),
            KeyboardButton(text="🎁 Referal"),
        ],
        [
            KeyboardButton(text="🤝 Hamkorlik"),
            KeyboardButton(text="🆘 Yordam"),
        ],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True)


def webapp_button(label: str = "🎬 Kino ko'rish") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label, web_app=WebAppInfo(url=bot_settings.WEBAPP_URL))]]
    )


def channels_keyboard(channels: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for channel in channels:
        link = channel.get("invite_link") or f"https://t.me/{str(channel.get('chat_id', '')).lstrip('@')}"
        rows.append([InlineKeyboardButton(text=f"📢 {channel['title']}", url=link)])
    rows.append([InlineKeyboardButton(text="✅ Tekshirish", callback_data="check_membership")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def support_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💬 Support", url=bot_settings.SUPPORT_URL)],
            [InlineKeyboardButton(text="✍️ Murojaat yozish", callback_data="write_ticket")],
        ]
    )


WELCOME = (
    "👋 <b>KinoBot</b> ga xush kelibsiz!\n\n"
    "🎬 Minglab kino va seriallar, yuqori sifatda, istalgan qurilmada.\n\n"
    "<b>Tariflar:</b>\n"
    "• Bepul — 360p, 2 qurilma\n"
    "• Basic — 720p, 5 qurilma\n"
    "• Pro — 1080p, reklamasiz, 10 qurilma\n\n"
    "Boshlash uchun quyidagi «🎬 Kino ko'rish» tugmasini bosing."
)

NEED_SUBSCRIPTION = (
    "📢 Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling, "
    "so'ng «✅ Tekshirish» tugmasini bosing."
)

PAYMENT_HINT = (
    "💰 <b>Hisobni to'ldirish</b>\n\n"
    "1. WebApp orqali to'lov kartasini tanlang\n"
    "2. Kartaga pul o'tkazing\n"
    "3. Chekni yuklang\n\n"
    "Admin tasdiqlagach balansingizga qo'shiladi.\n\n"
    "Quyidagi tugma orqali hisobni to'ldiring 👇"
)
