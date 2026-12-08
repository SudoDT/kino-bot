"""Plans, subscriptions, wallet top-ups, manual receipts, promos, provider callbacks."""
from __future__ import annotations

import secrets
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, get_current_user, rate_limited
from app.core.config import settings
from app.core.errors import NotFoundError, ValidationError
from app.db.base import utcnow
from app.db.session import get_db
from app.models import (
    ManualPaymentCard,
    ManualPaymentRequest,
    Plan,
    PlanCode,
    PromoCode,
    PromoRedemption,
    TransactionType,
    User,
)
from app.schemas.billing import (
    BuySubscriptionRequest,
    ManualPaymentCardOut,
    ManualPaymentRequestOut,
    PaymentInitResponse,
    PlanPriceItem,
    PlanWithPrices,
    PromoApplyRequest,
    PromoResult,
    SubscriptionOut,
    TopupRequest,
    TransactionOut,
    WalletOut,
)
from app.schemas.common import Message, Paginated
from app.services import payment_service, payments, wallet_service
from app.services.subscription_service import (
    cancel_subscription,
    create_or_extend_subscription,
    get_active_subscription,
    get_plan_by_code,
    plan_price,
)

router = APIRouter(tags=["Billing"])

ALLOWED_RECEIPT_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
RECEIPT_MAX_BYTES = 8 * 1024 * 1024


# --------------------------- plans (public) --------------------------------
@router.get("/plans", response_model=List[PlanWithPrices])
async def list_plans(db: AsyncSession = Depends(get_db)) -> List[PlanWithPrices]:
    """Public plan catalogue with per-duration prices."""
    rows = (
        await db.execute(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order.asc()))
    ).scalars().all()

    result: List[PlanWithPrices] = []
    for plan in rows:
        durations = [30, 60, 90, 180, 365] if plan.code != PlanCode.FREE else [30]
        result.append(
            PlanWithPrices(
                id=plan.id,
                code=plan.code.value,
                name_uz=plan.name_uz,
                name_ru=plan.name_ru,
                description_uz=plan.description_uz,
                description_ru=plan.description_ru,
                price_per_day=plan.price_per_day,
                max_devices=plan.max_devices,
                max_quality=plan.max_quality,
                min_duration_days=plan.min_duration_days,
                has_ads=plan.has_ads,
                ad_min_seconds=plan.ad_min_seconds,
                ad_max_seconds=plan.ad_max_seconds,
                requires_channel_subscription=plan.requires_channel_subscription,
                is_active=plan.is_active,
                allowed_access_levels=plan.allowed_access_levels,
                allowed_qualities=plan.allowed_qualities,
                prices=[PlanPriceItem(duration_days=d, price=plan_price(plan, d)) for d in durations],
            )
        )
    return result


# --------------------------- subscription ----------------------------------
@router.get("/subscription", response_model=Optional[SubscriptionOut])
async def my_subscription(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Optional[SubscriptionOut]:
    sub = await get_active_subscription(db, user.id)
    if sub is None:
        return None
    payload = SubscriptionOut.model_validate(sub)
    payload.plan_name = sub.plan.name_uz if sub.plan else None
    return payload


@router.post("/subscription/buy", response_model=SubscriptionOut)
async def buy_subscription(
    payload: BuySubscriptionRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SubscriptionOut:
    """Charge the wallet and activate/extend the plan atomically."""
    await rate_limited(f"buy:{user.id}", 10)

    plan = await get_plan_by_code(db, payload.plan_code)
    if not plan.is_active:
        raise ValidationError("Bu tarif vaqtincha o'chirilgan", code="plan_inactive")

    price = plan_price(plan, payload.duration_days)
    if price <= 0:
        raise ValidationError("Tarif narxi sozlanmagan", code="invalid_plan_price")

    tx = await wallet_service.debit(
        db,
        user_id=user.id,
        amount=price,
        type_=TransactionType.SUBSCRIPTION,
        description=f"{plan.name_uz} · {payload.duration_days} kun",
        commit=False,
    )
    sub = await create_or_extend_subscription(
        db, user, plan, payload.duration_days, price_paid=price, commit=False
    )
    tx.subscription_id = sub.id
    await db.commit()
    await db.refresh(sub)

    out = SubscriptionOut.model_validate(sub)
    out.plan_name = plan.name_uz
    return out


@router.post("/subscription/cancel", response_model=Message)
async def cancel_my_subscription(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> Message:
    sub = await get_active_subscription(db, user.id)
    if sub is None:
        raise NotFoundError("Faol obuna topilmadi", code="no_active_subscription")
    await cancel_subscription(db, sub, reason="user_cancelled")
    return Message(message="Obuna bekor qilindi")


# --------------------------- wallet ----------------------------------------
@router.get("/wallet", response_model=WalletOut)
async def my_wallet(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> WalletOut:
    from app.services import settings_service

    return WalletOut(
        balance=user.balance,
        bonus_balance=user.bonus_balance,
        min_topup=settings_service.get_int("payment.min_topup", 5000),
        max_topup=settings_service.get_int("payment.max_topup", 5_000_000),
    )


@router.get("/wallet/transactions", response_model=Paginated[TransactionOut])
async def my_transactions(
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[TransactionOut]:
    rows, total = await wallet_service.list_transactions(
        db, user.id, limit=page_size, offset=(page - 1) * page_size
    )
    return Paginated.build([TransactionOut.model_validate(t) for t in rows], total, page, page_size)


@router.post("/wallet/topup", response_model=PaymentInitResponse)
async def topup(
    payload: TopupRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaymentInitResponse:
    """Start a top-up through the chosen provider (manual by default)."""
    await rate_limited(f"topup:{user.id}", 10)
    intent = await payment_service.initiate_topup(
        db,
        user,
        amount=payload.amount,
        provider_code=payload.provider,
        return_url=f"{settings.WEBAPP_URL}/wallet",
    )
    card = ManualPaymentCardOut(**intent.extra["card"]) if intent.extra.get("card") else None
    return PaymentInitResponse(
        ok=intent.ok,
        provider=intent.provider,
        payment_url=intent.payment_url,
        reference=intent.reference,
        message=intent.message,
        requires_receipt=bool(intent.extra.get("requires_receipt")),
        card=card,
    )


@router.get("/wallet/manual-cards", response_model=List[ManualPaymentCardOut])
async def manual_cards(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> List[ManualPaymentCardOut]:
    rows = (
        await db.execute(
            select(ManualPaymentCard)
            .where(ManualPaymentCard.is_active.is_(True))
            .order_by(ManualPaymentCard.sort_order.asc())
        )
    ).scalars().all()
    return [ManualPaymentCardOut.model_validate(c) for c in rows]


def _safe_receipt_name(filename: str) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".pdf"}:
        suffix = ".jpg"
    return f"{utcnow().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(6)}{suffix}"


@router.post("/wallet/manual-receipt", response_model=ManualPaymentRequestOut)
async def upload_manual_receipt(
    amount: int = Form(..., ge=1000, le=100_000_000),
    card_id: Optional[int] = Form(default=None),
    receipt: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ManualPaymentRequestOut:
    """Store a payment receipt; the wallet is credited only after admin approval."""
    await rate_limited(f"receipt:{user.id}", 5)

    if receipt.content_type not in ALLOWED_RECEIPT_TYPES:
        raise ValidationError("Faqat JPG, PNG, WEBP yoki PDF yuklash mumkin", code="invalid_file_type")

    content = await receipt.read()
    if not content:
        raise ValidationError("Fayl bo'sh", code="empty_file")
    if len(content) > RECEIPT_MAX_BYTES:
        raise ValidationError("Fayl hajmi 8 MB dan oshmasligi kerak", code="file_too_large")

    filename = _safe_receipt_name(receipt.filename or "")
    payment_service.receipt_storage_path(filename).write_bytes(content)

    row = await payment_service.submit_manual_receipt(
        db,
        user,
        amount=amount,
        receipt_relative_path=f"receipts/{filename}",
        card_id=card_id,
        source="web",
    )
    return ManualPaymentRequestOut.model_validate(row)


@router.get("/wallet/manual-requests", response_model=Paginated[ManualPaymentRequestOut])
async def my_manual_requests(
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Paginated[ManualPaymentRequestOut]:
    total = (
        await db.execute(
            select(func.count(ManualPaymentRequest.id)).where(ManualPaymentRequest.user_id == user.id)
        )
    ).scalar() or 0
    rows = (
        await db.execute(
            select(ManualPaymentRequest)
            .where(ManualPaymentRequest.user_id == user.id)
            .order_by(ManualPaymentRequest.created_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).scalars().all()
    return Paginated.build(
        [ManualPaymentRequestOut.model_validate(r) for r in rows], int(total), page, page_size
    )


@router.get("/wallet/providers")
async def available_providers(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list:
    """Which top-up methods the admin has enabled."""
    rows = await payment_service.get_payment_provider_rows(db)
    return [
        {"code": r.code, "title": r.title, "is_active": r.is_active, "test_mode": r.test_mode}
        for r in rows
        if r.is_active
    ]



# --------------------------- promo codes -----------------------------------
@router.post("/promo/apply", response_model=PromoResult)
async def apply_promo(
    payload: PromoApplyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PromoResult:
    await rate_limited(f"promo:{user.id}", 10)

    code = payload.code.strip().upper()
    promo = (await db.execute(select(PromoCode).where(PromoCode.code == code))).scalars().first()
    if promo is None or not promo.is_active:
        raise NotFoundError("Promo kod topilmadi", code="promo_not_found")

    now = utcnow()
    if promo.valid_from and promo.valid_from > now:
        raise ValidationError("Promo kod hali boshlanmagan", code="promo_not_started")
    if promo.valid_until and promo.valid_until < now:
        raise ValidationError("Promo kod muddati tugagan", code="promo_expired")
    if promo.max_uses and promo.uses_count >= promo.max_uses:
        raise ValidationError("Promo kod limiti tugagan", code="promo_exhausted")

    used = (
        await db.execute(
            select(PromoRedemption).where(
                PromoRedemption.promo_code_id == promo.id, PromoRedemption.user_id == user.id
            )
        )
    ).scalars().all()
    if len(used) >= promo.per_user_limit:
        raise ValidationError("Siz bu promo kodni allaqachon ishlatgansiz", code="promo_already_used")

    subscription_payload = None
    if promo.kind == "subscription" and promo.plan_code:
        plan = await get_plan_by_code(db, promo.plan_code)
        days = promo.duration_days or plan.min_duration_days
        sub = await create_or_extend_subscription(db, user, plan, days, price_paid=0, commit=False)
        await db.flush()
        subscription_payload = SubscriptionOut.model_validate(sub)
        subscription_payload.plan_name = plan.name_uz
        message = f"{plan.name_uz} · {days} kun faollashtirildi"
    else:
        amount = promo.amount
        if promo.kind == "discount":
            amount = int(user.balance * promo.amount / 100)
        user.balance += amount
        db.add(
            PromoRedemption(
                promo_code_id=promo.id, user_id=user.id, amount=amount, created_at=utcnow()
            )
        )
        message = f"Balansingizga {wallet_service.format_money(amount)} so'm qo'shildi"

    promo.uses_count += 1
    await db.commit()
    await db.refresh(user)

    return PromoResult(
        ok=True,
        kind=promo.kind,
        amount=promo.amount if promo.kind != "subscription" else 0,
        message=message,
        balance=user.balance,
        subscription=subscription_payload,
    )



# --------------------- provider callbacks (public) -------------------------
@router.post("/payments/webhooks/{provider_code}")
async def provider_webhook(
    provider_code: str, request: Request, db: AsyncSession = Depends(get_db)
) -> dict:
    """Generic callback endpoint; each provider verifies its own signature."""
    import json
    from urllib.parse import parse_qsl

    raw_body = await request.body()
    content_type = (request.headers.get("content-type") or "").lower()

    if "application/json" in content_type:
        try:
            payload = json.loads(raw_body or b"{}")
        except ValueError:
            payload = {}
    else:
        payload = dict(parse_qsl(raw_body.decode("utf-8", "ignore"), keep_blank_values=True))

    headers = {k.lower(): v for k, v in request.headers.items()}
    return await payment_service.handle_webhook(
        db,
        provider_code,
        payload=payload,
        headers=headers,
        raw_body=raw_body,
        ip_address=client_ip(request),
    )


@router.post("/payments/payme")
async def payme_rpc_entrypoint(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    """Payme JSON-RPC (Basic auth with the merchant key)."""
    import json

    raw_body = await request.body()
    try:
        payload = json.loads(raw_body or b"{}")
    except ValueError:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}

    headers = {k.lower(): v for k, v in request.headers.items()}
    row = await payments.get_provider_row(db, "payme")
    if row is None:
        return {
            "jsonrpc": "2.0",
            "id": payload.get("id"),
            "error": {"code": -32504, "message": "Not configured"},
        }
    return await payments.PaymePaymentProvider(row).payme_rpc(db, payload, headers)


@router.api_route("/payments/click/prepare", methods=["GET", "POST"])
async def click_prepare(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    """Click SHOP-API prepare step (form-data, signature verified)."""
    from urllib.parse import parse_qsl

    raw_body = await request.body()
    payload = dict(parse_qsl(raw_body.decode("utf-8", "ignore"), keep_blank_values=True))
    headers = {k.lower(): v for k, v in request.headers.items()}
    result = await payment_service.handle_webhook(
        db,
        "click",
        payload=payload,
        headers=headers,
        raw_body=raw_body,
        ip_address=client_ip(request),
    )
    if not result.get("ok"):
        return {"error": -1, "error_note": "SIGN CHECK FAILED"}
    return {
        "click_trans_id": payload.get("click_trans_id"),
        "merchant_trans_id": payload.get("merchant_trans_id"),
        "merchant_prepare_id": 1,
        "error": 0,
        "error_note": "Success",
    }


@router.post("/payments/click/complete")
async def click_complete(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    """Click SHOP-API complete step: credits the wallet once (idempotent)."""
    from urllib.parse import parse_qsl

    raw_body = await request.body()
    payload = dict(parse_qsl(raw_body.decode("utf-8", "ignore"), keep_blank_values=True))
    headers = {k.lower(): v for k, v in request.headers.items()}
    result = await payment_service.handle_webhook(
        db,
        "click",
        payload=payload,
        headers=headers,
        raw_body=raw_body,
        ip_address=client_ip(request),
    )
    if not result.get("ok"):
        return {"error": -1, "error_note": "SIGN CHECK FAILED"}
    return {
        "click_trans_id": payload.get("click_trans_id"),
        "merchant_trans_id": payload.get("merchant_trans_id"),
        "merchant_confirm_id": 1,
        "error": 0,
        "error_note": "Success",
    }

    return Message(message="Obuna bekor qilindi")
