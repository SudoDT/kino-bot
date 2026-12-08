"""Provider registry: the single place to register new payment integrations."""
from __future__ import annotations

from typing import Dict, List, Optional, Type

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PaymentProvider, ProviderType
from app.services.payments.base import PaymentProviderBase
from app.services.payments.click import ClickPaymentProvider
from app.services.payments.manual import ManualPaymentProvider
from app.services.payments.payme import PaymePaymentProvider

REGISTRY: Dict[str, Type[PaymentProviderBase]] = {
    ManualPaymentProvider.code: ManualPaymentProvider,
    ClickPaymentProvider.code: ClickPaymentProvider,
    PaymePaymentProvider.code: PaymePaymentProvider,
}

DEFAULT_PROVIDERS = [
    {"code": "manual", "title": "Qo'lda to'lov (karta)", "provider_type": ProviderType.MANUAL, "active": True},
    {"code": "click", "title": "Click", "provider_type": ProviderType.CLICK, "active": False},
    {"code": "payme", "title": "Payme", "provider_type": ProviderType.PAYME, "active": False},
]


def provider_class(code: str) -> Type[PaymentProviderBase]:
    cls = REGISTRY.get(code)
    if cls is None:
        raise KeyError(f"Unknown payment provider: {code}")
    return cls


def available_codes() -> List[str]:
    return list(REGISTRY.keys())


async def get_provider_row(db: AsyncSession, code: str) -> Optional[PaymentProvider]:
    stmt = select(PaymentProvider).where(PaymentProvider.code == code)
    return (await db.execute(stmt)).scalars().first()


async def get_provider(db: AsyncSession, code: str) -> PaymentProviderBase:
    row = await get_provider_row(db, code)
    return provider_class(code)(row)


async def active_providers(db: AsyncSession) -> List[PaymentProviderBase]:
    rows = (await db.execute(select(PaymentProvider).where(PaymentProvider.is_active.is_(True)))).scalars().all()
    return [provider_class(r.code)(r) for r in rows if r.code in REGISTRY]


async def ensure_default_providers(db: AsyncSession) -> None:
    """Idempotently create the provider rows so admin can configure them."""
    changed = False
    for item in DEFAULT_PROVIDERS:
        existing = await get_provider_row(db, item["code"])
        if existing is None:
            db.add(
                PaymentProvider(
                    code=item["code"],
                    title=item["title"],
                    provider_type=item["provider_type"],
                    is_active=item["active"],
                    test_mode=True,
                )
            )
            changed = True
    if changed:
        await db.commit()
