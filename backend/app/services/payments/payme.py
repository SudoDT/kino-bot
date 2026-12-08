"""Payme (payme.uz) Merchant API integration (JSON-RPC, amount in tiyin)."""
from __future__ import annotations

import base64
import binascii
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import constant_compare
from app.models import PaymentLog, Transaction, TransactionStatus, TransactionType, utcnow
from app.services.payments.base import PaymentIntent, PaymentProviderBase, WebhookResult

ERR_AUTH = -32504
ERR_METHOD = -32601
ERR_INVALID_AMOUNT = -31001
ERR_TX_NOT_FOUND = -31003
ERR_TX_EXISTS = -31050

PAYME_STATE_CREATED = 1
PAYME_STATE_PERFORMED = 2
PAYME_STATE_CANCELLED = -1


class PaymePaymentProvider(PaymentProviderBase):
    """Docs: https://developer.help.paycom.uz/

    Auth: Basic base64(login:SECRET_KEY); login defaults to "Paycom".
    Amount is in tiyin (1 so'm = 100 tiyin); we store so'm internally.
    """

    code = "payme"
    title = "Payme"
    supports_auto_confirm = True

    def check_auth(self, headers: Dict[str, str]) -> bool:
        header = headers.get("authorization") or headers.get("Authorization") or ""
        if not header.lower().startswith("basic "):
            return False
        try:
            decoded = base64.b64decode(header.split(" ", 1)[1]).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, IndexError):
            return False
        login, _, key = decoded.partition(":")
        expected_key = self.secret()
        if not expected_key:
            return False
        merchant_login = (self.provider.merchant_id if self.provider else None) or "Paycom"
        return constant_compare(login, merchant_login) and constant_compare(key, expected_key)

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
            return PaymentIntent(ok=False, provider=self.code, reference=reference, message="Payme o'chirilgan")
        if not self.secret():
            return PaymentIntent(
                ok=False, provider=self.code, reference=reference, message="Payme kaliti sozlanmagan"
            )
        raw = f"m={self.provider.merchant_id};ac.order_id={reference};a={amount * 100}"
        encoded = base64.b64encode(raw.encode("utf-8")).decode("utf-8")
        url = f"https://checkout.paycom.uz/{encoded}"
        db.add(
            PaymentLog(
                provider_code=self.code,
                action="create_payment",
                level="info",
                message=f"Payme checkout link for {amount} UZS",
                transaction_reference=reference,
                created_at=utcnow(),
            )
        )
        await db.commit()
        return PaymentIntent(
            ok=True,
            provider=self.code,
            reference=reference,
            payment_url=url,
            message="Payme to'lov sahifasiga o'tilmoqda",
        )

    async def handle_webhook(
        self,
        db: AsyncSession,
        *,
        payload: Dict[str, Any],
        headers: Dict[str, str],
        raw_body: bytes,
    ) -> WebhookResult:
        method = payload.get("method", "unknown")
        params = payload.get("params") or {}
        account = params.get("account") or {}
        reference = account.get("order_id") or params.get("order_id")
        if not self.check_auth(headers):
            return WebhookResult(ok=False, message="Unauthorized", reference=reference, raw=payload)
        if method == "PerformTransaction":
            return WebhookResult(
                ok=True,
                message="Performed",
                reference=reference,
                amount=int(params.get("amount", 0)) // 100,
                provider_transaction_id=params.get("id"),
                is_paid=True,
                raw=payload,
            )
        if method == "CancelTransaction":
            return WebhookResult(
                ok=True, message="Cancelled", reference=reference, is_cancelled=True, raw=payload
            )
        return WebhookResult(ok=True, message=method, reference=reference, raw=payload)



    async def _find_transaction(self, db: AsyncSession, reference: str) -> Optional[Transaction]:
        stmt = select(Transaction).where(Transaction.reference == reference)
        return (await db.execute(stmt)).scalars().first()

    async def payme_rpc(self, db: AsyncSession, payload: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, Any]:
        """Full JSON-RPC implementation of the Payme Merchant API."""
        rpc_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params") or {}

        def error(code: int, message: str) -> Dict[str, Any]:
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {"code": code, "message": {"ru": message, "uz": message}, "data": message},
            }

        def ok(data: Dict[str, Any]) -> Dict[str, Any]:
            return {"jsonrpc": "2.0", "id": rpc_id, "result": data}

        if not self.check_auth(headers):
            return error(ERR_AUTH, "Authorization failed")

        account = params.get("account") or {}
        reference = account.get("order_id")
        transaction = await self._find_transaction(db, str(reference)) if reference else None

        if method == "CheckPerformTransaction":
            if transaction is None:
                return error(ERR_TX_NOT_FOUND, "Order not found")
            if transaction.status in (TransactionStatus.CANCELLED, TransactionStatus.FAILED):
                return error(ERR_TX_NOT_FOUND, "Transaction cancelled")
            if transaction.status == TransactionStatus.COMPLETED:
                # Already paid: report it instead of allowing a second charge.
                return error(ERR_TX_EXISTS, "Transaction already performed")
            if int(params.get("amount", 0)) // 100 != transaction.amount:
                return error(ERR_INVALID_AMOUNT, "Invalid amount")
            return ok({"allow": True})

        if method == "CreateTransaction":
            if transaction is None:
                return error(ERR_TX_NOT_FOUND, "Order not found")
            if transaction.status in (TransactionStatus.CANCELLED, TransactionStatus.FAILED):
                return error(ERR_TX_NOT_FOUND, "Transaction cancelled")
            if transaction.status == TransactionStatus.COMPLETED:
                return error(ERR_TX_EXISTS, "Transaction already performed")
            if transaction.provider_transaction_id:
                return error(ERR_TX_EXISTS, "Transaction already exists")
            if int(params.get("amount", 0)) // 100 != transaction.amount:
                return error(ERR_INVALID_AMOUNT, "Invalid amount")
            transaction.provider = self.code
            transaction.provider_transaction_id = str(params.get("id"))
            await db.commit()
            return ok(
                {
                    "create_time": int(utcnow().timestamp() * 1000),
                    "transaction": str(transaction.id),
                    "state": PAYME_STATE_CREATED,
                }
            )

        if method == "PerformTransaction":
            if transaction is None:
                return error(ERR_TX_NOT_FOUND, "Order not found")
            if transaction.provider_transaction_id != str(params.get("id")):
                return error(ERR_TX_NOT_FOUND, "Transaction id mismatch")
            if transaction.status == TransactionStatus.CANCELLED:
                # Money must never be credited for a cancelled order.
                return error(ERR_TX_NOT_FOUND, "Transaction cancelled")
            if transaction.status != TransactionStatus.COMPLETED:
                from app.services import wallet_service

                await wallet_service.credit(
                    db,
                    user_id=transaction.user_id,
                    amount=transaction.amount,
                    type_=TransactionType.TOPUP,
                    provider=self.code,
                    provider_transaction_id=str(params.get("id")),
                    description="Payme orqali to'ldirish",
                    reference=transaction.reference,
                )
            return ok(
                {
                    "perform_time": int(utcnow().timestamp() * 1000),
                    "transaction": str(transaction.id),
                    "state": PAYME_STATE_PERFORMED,
                }
            )

        if method == "CancelTransaction":
            if transaction is None:
                return error(ERR_TX_NOT_FOUND, "Order not found")
            if transaction.status == TransactionStatus.COMPLETED:
                from app.services import wallet_service

                await wallet_service.debit(
                    db,
                    user_id=transaction.user_id,
                    amount=transaction.amount,
                    type_=TransactionType.REFUND,
                    provider=self.code,
                    description="Payme bekor qilish (refund)",
                )
            else:
                transaction.status = TransactionStatus.CANCELLED
                await db.commit()
            return ok(
                {
                    "cancel_time": int(utcnow().timestamp() * 1000),
                    "transaction": str(transaction.id),
                    "state": PAYME_STATE_CANCELLED,
                }
            )

        if method == "CheckTransaction":
            if transaction is None:
                return error(ERR_TX_NOT_FOUND, "Order not found")
            performed = transaction.status == TransactionStatus.COMPLETED
            cancelled = transaction.status in (TransactionStatus.CANCELLED, TransactionStatus.FAILED)
            if cancelled:
                state = PAYME_STATE_CANCELLED
            elif performed:
                state = PAYME_STATE_PERFORMED
            else:
                state = PAYME_STATE_CREATED
            return ok(
                {
                    "create_time": int(transaction.created_at.timestamp() * 1000),
                    "perform_time": int((transaction.updated_at or utcnow()).timestamp() * 1000)
                    if performed
                    else 0,
                    "cancel_time": int((transaction.updated_at or utcnow()).timestamp() * 1000)
                    if cancelled
                    else 0,
                    "transaction": str(transaction.id),
                    "state": state,
                    "reason": transaction.meta if cancelled else None,
                }
            )

        if method == "GetStatement":
            return ok({"transactions": []})

        return error(ERR_METHOD, "Method not found")

    async def test_connection(self, db: AsyncSession) -> tuple:
        if not self.provider:
            return False, "Provider topilmadi"
        if not self.provider.merchant_id or not self.secret():
            return False, "merchant_id va secret_key to'ldirilishi shart"
        return True, "Payme sozlamalari to'ldirilgan (kalitlar shifrlangan holda saqlanadi)"

    async def verify_transaction(self, db: AsyncSession, transaction: Transaction) -> bool:
        return transaction.provider_transaction_id is not None
