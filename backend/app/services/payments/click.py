"""Click (click.uz) SHOP-API integration: payment link + prepare/complete callbacks."""
from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import PaymentLog, Transaction, utcnow
from app.services.payments.base import PaymentIntent, PaymentProviderBase, WebhookResult


class ClickPaymentProvider(PaymentProviderBase):
    """Docs: https://docs.click.uz/click-api/

    sign_string (prepare)  = md5(click_trans_id + service_id + SECRET_KEY + merchant_trans_id + amount + action + sign_time)
    sign_string (complete) = md5(click_trans_id + service_id + SECRET_KEY + merchant_trans_id
                                 + merchant_prepare_id + amount + action + sign_time)
    Amount is sent in so'm (Click expects the amount as configured in the cabinet).
    """

    code = "click"
    title = "Click"
    supports_auto_confirm = True

    def _sign(self, parts: list) -> str:
        raw = "".join(str(p) for p in parts)
        return hashlib.md5(raw.encode("utf-8")).hexdigest()

    def prepare_sign(self, click_trans_id, service_id, merchant_trans_id, amount, action, sign_time) -> str:
        return self._sign([click_trans_id, service_id, self.secret(), merchant_trans_id, amount, action, sign_time])

    def complete_sign(
        self, click_trans_id, service_id, merchant_trans_id, merchant_prepare_id, amount, action, sign_time
    ) -> str:
        return self._sign(
            [click_trans_id, service_id, self.secret(), merchant_trans_id, merchant_prepare_id, amount, action, sign_time]
        )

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
        if not self.provider or not self.provider.is_active:
            return PaymentIntent(ok=False, provider=self.code, reference=reference, message="Click o'chirilgan")
        if not self.provider.service_id or not self.provider.merchant_id:
            return PaymentIntent(
                ok=False, provider=self.code, reference=reference, message="Click sozlamalari to'liq emas"
            )

        base = "https://my.click.uz/services/pay"
        params = (
            f"?service_id={self.provider.service_id}"
            f"&merchant_id={self.provider.merchant_id}"
            f"&amount={amount}"
            f"&transaction_param={reference}"
        )
        if return_url:
            params += f"&return_url={return_url}"

        db.add(
            PaymentLog(
                provider_code=self.code,
                action="create_payment",
                level="info",
                message=f"Payment link created for {amount} UZS",
                transaction_reference=reference,
                created_at=utcnow(),
            )
        )
        await db.commit()
        return PaymentIntent(
            ok=True,
            provider=self.code,
            reference=reference,
            payment_url=base + params,
            message="Click to'lov sahifasiga o'tilmoqda",
        )

    async def handle_webhook(
        self,
        db: AsyncSession,
        *,
        payload: Dict[str, Any],
        headers: Dict[str, str],
        raw_body: bytes,
    ) -> WebhookResult:
        """Click sends form-data: action=0 (prepare) / action=1 (complete)."""
        try:
            action = int(payload.get("action", payload.get("click_trans_id") and 1 or 0))
        except (TypeError, ValueError):
            action = 0
        click_trans_id = payload.get("click_trans_id")
        service_id = payload.get("service_id")
        merchant_trans_id = payload.get("merchant_trans_id")
        amount = payload.get("amount")
        sign_string = payload.get("sign_string", "")
        sign_time = payload.get("sign_time")
        error = int(payload.get("error", 0) or 0)

        expected = (
            self.prepare_sign(click_trans_id, service_id, merchant_trans_id, amount, action, sign_time)
            if action == 0
            else self.complete_sign(
                click_trans_id,
                service_id,
                merchant_trans_id,
                payload.get("merchant_prepare_id", ""),
                amount,
                action,
                sign_time,
            )
        )
        if not sign_string or expected.lower() != str(sign_string).lower():
            return WebhookResult(ok=False, message="Invalid sign_string", raw=payload)

        if error < 0:
            return WebhookResult(
                ok=True,
                message="Cancelled by user",
                reference=str(merchant_trans_id),
                is_cancelled=True,
                raw=payload,
            )

        try:
            amount_int = int(float(amount or 0))
        except (TypeError, ValueError):
            amount_int = 0

        return WebhookResult(
            ok=True,
            message="Prepare ok" if action == 0 else "Payment completed",
            reference=str(merchant_trans_id),
            amount=amount_int,
            provider_transaction_id=str(click_trans_id),
            is_paid=action == 1,
            raw=payload,
        )

    async def test_connection(self, db: AsyncSession) -> tuple:
        if not self.provider:
            return False, "Provider topilmadi"
        if not self.provider.service_id or not self.provider.merchant_id or not self.secret():
            return False, "service_id, merchant_id va secret_key to'ldirilishi shart"
        return True, "Click sozlamalari to'ldirilgan (kalitlar saqlangan)"

    async def verify_transaction(self, db: AsyncSession, transaction: Transaction) -> bool:
        return transaction.status is not None
