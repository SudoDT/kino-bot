"""Wallet ledger: every balance change is a transaction row (idempotent)."""
from __future__ import annotations

import secrets
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.db.base import utcnow
from app.models import Transaction, TransactionStatus, TransactionType, User
from app.services import settings_service


def new_reference(prefix: str = "TX") -> str:
    return f"{prefix}-{utcnow().strftime('%y%m%d%H%M%S')}-{secrets.token_hex(3).upper()}"


async def get_transaction(db: AsyncSession, reference: str) -> Optional[Transaction]:
    stmt = select(Transaction).where(Transaction.reference == reference)
    return (await db.execute(stmt)).scalars().first()


async def create_pending(
    db: AsyncSession,
    *,
    user_id: int,
    amount: int,
    type_: TransactionType = TransactionType.TOPUP,
    provider: Optional[str] = "manual",
    description: Optional[str] = None,
    reference: Optional[str] = None,
    commit: bool = True,
) -> Transaction:
    """Create a PENDING ledger entry (used by top-up flows before confirmation)."""
    if amount <= 0:
        raise ValidationError("Summa musbat bo'lishi kerak", code="invalid_amount")
    ref = reference or new_reference("TP")
    if await get_transaction(db, ref):
        raise ConflictError("Bunday tranzaksiya mavjud", code="duplicate_transaction")
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("Foydalanuvchi topilmadi")

    tx = Transaction(
        user_id=user_id,
        reference=ref,
        type=type_,
        status=TransactionStatus.PENDING,
        amount=amount,
        balance_after=user.balance,
        provider=provider,
        description=description or "Balansni to'ldirish",
    )
    db.add(tx)
    if commit:
        await db.commit()
        await db.refresh(tx)
    return tx


async def credit(
    db: AsyncSession,
    *,
    user_id: int,
    amount: int,
    type_: TransactionType = TransactionType.TOPUP,
    provider: Optional[str] = None,
    provider_transaction_id: Optional[str] = None,
    description: Optional[str] = None,
    reference: Optional[str] = None,
    subscription_id: Optional[int] = None,
    meta: Optional[str] = None,
    commit: bool = True,
) -> Transaction:
    """Credit the wallet. Reusing a `reference` never double-credits."""
    if amount <= 0:
        raise ValidationError("Summa musbat bo'lishi kerak", code="invalid_amount")

    if reference:
        existing = await get_transaction(db, reference)
        if existing is not None:
            if existing.status == TransactionStatus.COMPLETED:
                return existing
            user = await db.get(User, existing.user_id)
            user.balance += existing.amount
            existing.status = TransactionStatus.COMPLETED
            existing.balance_after = user.balance
            existing.provider = provider or existing.provider
            existing.provider_transaction_id = provider_transaction_id or existing.provider_transaction_id
            if commit:
                await db.commit()
                await db.refresh(existing)
            return existing

    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("Foydalanuvchi topilmadi")

    user.balance += amount
    tx = Transaction(
        user_id=user_id,
        reference=reference or new_reference("TX"),
        type=type_,
        status=TransactionStatus.COMPLETED,
        amount=amount,
        balance_after=user.balance,
        provider=provider,
        provider_transaction_id=provider_transaction_id,
        description=description or "Balans to'ldirildi",
        subscription_id=subscription_id,
        meta=meta,
    )
    db.add(tx)
    if commit:
        await db.commit()
        await db.refresh(tx)
    return tx



async def debit(
    db: AsyncSession,
    *,
    user_id: int,
    amount: int,
    type_: TransactionType = TransactionType.SUBSCRIPTION,
    description: Optional[str] = None,
    reference: Optional[str] = None,
    subscription_id: Optional[int] = None,
    allow_negative: bool = False,
    commit: bool = True,
) -> Transaction:
    """Debit the wallet (raises when the balance is insufficient)."""
    if amount <= 0:
        raise ValidationError("Summa musbat bo'lishi kerak", code="invalid_amount")
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("Foydalanuvchi topilmadi")
    if not allow_negative and user.balance < amount:
        raise ValidationError(
            "Balans yetarli emas. Hisobni to'ldiring.",
            code="insufficient_balance",
            status_code=402,
            details={"balance": user.balance, "required": amount},
        )
    user.balance -= amount
    tx = Transaction(
        user_id=user_id,
        reference=reference or new_reference("TX"),
        type=type_,
        status=TransactionStatus.COMPLETED,
        amount=-amount,
        balance_after=user.balance,
        description=description or "Yechildi",
        subscription_id=subscription_id,
    )
    db.add(tx)
    if commit:
        await db.commit()
        await db.refresh(tx)
    return tx


async def add_bonus(db: AsyncSession, user: User, amount: int, reason: str = "bonus") -> None:
    if amount <= 0:
        return
    user.bonus_balance += amount
    db.add(
        Transaction(
            user_id=user.id,
            reference=new_reference("BN"),
            type=TransactionType.BONUS,
            status=TransactionStatus.COMPLETED,
            amount=amount,
            balance_after=user.bonus_balance,
            description=f"Bonus: {reason}",
        )
    )


async def convert_bonus(db: AsyncSession, user: User) -> int:
    """Move the bonus balance into the spendable balance."""
    amount = user.bonus_balance
    if amount <= 0:
        return 0
    user.bonus_balance = 0
    user.balance += amount
    db.add(
        Transaction(
            user_id=user.id,
            reference=new_reference("CV"),
            type=TransactionType.BONUS,
            status=TransactionStatus.COMPLETED,
            amount=amount,
            balance_after=user.balance,
            description="Bonus asosiy balansga o'tkazildi",
        )
    )
    await db.commit()
    return amount


async def list_transactions(db: AsyncSession, user_id: int, limit: int = 20, offset: int = 0):
    total = (
        await db.execute(select(func.count(Transaction.id)).where(Transaction.user_id == user_id))
    ).scalar() or 0
    stmt = (
        select(Transaction)
        .where(Transaction.user_id == user_id)
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return list(rows), int(total)


def format_money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


def validate_topup_amount(amount: int) -> None:
    minimum = settings_service.get_int("payment.min_topup", 5000)
    maximum = settings_service.get_int("payment.max_topup", 5_000_000)
    if amount < minimum:
        raise ValidationError(
            f"Minimal to'ldirish summasi {format_money(minimum)} so'm",
            code="amount_below_minimum",
            details={"min": minimum},
        )
    if amount > maximum:
        raise ValidationError(
            f"Maksimal to'ldirish summasi {format_money(maximum)} so'm",
            code="amount_above_maximum",
            details={"max": maximum},
        )
