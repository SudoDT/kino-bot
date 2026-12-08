"""Common payment-provider interface; concrete integrations live next to it."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PaymentProvider, Transaction


@dataclass
class PaymentIntent:
    """Result of starting a payment: where to send the user."""

    ok: bool
    provider: str
    reference: Optional[str] = None
    payment_url: Optional[str] = None
    message: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class WebhookResult:
    """Normalised webhook outcome."""

    ok: bool
    message: str = ""
    reference: Optional[str] = None
    amount: Optional[int] = None
    provider_transaction_id: Optional[str] = None
    is_paid: bool = False
    is_cancelled: bool = False
    raw: Dict[str, Any] = field(default_factory=dict)


class PaymentProviderBase(ABC):
    """Every integration must implement this interface.

    Adding a new provider = add a subclass + register it in `registry.py`.
    Enabling/configuring it is done from the admin dashboard (no code edits).
    """

    code: str = ""
    title: str = ""
    supports_auto_confirm: bool = False

    def __init__(self, provider: Optional[PaymentProvider] = None) -> None:
        self.provider = provider

    # -- configuration -------------------------------------------------
    @property
    def is_active(self) -> bool:
        return bool(self.provider and self.provider.is_active)

    @property
    def test_mode(self) -> bool:
        return bool(self.provider and self.provider.test_mode)

    def secret(self) -> str:
        from app.core.security import decrypt_secret

        return decrypt_secret(self.provider.secret_key_enc) if self.provider else ""

    def api_key(self) -> str:
        from app.core.security import decrypt_secret

        return decrypt_secret(self.provider.api_key_enc) if self.provider else ""

    # -- lifecycle -----------------------------------------------------
    @abstractmethod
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
        """Create a payment and return the redirect URL (or instructions)."""

    @abstractmethod
    async def handle_webhook(
        self,
        db: AsyncSession,
        *,
        payload: Dict[str, Any],
        headers: Dict[str, str],
        raw_body: bytes,
    ) -> WebhookResult:
        """Verify signature and normalise the provider callback."""

    async def test_connection(self, db: AsyncSession) -> tuple:
        """Return (ok, message). Implemented per provider."""
        return False, "Test qo'llab-quvvatlanmaydi"

    async def verify_transaction(self, db: AsyncSession, transaction: Transaction) -> bool:
        """Optional: ask the provider whether a transaction is really paid."""
        return False
