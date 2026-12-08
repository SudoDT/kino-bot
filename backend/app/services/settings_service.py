"""Typed access to the admin-editable settings table with in-process caching."""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Setting

DEFAULTS: Dict[str, Any] = {
    "site.name": "KinoBot",
    "site.tagline": "Onlayn kino va seriallar",
    "site.telegram_url": "https://t.me/kinobot",
    "site.support_telegram": "https://t.me/kinobot_support",
    "referral.enabled": True,
    "referral.reward_amount": 5000,
    "referral.reward_on_signup": True,
    "referral.reward_on_subscription": 10000,
    "ads.enabled": True,
    "daily_bonus.enabled": True,
    "daily_bonus.amount": 1000,
    "subscription.reminder_days": 3,
    "auth.allow_registration": True,
    "auth.require_email_verification": False,
    "payment.min_topup": 5000,
    "payment.max_topup": 5000000,
    "manual_payment.instructions": (
        "Quyidagi kartaga to'lov qiling va chekni yuklang. To'lov admin tomonidan "
        "tekshirilgach balansingizga qo'shiladi (odatda 30 daqiqa ichida)."
    ),
}

_cache: Dict[str, Any] = {}
_cache_loaded = False


def _coerce(value: Any, stype: str) -> Any:
    if value is None:
        return None
    if stype == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
    if stype == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0
    if stype == "bool":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on", "ha"}
    if stype == "json":
        if isinstance(value, (dict, list)):
            return value
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return str(value)


async def load_settings(db: AsyncSession, force: bool = False) -> Dict[str, Any]:
    """Load all settings into the process cache (call after admin updates)."""
    global _cache, _cache_loaded
    if _cache_loaded and not force:
        return _cache
    rows = (await db.execute(select(Setting))).scalars().all()
    merged = dict(DEFAULTS)
    for row in rows:
        merged[row.key] = _coerce(row.value, row.value_type)
    _cache = merged
    _cache_loaded = True
    return _cache


def get_setting(key: str, default: Any = None) -> Any:
    return _cache.get(key, DEFAULTS.get(key, default))


def get_int(key: str, default: int = 0) -> int:
    value = get_setting(key, default)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def get_bool(key: str, default: bool = False) -> bool:
    value = get_setting(key, default)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "ha"}


async def set_setting(
    db: AsyncSession, key: str, value: Any, *, value_type: Optional[str] = None, group: str = "general"
) -> Setting:
    stype = value_type or ("bool" if isinstance(value, bool) else "int" if isinstance(value, int)
                           else "json" if isinstance(value, (dict, list)) else "string")
    stored = json.dumps(value) if stype == "json" else ("true" if value is True else "false" if value is False else str(value))
    row = (await db.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()
    if row is None:
        row = Setting(key=key, value=stored, value_type=stype, group=group)
        db.add(row)
    else:
        row.value = stored
        row.value_type = stype
    await db.commit()
    await load_settings(db, force=True)
    return row


def public_settings() -> Dict[str, Any]:
    public_keys = [
        "site.name",
        "site.tagline",
        "site.telegram_url",
        "site.support_telegram",
        "ads.enabled",
        "referral.enabled",
        "daily_bonus.enabled",
        "daily_bonus.amount",
        "payment.min_topup",
        "payment.max_topup",
        "manual_payment.instructions",
        "auth.allow_registration",
    ]
    return {k: _cache.get(k, DEFAULTS.get(k)) for k in public_keys}
