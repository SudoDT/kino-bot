"""Payment orchestration: initiate top-ups, submit receipts, admin approval/rejection."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.base import utcnow
from app.models import (
    ManualPaymentCard,
    ManualPaymentRequest,
    PaymentLog,
    PaymentProvider,
    PaymentWebhook,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
)
from app.services import payments, wallet_service
from app.services.payments.base import PaymentIntent


async def log_payment(
    db: AsyncSession,
    provider_code: str,
    action: str,
    message: str,
    *,
    level: str = "info",
    reference: Optional[str] = None,
    commit: bool = True,
) -> None:
    db.add(
        PaymentLog(
            provider_code=provider_code,
            action=action,
            level=level,
            message=message[:4000],
            transaction_reference=reference,
            created_at=utcnow(),
        )
    )
    if commit:
        await db.commit()


async def initiate_topup(
    db: AsyncSession,
    user: User,
    *,
    amount: int,
    provider_code: str = "manual",
    return_url: Optional[str] = None,
) -> PaymentIntent:
    """Create a PENDING transaction and start the provider flow."""
    wallet_service.validate_topup_amount(amount)

    if provider_code not in payments.REGISTRY:
        raise ValidationError("To'lov usuli mavjud emas", code="provider_not_found")

    provider_row = await payments.get_provider_row(db, provider_code)
    if provider_row is None or not provider_row.is_active:
        raise ValidationError("Bu to'lov usuli vaqtincha o'chirilgan", code="provider_inactive")

    tx = await wallet_service.create_pending(
        db,
        user_id=user.id,
        amount=amount,
        type_=TransactionType.TOPUP,
        provider=provider_code,
        description=f"{provider_row.title} orqali to'ldirish",
        reference=wallet_service.new_reference("TP"),
    )

    provider = payments.provider_class(provider_code)(provider_row)
    intent = await provider.create_payment(
        db,
        user_id=user.id,
        amount=amount,
        reference=tx.reference,
        description=f"KinoBot balans to'ldirish #{tx.reference}",
        return_url=return_url,
    )
    await log_payment(
        db,
        provider_code,
        "initiate",
        f"amount={amount} ref={tx.reference} ok={intent.ok} msg={intent.message}",
        level="info" if intent.ok else "warning",
        reference=tx.reference,
    )
    if not intent.ok:
        tx.status = TransactionStatus.FAILED
        await db.commit()
    intent.reference = tx.reference
    return intent


async def submit_manual_receipt(
    db: AsyncSession,
    user: User,
    *,
    amount: int,
    receipt_relative_path: str,
    card_id: Optional[int] = None,
    source: str = "web",
) -> ManualPaymentRequest:
    """Store a receipt for admin review; balance is credited only after approval."""
    wallet_service.validate_topup_amount(amount)

    pending = (
        await db.execute(
            select(ManualPaymentRequest).where(
                ManualPaymentRequest.user_id == user.id, ManualPaymentRequest.status == "pending"
            )
        )
    ).scalars().first()
    if pending is not None:
        raise ConflictError(
            "Sizda ko'rib chiqilayotgan to'lov so'rovi bor. Iltimos kuting.",
            code="pending_request_exists",
        )

    card = await db.get(ManualPaymentCard, card_id) if card_id else None

    request = ManualPaymentRequest(
        user_id=user.id,
        reference=wallet_service.new_reference("MP"),
        amount=amount,
        card_id=card.id if card else None,
        receipt_path=receipt_relative_path.replace("\\", "/"),
        status="pending",
        source=source,
    )
    db.add(request)
    await db.commit()
    await db.refresh(request)
    await log_payment(
        db,
        "manual",
        "receipt_submitted",
        f"user={user.id} amount={amount} ref={request.reference}",
        reference=request.reference,
    )
    return request



async def approve_manual_request(
    db: AsyncSession, request: ManualPaymentRequest, *, admin_id: int
) -> Transaction:
    if request.status != "pending":
        raise ConflictError("Bu so'rov allaqachon ko'rib chiqilgan", code="request_already_reviewed")

    tx = await wallet_service.credit(
        db,
        user_id=request.user_id,
        amount=request.amount,
        type_=TransactionType.TOPUP,
        provider="manual",
        provider_transaction_id=request.reference,
        description=f"Qo'lda to'lov tasdiqlandi ({request.reference})",
        commit=False,
    )
    request.status = "approved"
    request.reviewed_by_id = admin_id
    request.reviewed_at = utcnow()
    request.transaction_id = tx.id
    await db.commit()
    await db.refresh(tx)
    await log_payment(
        db,
        "manual",
        "approved",
        f"admin={admin_id} request={request.reference} amount={request.amount}",
        reference=request.reference,
    )
    return tx


async def reject_manual_request(
    db: AsyncSession,
    request: ManualPaymentRequest,
    *,
    admin_id: int,
    reason: str = "",
) -> ManualPaymentRequest:
    if request.status != "pending":
        raise ConflictError("Bu so'rov allaqachon ko'rib chiqilgan", code="request_already_reviewed")
    request.status = "rejected"
    request.reviewed_by_id = admin_id
    request.reviewed_at = utcnow()
    request.reject_reason = reason or "Rad etildi"
    await db.commit()
    await db.refresh(request)
    await log_payment(
        db,
        "manual",
        "rejected",
        f"admin={admin_id} request={request.reference} reason={reason}",
        level="warning",
        reference=request.reference,
    )
    return request


async def handle_webhook(
    db: AsyncSession,
    provider_code: str,
    *,
    payload: dict,
    headers: dict,
    raw_body: bytes,
    ip_address: Optional[str] = None,
) -> dict:
    """Verify + persist a provider callback, then credit the wallet when paid."""
    import json

    if provider_code not in payments.REGISTRY:
        raise NotFoundError("Provider topilmadi", code="provider_not_found")

    provider_row = await payments.get_provider_row(db, provider_code)
    if provider_row is None:
        raise NotFoundError("Provider sozlanmagan", code="provider_not_configured")

    provider = payments.provider_class(provider_code)(provider_row)
    body_text = raw_body.decode("utf-8", "ignore") if raw_body else json.dumps(payload, ensure_ascii=False)
    result = await provider.handle_webhook(db, payload=payload, headers=headers, raw_body=raw_body)

    webhook = PaymentWebhook(
        provider_code=provider_code,
        event_type=str(payload.get("method") or payload.get("action") or "callback")[:64],
        payload=body_text[:20000],
        signature=(headers.get("sign_string") or headers.get("authorization") or "")[:512],
        signature_valid=bool(result.ok),
        processed=False,
        ip_address=ip_address,
        created_at=utcnow(),
    )
    db.add(webhook)

    if not result.ok:
        webhook.processing_error = result.message
        await db.commit()
        await log_payment(db, provider_code, "webhook_rejected", result.message, level="warning")
        return {"ok": False, "message": result.message}

    if result.is_paid and result.reference:
        tx = await wallet_service.get_transaction(db, result.reference)
        if tx is not None and tx.status != TransactionStatus.COMPLETED:
            tx.provider = provider_code
            tx.provider_transaction_id = result.provider_transaction_id
            await wallet_service.credit(
                db,
                user_id=tx.user_id,
                amount=tx.amount,
                type_=TransactionType.TOPUP,
                provider=provider_code,
                provider_transaction_id=result.provider_transaction_id,
                description=f"{provider.title} orqali to'ldirish",
                reference=tx.reference,
                commit=False,
            )
    elif result.is_cancelled and result.reference:
        tx = await wallet_service.get_transaction(db, result.reference)
        if tx is not None and tx.status == TransactionStatus.PENDING:
            tx.status = TransactionStatus.CANCELLED

    webhook.processed = True
    await db.commit()
    await log_payment(
        db,
        provider_code,
        "webhook_processed",
        f"paid={result.is_paid} ref={result.reference} amount={result.amount}",
        reference=result.reference,
    )
    return {"ok": True, "paid": result.is_paid, "reference": result.reference}


def receipt_storage_path(filename: str) -> Path:
    folder = Path(settings.STORAGE_DIR) / "receipts"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / filename


async def list_manual_requests(
    db: AsyncSession, status: Optional[str] = None, limit: int = 50, offset: int = 0
):
    stmt = select(ManualPaymentRequest)
    count_stmt = select(func.count(ManualPaymentRequest.id))
    if status:
        stmt = stmt.where(ManualPaymentRequest.status == status)
        count_stmt = count_stmt.where(ManualPaymentRequest.status == status)
    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(stmt.order_by(ManualPaymentRequest.created_at.desc()).limit(limit).offset(offset))
    ).scalars().all()
    return list(rows), total


async def get_payment_provider_rows(db: AsyncSession):
    rows = (await db.execute(select(PaymentProvider).order_by(PaymentProvider.id.asc()))).scalars().all()
    return list(rows)
