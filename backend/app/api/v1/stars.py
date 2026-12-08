"""Telegram Stars (XTR) endpoints: catalogue, orders, status polling, refund.

All money logic is here and authenticated with the user's JWT. `user_id` always comes
from the token, never from the body (no IDOR). The bot creates the actual invoice
(`createInvoiceLink` needs the bot token); this API only mints the order and reports
its state.
"""
from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, rate_limited
from app.core.errors import ConflictError, NotFoundError
from app.db.session import get_db
from app.models import StarOrder, StarProduct, StarSubscription, User
from app.schemas.common import Message, Paginated
from app.services import stars_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stars", tags=["Telegram Stars"])


class StarProductOut(BaseModel):
    code: str
    title_uz: str
    title_ru: str = ""
    description: Optional[str] = None
    kind: str
    stars_amount: int
    credit_uzs: int = 0
    plan_code: Optional[str] = None
    duration_days: int = 0
    subscription_period: Optional[int] = None


class StarOrderOut(BaseModel):
    id: str
    status: str
    amount_stars: int
    currency: str
    product_code: Optional[str] = None
    invoice_payload: str
    created_at: Optional[str] = None
    expires_at: Optional[str] = None
    paid_at: Optional[str] = None
    subscription_expiration: Optional[str] = None


class CreateOrderRequest(BaseModel):
    """Only the product code comes from the client — no amount, no price."""

    product_code: str = Field(min_length=2, max_length=48)


def _iso(value) -> Optional[str]:
    """Serialise a datetime whether SQLite returned naive or PostgreSQL aware."""
    if value is None:
        return None
    if value.tzinfo is None:
        from datetime import timezone

        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def order_out(order: StarOrder, product: Optional[StarProduct] = None) -> StarOrderOut:
    return StarOrderOut(
        id=order.id,
        status=order.status,
        amount_stars=order.amount_stars,
        currency=order.currency,
        product_code=product.code if product else None,
        invoice_payload=order.invoice_payload,
        created_at=_iso(order.created_at),
        expires_at=_iso(order.expires_at),
        paid_at=_iso(order.paid_at),
        subscription_expiration=_iso(order.subscription_expiration),
    )


@router.get("/products", response_model=List[StarProductOut])
async def list_star_products(db: AsyncSession = Depends(get_db)) -> List[StarProductOut]:
    """Public catalogue. Prices are informational only; the server re-reads them."""
    products = await stars_service.list_products(db, active_only=True)
    return [
        StarProductOut(
            code=p.code,
            title_uz=p.title_uz,
            title_ru=p.title_ru,
            description=p.description,
            kind=p.kind,
            stars_amount=p.stars_amount,
            credit_uzs=p.credit_uzs,
            plan_code=p.plan_code,
            duration_days=p.duration_days,
            subscription_period=p.subscription_period,
        )
        for p in products
    ]


@router.post("/orders", response_model=StarOrderOut, status_code=201)
async def create_star_order(
    payload: CreateOrderRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StarOrderOut:
    """Create a pending order; the amount is resolved server-side."""
    await rate_limited(f"stars_order:{user.id}", 5)

    product = await stars_service.get_product(db, payload.product_code)
    if product is None:
        raise NotFoundError("Mahsulot topilmadi", code="product_not_found")

    try:
        order = await stars_service.create_order(db, user, product)
    except stars_service.StarsError as exc:
        raise ConflictError(
            "Bir vaqtda juda ko'p to'lanmagan buyurtma. Avvalgilarini yakunlang.",
            code=exc.reason,
        )

    logger.info("stars order created: order=%s user=%s product=%s", order.id, user.id, product.code)
    return order_out(order, product)


@router.get("/orders", response_model=Paginated[StarOrderOut])
async def my_star_orders(
    page: int = Query(default=1, ge=1, le=1000),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[StarOrderOut]:
    """The user's own orders only (scoped by the token, not by a query param)."""
    total = (
        await db.execute(select(func.count(StarOrder.id)).where(StarOrder.user_id == user.id))
    ).scalar() or 0
    rows = (
        await db.execute(
            select(StarOrder)
            .where(StarOrder.user_id == user.id)
            .order_by(StarOrder.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()

    items = []
    for order in rows:
        product = await db.get(StarProduct, order.product_id)
        items.append(order_out(order, product))
    return Paginated.build(items, int(total), page, page_size)


@router.get("/orders/{order_id}", response_model=StarOrderOut)
async def get_star_order(
    order_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StarOrderOut:
    """Poll the payment state from the frontend — never trust the invoice callback."""
    order = await stars_service.get_order(db, order_id)
    # A foreign order must look exactly like a missing one (no enumeration oracle).
    if order is None or order.user_id != user.id:
        raise NotFoundError("Buyurtma topilmadi", code="order_not_found")

    product = await db.get(StarProduct, order.product_id)
    return order_out(order, product)


@router.get("/subscription")
async def my_star_subscription(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> dict:
    sub = (
        await db.execute(select(StarSubscription).where(StarSubscription.user_id == user.id))
    ).scalars().first()
    if sub is None:
        return {"active": False}
    return {
        "active": sub.is_active,
        "status": sub.status,
        "current_period_end": sub.current_period_end.isoformat()
        if sub.current_period_end
        else None,
        "renewal_count": sub.renewal_count,
        "canceled_at": sub.canceled_at.isoformat() if sub.canceled_at else None,
    }


@router.post("/subscription/cancel", response_model=Message)
async def cancel_my_star_subscription(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Message:
    """Cancel locally; access continues until `current_period_end`."""
    changed = await stars_service.cancel_star_subscription(db, user.id)
    if not changed:
        raise NotFoundError("Faol obuna topilmadi", code="no_active_subscription")
    return Message(message="Obuna bekor qilindi. Muddat oxirigacha kirish saqlanadi.")

    return order_out(order, product)
