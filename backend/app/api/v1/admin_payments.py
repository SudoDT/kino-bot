"""Admin: manual payments, payment providers, webhook logs, Telegram Stars."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, require_admin, require_super_admin
from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError
from app.core.security import decrypt_secret, encrypt_secret, mask_secret
from app.db.base import utcnow
from app.db.session import get_db
from app.models import Admin, ManualPaymentRequest, PaymentProvider, PaymentWebhook, User
from app.schemas.common import Message, Paginated
from app.services import notification_service, payment_service, payments, stars_service, wallet_service

router = APIRouter(tags=["Admin: Payments"])


@router.get("/payments/manual", response_model=Paginated[dict])
async def manual_payment_requests(
    status: Optional[str] = Query(default="pending", pattern="^(pending|approved|rejected|all)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    rows, total = await payment_service.list_manual_requests(
        db,
        status=None if status == "all" else status,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    items = []
    for row in rows:
        user = await db.get(User, row.user_id)
        items.append(
            {
                "id": row.id,
                "reference": row.reference,
                "amount": row.amount,
                "status": row.status,
                "receipt_url": f"{settings.MEDIA_URL_PREFIX}/{row.receipt_path}",
                "user": user.display_name if user else None,
                "user_id": row.user_id,
                "source": row.source,
                "reject_reason": row.reject_reason,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return Paginated.build(items, total, page, page_size)


@router.post("/payments/manual/{request_id}/approve", response_model=Message)
async def approve_manual_payment(
    request_id: int,
    request: Request,
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    row = await db.get(ManualPaymentRequest, request_id)
    if row is None:
        raise NotFoundError("So'rov topilmadi", code="request_not_found")

    tx = await payment_service.approve_manual_request(db, row, admin_id=admin.id)
    user = await db.get(User, row.user_id)
    if user:
        await notification_service.notify_user_both(
            db,
            user,
            "To'lov tasdiqlandi ✅",
            f"{wallet_service.format_money(tx.amount)} so'm balansingizga qo'shildi.",
            kind="payment",
        )
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="approve_manual_payment",
        entity="manual_payment_request",
        entity_id=str(request_id),
        details=f"amount={row.amount} ref={row.reference}",
        user_id=row.user_id,
        ip_address=client_ip(request),
    )
    return Message(message="To'lov tasdiqlandi va balans qo'shildi")


@router.post("/payments/manual/{request_id}/reject", response_model=Message)
async def reject_manual_payment(
    request_id: int,
    request: Request,
    reason: str = Query(default="", max_length=255),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    row = await db.get(ManualPaymentRequest, request_id)
    if row is None:
        raise NotFoundError("So'rov topilmadi", code="request_not_found")

    await payment_service.reject_manual_request(db, row, admin_id=admin.id, reason=reason)
    user = await db.get(User, row.user_id)
    if user:
        await notification_service.notify_user_both(
            db,
            user,
            "To'lov rad etildi ❌",
            reason or "Chek tasdiqlanmadi. Iltimos, qayta yuboring.",
            kind="payment",
        )
    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="reject_manual_payment",
        entity="manual_payment_request",
        entity_id=str(request_id),
        details=reason,
        user_id=row.user_id,
        ip_address=client_ip(request),
    )
    return Message(message="To'lov rad etildi")


class ProviderUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=64)
    merchant_id: Optional[str] = Field(default=None, max_length=128)
    service_id: Optional[str] = Field(default=None, max_length=128)
    api_key: Optional[str] = Field(default=None, max_length=512)
    secret_key: Optional[str] = Field(default=None, max_length=512)
    callback_url: Optional[str] = Field(default=None, max_length=512)
    webhook_url: Optional[str] = Field(default=None, max_length=512)
    is_active: Optional[bool] = None
    test_mode: Optional[bool] = None


@router.get("/payments/providers")
async def list_payment_providers(
    admin: Admin = Depends(require_admin), db: AsyncSession = Depends(get_db)
) -> list:
    """Secrets are only ever returned masked."""
    rows = await payment_service.get_payment_provider_rows(db)
    return [
        {
            "id": r.id,
            "code": r.code,
            "title": r.title,
            "provider_type": r.provider_type.value,
            "merchant_id": r.merchant_id,
            "service_id": r.service_id,
            "callback_url": r.callback_url,
            "webhook_url": r.webhook_url,
            "is_active": r.is_active,
            "test_mode": r.test_mode,
            "api_key_masked": mask_secret(decrypt_secret(r.api_key_enc)),
            "secret_key_masked": mask_secret(decrypt_secret(r.secret_key_enc)),
            "last_tested_at": r.last_tested_at.isoformat() if r.last_tested_at else None,
            "last_test_ok": r.last_test_ok,
        }
        for r in rows
    ]


@router.patch("/payments/providers/{code}", response_model=Message)
async def update_payment_provider(
    code: str,
    payload: ProviderUpdateRequest,
    request: Request,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Credentials are encrypted at rest with Fernet; no code edits required."""
    row = (
        await db.execute(select(PaymentProvider).where(PaymentProvider.code == code))
    ).scalars().first()
    if row is None:
        raise NotFoundError("Provider topilmadi", code="provider_not_found")

    if payload.title is not None:
        row.title = payload.title
    if payload.merchant_id is not None:
        row.merchant_id = payload.merchant_id
    if payload.service_id is not None:
        row.service_id = payload.service_id
    if payload.api_key:
        row.api_key_enc = encrypt_secret(payload.api_key)
    if payload.secret_key:
        row.secret_key_enc = encrypt_secret(payload.secret_key)
    if payload.callback_url is not None:
        row.callback_url = payload.callback_url
    if payload.webhook_url is not None:
        row.webhook_url = payload.webhook_url
    if payload.is_active is not None:
        row.is_active = payload.is_active
    if payload.test_mode is not None:
        row.test_mode = payload.test_mode
    await db.commit()

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="update_payment_provider",
        entity="payment_provider",
        entity_id=code,
        ip_address=client_ip(request),
    )
    return Message(message="Provider sozlamalari saqlandi")


@router.post("/payments/providers/{code}/test", response_model=Message)
async def test_payment_provider(
    code: str, admin: Admin = Depends(require_admin), db: AsyncSession = Depends(get_db)
) -> Message:
    """Check that the credentials needed by the provider are present."""
    if code not in payments.REGISTRY:
        raise NotFoundError("Provider topilmadi", code="provider_not_found")

    row = await payments.get_provider_row(db, code)
    provider = payments.provider_class(code)(row)
    ok, message = await provider.test_connection(db)

    if row is not None:
        row.last_tested_at = utcnow()
        row.last_test_ok = ok
        await db.commit()
    return Message(ok=ok, message=message)


# ---------------------------------------------------------------------------
# Telegram Stars: order list, refund, reconciliation
# ---------------------------------------------------------------------------
class StarRefundRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


@router.get("/stars/orders", response_model=Paginated[dict])
async def admin_star_orders(
    status: Optional[str] = Query(default=None, pattern="^(pending|paid|expired|refunded|cancelled|failed)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    from app.models import StarOrder, StarProduct, User

    stmt = select(StarOrder)
    count_stmt = select(func.count(StarOrder.id))
    if status:
        stmt = stmt.where(StarOrder.status == status)
        count_stmt = count_stmt.where(StarOrder.status == status)

    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(
            stmt.order_by(StarOrder.created_at.desc()).limit(page_size).offset((page - 1) * page_size)
        )
    ).scalars().all()

    items = []
    for order in rows:
        product = await db.get(StarProduct, order.product_id)
        user = await db.get(User, order.user_id)
        items.append(
            {
                "id": order.id,
                "status": order.status,
                "amount_stars": order.amount_stars,
                "currency": order.currency,
                "product": product.code if product else None,
                "user_id": order.user_id,
                "telegram_id": user.telegram_id if user else None,
                "charge_id": stars_service._mask(order.telegram_payment_charge_id),
                "is_recurring": order.is_recurring,
                "created_at": order.created_at.isoformat() if order.created_at else None,
                "paid_at": order.paid_at.isoformat() if order.paid_at else None,
                "refunded_at": order.refunded_at.isoformat() if order.refunded_at else None,
            }
        )
    return Paginated.build(items, total, page, page_size)


@router.post("/stars/orders/{order_id}/refund", response_model=Message)
async def admin_refund_star_order(
    order_id: str,
    payload: StarRefundRequest,
    request: Request,
    admin: Admin = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Refund an order and revoke the granted product.

    Stars refunds must ALSO be issued to Telegram (`refundStarPayment`) — that call
    needs the bot token, so it is performed by the bot process. This endpoint performs
    the local, authoritative state change and audit entry.
    """
    from app.models import StarOrder

    if not settings.STARS_ADMIN_REFUND_ENABLED:
        raise NotFoundError("Refund o'chirilgan", code="refund_disabled")

    order = await db.get(StarOrder, order_id)
    if order is None:
        raise NotFoundError("Buyurtma topilmadi", code="order_not_found")

    changed = await stars_service.refund_order(
        db, order, reason=payload.reason, admin_id=admin.id
    )
    if not changed:
        raise ConflictError("Faqat to'langan buyurtma qaytariladi", code="order_not_refundable")

    await notification_service.log_admin_action(
        db,
        admin_id=admin.id,
        action="refund_star_order",
        entity="star_order",
        entity_id=order.id,
        details=f"amount={order.amount_stars} XTR reason={payload.reason}",
        user_id=order.user_id,
        ip_address=client_ip(request),
    )
    return Message(message="Buyurtma qaytarildi va huquq bekor qilindi")


@router.post("/stars/reconcile", response_model=Message)
async def admin_reconcile_stars(
    admin: Admin = Depends(require_super_admin), db: AsyncSession = Depends(get_db)
) -> Message:
    """Retry unprocessed payment updates ("paid but not granted")."""
    stats = await stars_service.reconcile(db)
    return Message(
        message=(
            f"Skanerlandi: {stats['scanned']}, berildi: {stats['granted']}, "
            f"xato: {stats['failed']}"
        )
    )


@router.get("/payments/webhooks", response_model=Paginated[dict])
async def payment_webhook_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    admin: Admin = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> Paginated[dict]:
    total = int((await db.execute(select(func.count(PaymentWebhook.id)))).scalar() or 0)
    rows = (
        await db.execute(
            select(PaymentWebhook)
            .order_by(PaymentWebhook.id.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    items = [
        {
            "id": w.id,
            "provider_code": w.provider_code,
            "event_type": w.event_type,
            "signature_valid": w.signature_valid,
            "processed": w.processed,
            "processing_error": w.processing_error,
            "ip_address": w.ip_address,
            "created_at": w.created_at.isoformat() if w.created_at else None,
        }
        for w in rows
    ]
    return Paginated.build(items, total, page, page_size)

    return Message(message="So'rov rad etildi")
