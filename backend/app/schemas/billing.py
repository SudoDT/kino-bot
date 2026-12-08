"""Billing, wallet, payment and subscription schemas."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class PlanOut(ORMModel):
    id: int
    code: str
    name_uz: str
    name_ru: str
    description_uz: Optional[str] = None
    description_ru: Optional[str] = None
    price_per_day: int
    max_devices: int
    max_quality: str
    min_duration_days: int
    has_ads: bool
    ad_min_seconds: int
    ad_max_seconds: int
    requires_channel_subscription: bool
    allowed_access_levels: List[str] = Field(default_factory=list)
    allowed_qualities: List[str] = Field(default_factory=list)
    is_active: bool = True


class PlanPriceItem(BaseModel):
    duration_days: int
    price: int


class PlanWithPrices(PlanOut):
    prices: List[PlanPriceItem] = Field(default_factory=list)


class BuySubscriptionRequest(BaseModel):
    plan_code: str = Field(pattern="^(basic|pro)$")
    duration_days: int = Field(ge=30, le=3650)


class SubscriptionOut(ORMModel):
    id: int
    plan_code: str
    plan_name: Optional[str] = None
    status: str
    starts_at: datetime
    expires_at: Optional[datetime] = None
    duration_days: int
    price_paid: int
    auto_renew: bool = False


class TransactionOut(ORMModel):
    id: int
    reference: str
    type: str
    status: str
    amount: int
    balance_after: int
    currency: str = "UZS"
    provider: Optional[str] = None
    description: Optional[str] = None
    created_at: datetime


class WalletOut(BaseModel):
    balance: int
    bonus_balance: int
    currency: str = "UZS"
    min_topup: int
    max_topup: int


class TopupRequest(BaseModel):
    amount: int = Field(gt=0, le=100_000_000)
    provider: str = Field(default="manual", max_length=32)


class ManualPaymentCardOut(ORMModel):
    id: int
    card_number: str
    card_holder: str
    bank_name: Optional[str] = None
    phone: Optional[str] = None


class ManualPaymentRequestOut(ORMModel):
    id: int
    reference: str
    amount: int
    status: str
    receipt_path: str
    reject_reason: Optional[str] = None
    created_at: datetime
    reviewed_at: Optional[datetime] = None


class PromoApplyRequest(BaseModel):
    code: str = Field(min_length=2, max_length=40)


class PromoResult(BaseModel):
    ok: bool
    kind: str
    amount: int = 0
    message: str
    balance: Optional[int] = None
    subscription: Optional[SubscriptionOut] = None


class PaymentProviderOut(ORMModel):
    id: int
    code: str
    title: str
    provider_type: str
    merchant_id: Optional[str] = None
    service_id: Optional[str] = None
    callback_url: Optional[str] = None
    webhook_url: Optional[str] = None
    is_active: bool
    test_mode: bool
    last_tested_at: Optional[datetime] = None
    last_test_ok: Optional[bool] = None
    api_key_masked: Optional[str] = None
    secret_key_masked: Optional[str] = None


class PaymentInitResponse(BaseModel):
    ok: bool
    provider: str
    payment_url: Optional[str] = None
    reference: Optional[str] = None
    message: str = ""
    requires_receipt: bool = False
    card: Optional[ManualPaymentCardOut] = None
