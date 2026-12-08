"""Telegram Stars (XTR) payment service.

Security invariants
-------------------
1. **Price is server-side** — `amount` always comes from `StarProduct.stars_amount`.
2. **Payload carries only the order id** — nothing pricable or secret.
3. **pre_checkout re-validation** — pending, unexpired, owner, XTR, exact amount.
4. **successful_payment re-validation** — never trusts pre_checkout.
5. **Idempotency** — UNIQUE(charge_id) + conditional `UPDATE ... WHERE status='pending'`.
6. **Crash safety** — the raw update is stored in `payments_inbox` before granting.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.base import utcnow
from app.models import (
    OrderStatus,
    PaymentInbox,
    StarOrder,
    StarProduct,
    StarProductKind,
    StarSubscription,
    TransactionType,
    User,
)
from app.services import wallet_service

logger = logging.getLogger(__name__)

CURRENCY = "XTR"


class StarsError(Exception):
    """A payment that must be rejected (never silently ignored)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


# ---------------------------------------------------------------------------
# products & orders
# ---------------------------------------------------------------------------
async def list_products(db: AsyncSession, active_only: bool = True) -> list:
    stmt = select(StarProduct).order_by(StarProduct.sort_order.asc(), StarProduct.id.asc())
    if active_only:
        stmt = stmt.where(StarProduct.is_active.is_(True))
    return list((await db.execute(stmt)).scalars().all())


async def get_product(db: AsyncSession, code: str) -> Optional[StarProduct]:
    stmt = select(StarProduct).where(StarProduct.code == code, StarProduct.is_active.is_(True))
    return (await db.execute(stmt)).scalars().first()


async def assert_product_valid(product: StarProduct) -> None:
    if not product.is_active:
        raise StarsError("product_inactive")
    if not (StarProduct.MIN_STARS <= product.stars_amount <= StarProduct.MAX_STARS):
        raise StarsError("product_amount_out_of_range")
    if product.kind == StarProductKind.SUBSCRIPTION.value:
        if not product.plan_code:
            raise StarsError("subscription_plan_missing")
        if product.subscription_period != settings.STARS_SUBSCRIPTION_PERIOD:
            raise StarsError("invalid_subscription_period")


async def count_pending_orders(db: AsyncSession, user_id: int) -> int:
    stmt = select(func.count(StarOrder.id)).where(
        StarOrder.user_id == user_id, StarOrder.status == OrderStatus.PENDING.value
    )
    return int((await db.execute(stmt)).scalar() or 0)


async def create_order(db: AsyncSession, user: User, product: StarProduct) -> StarOrder:
    """Create a pending order; the amount is copied from the server-side product."""
    await assert_product_valid(product)

    pending = await count_pending_orders(db, user.id)
    if pending >= settings.STARS_MAX_PENDING_ORDERS:
        await expire_stale_orders(db, user_id=user.id)
        pending = await count_pending_orders(db, user.id)
        if pending >= settings.STARS_MAX_PENDING_ORDERS:
            raise StarsError("too_many_pending_orders")

    order = StarOrder(
        user_id=user.id,
        product_id=product.id,
        amount_stars=product.stars_amount,
        currency=CURRENCY,
        status=OrderStatus.PENDING.value,
        invoice_payload="",
        is_recurring=product.kind == StarProductKind.SUBSCRIPTION.value,
        expires_at=utcnow() + timedelta(seconds=settings.STARS_ORDER_TTL_SECONDS),
    )
    db.add(order)
    await db.flush()

    order.invoice_payload = f"order:{order.id}"  # opaque: no price, no secrets
    await db.commit()
    await db.refresh(order)
    return order


async def get_order(db: AsyncSession, order_id: str) -> Optional[StarOrder]:
    return await db.get(StarOrder, order_id)


async def expire_stale_orders(db: AsyncSession, *, user_id: Optional[int] = None) -> int:
    stmt = (
        update(StarOrder)
        .where(StarOrder.status == OrderStatus.PENDING.value, StarOrder.expires_at <= utcnow())
        .values(status=OrderStatus.EXPIRED.value)
    )
    if user_id is not None:
        stmt = stmt.where(StarOrder.user_id == user_id)
    result = await db.execute(stmt)
    await db.commit()


# ---------------------------------------------------------------------------
# pre_checkout_query (must answer within 10 seconds)
# ---------------------------------------------------------------------------
async def validate_pre_checkout(
    db: AsyncSession,
    *,
    payload: str,
    payer_telegram_id: int,
    total_amount: int,
    currency: str,
) -> Tuple[bool, str]:
    """Return (allowed, reason)."""
    if currency != CURRENCY:
        return False, "invalid_currency"
    if not payload.startswith("order:"):
        return False, "invalid_payload"

    order = await get_order(db, payload.split(":", 1)[1])
    if order is None:
        return False, "order_not_found"
    if order.status != OrderStatus.PENDING.value:
        return False, "order_not_pending"
    if order.is_expired():
        order.status = OrderStatus.EXPIRED.value
        await db.commit()
        return False, "order_expired"

    product = await db.get(StarProduct, order.product_id)
    if product is None or not product.is_active:
        return False, "product_unavailable"

    # The payer must own the order (blocks paying for someone else's order).
    owner = await db.get(User, order.user_id)
    if owner is None or owner.telegram_id != payer_telegram_id:
        logger.warning("pre_checkout owner mismatch: order=%s payer=%s", order.id, payer_telegram_id)
        return False, "order_owner_mismatch"

    # Amount is compared against server-side values only.
    if total_amount != order.amount_stars or product.stars_amount != order.amount_stars:
        logger.warning(
            "pre_checkout amount mismatch: order=%s got=%s expected=%s",
            order.id,
            total_amount,
            order.amount_stars,
        )
        return False, "amount_mismatch"

    return True, "ok"


# ---------------------------------------------------------------------------
# successful_payment — the money-critical path
# ---------------------------------------------------------------------------
def store_inbox_entry(db: AsyncSession, *, update_id: Optional[int], message: dict) -> PaymentInbox:
    """Persist the raw payment update before any processing (crash safety)."""
    payment = message.get("successful_payment") or {}
    entry = PaymentInbox(
        update_id=update_id,
        kind="successful_payment",
        payload=json.dumps(message, ensure_ascii=False)[:20000],
        charge_id=payment.get("telegram_payment_charge_id"),
        telegram_user_id=(message.get("from") or {}).get("id"),
        amount=payment.get("total_amount"),
        currency=payment.get("currency"),
        processed=False,
    )
    db.add(entry)
    return entry



async def apply_successful_payment(
    db: AsyncSession,
    *,
    payer_telegram_id: int,
    payload: str,
    total_amount: int,
    currency: str,
    charge_id: str,
    provider_charge_id: Optional[str] = None,
    is_recurring: bool = False,
    is_first_recurring: bool = False,
    subscription_expiration: Optional[int] = None,
    inbox_entry: Optional[PaymentInbox] = None,
) -> Tuple[bool, str]:
    """Grant the product exactly once. Returns (granted_now, reason)."""
    if currency != CURRENCY:
        return False, "invalid_currency"
    if not payload.startswith("order:"):
        return False, "invalid_payload"
    if not charge_id:
        return False, "missing_charge_id"

    order = await get_order(db, payload.split(":", 1)[1])
    if order is None:
        return False, "order_not_found"

    user = await db.get(User, order.user_id)
    if user is None or user.telegram_id != payer_telegram_id:
        logger.warning("payment owner mismatch: order=%s payer=%s", order.id, payer_telegram_id)
        return False, "order_owner_mismatch"

    product = await db.get(StarProduct, order.product_id)
    if product is None:
        return False, "product_missing"

    if total_amount != order.amount_stars:
        logger.warning(
            "payment amount mismatch: order=%s got=%s expected=%s",
            order.id,
            total_amount,
            order.amount_stars,
        )
        return False, "amount_mismatch"

    # ---- idempotency: a charge id can only ever be claimed once -----------
    already = await db.execute(
        select(StarOrder.id).where(StarOrder.telegram_payment_charge_id == charge_id)
    )
    if already.scalars().first() is not None:
        logger.info("duplicate charge ignored: charge=%s", _mask(charge_id))
        await mark_inbox(db, inbox_entry, processed=True)
        return False, "duplicate_charge"

    # ---- atomic claim: only a pending order may transition to paid --------
    claimed = await db.execute(
        update(StarOrder)
        .where(StarOrder.id == order.id, StarOrder.status == OrderStatus.PENDING.value)
        .values(
            status=OrderStatus.PAID.value,
            telegram_payment_charge_id=charge_id,
            provider_payment_charge_id=provider_charge_id,
            is_recurring=is_recurring or order.is_recurring,
            is_first_recurring=is_first_recurring,
            paid_at=utcnow(),
        )
    )
    if not claimed.rowcount:
        logger.info("order already claimed: order=%s", order.id)
        await mark_inbox(db, inbox_entry, processed=True)
        return False, "order_already_paid"

    exp_dt = (
        datetime.fromtimestamp(subscription_expiration, tz=timezone.utc)
        if subscription_expiration
        else None
    )

    try:
        if product.kind == StarProductKind.TOPUP.value and product.credit_uzs > 0:
            await wallet_service.credit(
                db,
                user_id=user.id,
                amount=product.credit_uzs,
                type_=TransactionType.TOPUP,
                provider="telegram_stars",
                provider_transaction_id=charge_id,
                description=f"Telegram Stars: {product.title_uz} ({order.amount_stars} XTR)",
                commit=False,
            )
        elif product.kind == StarProductKind.SUBSCRIPTION.value and product.plan_code:
            await _apply_subscription(
                db,
                user=user,
                product=product,
                order=order,
                charge_id=charge_id,
                period_end=exp_dt,
                is_renewal=bool(is_recurring and not is_first_recurring),
            )

        await db.commit()
    except Exception as exc:  # the payment must never be lost
        await db.rollback()
        logger.exception("grant failed for order=%s: %s", order.id, exc)
        await mark_inbox(db, inbox_entry, error=str(exc)[:500])
        return False, "grant_failed"

    await db.refresh(order)
    if exp_dt is not None:
        order.subscription_expiration = exp_dt
        await db.commit()

    await mark_inbox(db, inbox_entry, processed=True)
    logger.info(
        "payment granted: order=%s user=%s stars=%s charge=%s",
        order.id,
        user.id,
        order.amount_stars,
        _mask(charge_id),
    )
    return True, "granted"



async def _apply_subscription(
    db: AsyncSession,
    *,
    user: User,
    product: StarProduct,
    order: StarOrder,
    charge_id: str,
    period_end: Optional[datetime],
    is_renewal: bool,
) -> None:
    """Create or renew the subscription; the period end comes from Telegram."""
    from app.services.subscription_service import create_or_extend_subscription, get_plan_by_code

    plan = await get_plan_by_code(db, product.plan_code or "pro")

    if period_end is None:
        period_end = utcnow() + timedelta(
            seconds=product.subscription_period or settings.STARS_SUBSCRIPTION_PERIOD
        )

    existing = (
        await db.execute(select(StarSubscription).where(StarSubscription.user_id == user.id))
    ).scalars().first()

    if existing is None:
        db.add(
            StarSubscription(
                user_id=user.id,
                product_id=product.id,
                status="active",
                current_period_end=period_end,
                last_charge_id=charge_id,
                renewal_count=1 if is_renewal else 0,
            )
        )
    else:
        existing.status = "active"
        existing.current_period_end = period_end
        existing.last_charge_id = charge_id
        existing.canceled_at = None
        if is_renewal:
            existing.renewal_count += 1

    # Access is granted until `period_end` — never "now + N days".
    if period_end.tzinfo is None:  # SQLite returns naive datetimes
        period_end = period_end.replace(tzinfo=timezone.utc)
    remaining = period_end - utcnow()
    days = max(1, remaining.days + (1 if remaining.seconds else 0))
    await create_or_extend_subscription(db, user, plan, days, price_paid=0, commit=False)


async def mark_inbox(
    db: AsyncSession,
    entry: Optional[PaymentInbox],
    *,
    processed: bool = False,
    error: Optional[str] = None,
) -> None:
    if entry is None:
        return
    entry.attempts += 1
    if processed:
        entry.processed = True
        entry.processed_at = utcnow()
    if error:
        entry.last_error = error
    try:
        await db.commit()
    except Exception:  # pragma: no cover - the inbox must never break the flow
        await db.rollback()



async def reconcile(db: AsyncSession, *, limit: int = 50) -> dict:
    """Retry unprocessed inbox entries (scheduled job).

    This is what prevents "paid but not granted" from becoming permanent.
    """
    rows = (
        await db.execute(
            select(PaymentInbox)
            .where(PaymentInbox.processed.is_(False), PaymentInbox.attempts < 10)
            .order_by(PaymentInbox.id.asc())
            .limit(limit)
        )
    ).scalars().all()

    stats = {"scanned": len(rows), "granted": 0, "failed": 0}
    for entry in rows:
        try:
            message = json.loads(entry.payload)
        except ValueError:
            entry.last_error = "undecodable payload"
            entry.attempts += 1
            await db.commit()
            stats["failed"] += 1
            continue

        payment = message.get("successful_payment") or {}
        granted, reason = await apply_successful_payment(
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
        if granted:
            stats["granted"] += 1
        elif reason not in ("duplicate_charge", "order_already_paid"):
            stats["failed"] += 1
            logger.warning("inbox retry not granted: id=%s reason=%s", entry.id, reason)

    return stats


async def cancel_star_subscription(db: AsyncSession, user_id: int) -> bool:
    """Mark the local subscription cancelled; access survives until period end."""
    sub = (
        await db.execute(select(StarSubscription).where(StarSubscription.user_id == user_id))
    ).scalars().first()
    if sub is None or sub.status != "active":
        return False
    sub.status = "canceled"
    sub.canceled_at = utcnow()
    await db.commit()
    return True


async def expire_star_subscriptions(db: AsyncSession) -> int:
    """Downgrade access when the period has ended (scheduled job)."""
    now = utcnow()
    rows = (
        await db.execute(
            select(StarSubscription).where(
                StarSubscription.status == "active",
                StarSubscription.current_period_end.is_not(None),
                StarSubscription.current_period_end <= now,
            )
        )
    ).scalars().all()

    for sub in rows:
        sub.status = "expired"
    if rows:
        await db.commit()
    return len(rows)


async def refund_order(
    db: AsyncSession, order: StarOrder, *, reason: str, admin_id: Optional[int] = None
) -> bool:
    """Mark an order refunded and revoke the granted product."""
    if order.status != OrderStatus.PAID.value:
        return False

    from app.services.subscription_service import cancel_subscription, get_active_subscription

    order.status = OrderStatus.REFUNDED.value
    order.refunded_at = utcnow()
    order.refund_reason = reason[:255]

    product = await db.get(StarProduct, order.product_id)
    if product is not None and product.kind == StarProductKind.SUBSCRIPTION.value:
        active = await get_active_subscription(db, order.user_id)
        if active is not None:
            await cancel_subscription(db, active, reason="telegram_stars_refund")

    await db.commit()
    logger.warning("order refunded: order=%s admin=%s reason=%s", order.id, admin_id, reason[:80])
    return True


def _mask(value: Optional[str]) -> str:
    """Mask identifiers before logging (a full charge id never reaches the log)."""
    if not value:
        return "-"
    if len(value) <= 8:
        return value[:2] + "***"
    return f"{value[:4]}***{value[-3:]}"

    return int(result.rowcount or 0)
