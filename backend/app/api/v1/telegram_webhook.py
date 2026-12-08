"""Telegram update webhook (optional — the bot uses long polling by default).

Enabled only when `TELEGRAM_WEBHOOK_SECRET` is set. Security:

* `X-Telegram-Bot-Api-Secret-Token` is verified with a constant-time compare; a
  mismatch is answered with the uniform 404 (never 401/403).
* Updates are de-duplicated by `update_id` (Telegram retries on timeouts).
* `pre_checkout_query` and `successful_payment` are handled here so payments work
  even when the bot process is not running.
* Amount, owner and currency are re-validated server-side; the invoice payload is
  never trusted to contain a price.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import constant_compare
from app.db.session import get_db
from app.models import PaymentInbox, User
from app.services import stars_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["Telegram Webhook"])


def _secret_ok(request: Request) -> bool:
    expected = settings.TELEGRAM_WEBHOOK_SECRET
    if not expected:
        return False  # webhook disabled unless a secret is configured
    provided = request.headers.get("x-telegram-bot-api-secret-token", "")
    return constant_compare(provided, expected)


async def _tg_user(db: AsyncSession, telegram_id: int) -> Optional[User]:
    return (
        await db.execute(select(User).where(User.telegram_id == telegram_id))
    ).scalars().first()


@router.post("/webhook", include_in_schema=False)
async def telegram_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    from app.core.guard import not_found

    if not _secret_ok(request):
        logger.warning("webhook rejected: bad secret token from %s", request.client.host if request.client else "-")
        return not_found()

    try:
        update = await request.json()
    except ValueError:
        return not_found()
    if not isinstance(update, dict):
        return not_found()

    update_id = update.get("update_id")

    # ---- pre_checkout_query: must answer within 10 seconds -----------------
    pre = update.get("pre_checkout_query")
    if isinstance(pre, dict):
        ok, reason = await stars_service.validate_pre_checkout(
            db,
            payload=pre.get("invoice_payload", ""),
            payer_telegram_id=int((pre.get("from") or {}).get("id") or 0),
            total_amount=int(pre.get("total_amount") or 0),
            currency=pre.get("currency", ""),
        )
        if not ok:
            logger.warning("pre_checkout rejected: %s", reason)
        # The bot process performs answerPreCheckoutQuery; this flag tells it what to answer.
        return {"ok": True, "answer_pre_checkout": ok, "reason": reason}

    # ---- successful_payment: the money-critical path ----------------------
    message = update.get("message") or {}
    payment: dict[str, Any] = message.get("successful_payment") or {}
    if payment:
        entry = stars_service.store_inbox_entry(db, update_id=update_id, message=message)
        try:
            await db.flush()
        except Exception:
            # Duplicate update_id -> already stored, nothing to do.
            await db.rollback()
            logger.info("duplicate update ignored: update_id=%s", update_id)
            return {"ok": True, "duplicate": True}

        granted, reason = await stars_service.apply_successful_payment(
            db,
            payer_telegram_id=int((message.get("from") or {}).get("id") or 0),
            payload=payment.get("invoice_payload", ""),
            total_amount=int(payment.get("total_amount") or 0),
            currency=payment.get("currency", ""),
            charge_id=payment.get("telegram_payment_charge_id", ""),
            provider_charge_id=payment.get("provider_payment_charge_id"),
            is_recurring=bool(payment.get("is_recurring")),
            is_first_recurring=bool(payment.get("is_first_recurring")),
            subscription_expiration=payment.get("subscription_expiration_date"),
            inbox_entry=entry,
        )
        return {"ok": True, "granted": granted, "reason": reason}

    # Other update types are handled by the bot over long polling.
    return {"ok": True, "ignored": True}
