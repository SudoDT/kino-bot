"""Manual (receipt based) payment provider."""
from __future__ import annotations

from typing import Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ManualPaymentCard
from app.services.payments.base import PaymentIntent, PaymentProviderBase, WebhookResult


class ManualPaymentProvider(PaymentProviderBase):
    """Uses admin card details + receipt upload; balance is credited after approval."""

    code = "manual"
    title = "Qo'lda to'lov (karta orqali)"
    supports_auto_confirm = False

    async def create_payment(
        self,
        db: AsyncSession,
        *,
        user_id: int,
        amount: int,
        reference: str,
        description: str = "",
        return_url: Optional[str] = None,
    ) -> PaymentIntent:
        card = (
            await db.execute(
                select(ManualPaymentCard)
                .where(ManualPaymentCard.is_active.is_(True))
                .order_by(ManualPaymentCard.sort_order.asc(), ManualPaymentCard.id.asc())
                .limit(1)
            )
        ).scalars().first()
        if card is None:
            return PaymentIntent(
                ok=False,
                provider=self.code,
                reference=reference,
                message="Administrator to'lov kartasini hali kiritmagan",
            )
        return PaymentIntent(
            ok=True,
            provider=self.code,
            reference=reference,
            message="Kartaga to'lov qiling va chekni yuklang",
            extra={
                "requires_receipt": True,
                "card": {
                    "id": card.id,
                    "card_number": card.card_number,
                    "card_holder": card.card_holder,
                    "bank_name": card.bank_name,
                    "phone": card.phone,
                },
            },
        )

    async def handle_webhook(
        self,
        db: AsyncSession,
        *,
        payload: Dict[str, Any],
        headers: Dict[str, str],
        raw_body: bytes,
    ) -> WebhookResult:
        return WebhookResult(ok=False, message="Qo'lda to'lovda webhook mavjud emas")

    async def test_connection(self, db: AsyncSession) -> tuple:
        card = (
            await db.execute(select(ManualPaymentCard).where(ManualPaymentCard.is_active.is_(True)))
        ).scalars().first()
        if card is None:
            return False, "Faol karta topilmadi. Admin panelda karta qo'shing."
        return True, f"Faol karta: {card.card_number} ({card.card_holder})"
