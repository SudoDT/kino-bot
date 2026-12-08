"""Authentication, account creation, Telegram linking and token issuing."""
from __future__ import annotations

import secrets
from typing import Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import ConflictError, ForbiddenError, UnauthorizedError, ValidationError
from app.core.security import (
    constant_compare,
    create_token,
    hash_password,
    password_problem,
    random_token,
    sha256,
    verify_password,
)
from app.db.base import utcnow
from app.models import Referral, ReferralReward, User, UserAccount
from app.services import settings_service

REFERRAL_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class RefreshReuseError(UnauthorizedError):
    """Raised when an already rotated refresh token is presented again."""

    code = "refresh_reuse"
    message = "Sessiya bekor qilindi. Qaytadan kiring."


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def generate_referral_code(length: int = 8) -> str:
    return "".join(secrets.choice(REFERRAL_ALPHABET) for _ in range(length))


async def get_user_by_email(db: AsyncSession, email: str) -> Optional[User]:
    stmt = select(User).where(func.lower(User.email) == normalize_email(email))
    return (await db.execute(stmt)).scalars().first()


async def get_user_by_id(db: AsyncSession, user_id: int) -> Optional[User]:
    return await db.get(User, user_id)


async def get_user_by_telegram_id(db: AsyncSession, telegram_id: int) -> Optional[User]:
    stmt = select(User).where(User.telegram_id == telegram_id)
    return (await db.execute(stmt)).scalars().first()


async def _unique_referral_code(db: AsyncSession) -> str:
    for _ in range(20):
        code = generate_referral_code()
        exists = (await db.execute(select(User.id).where(User.referral_code == code))).first()
        if not exists:
            return code
    return generate_referral_code(10)


async def link_account(
    db: AsyncSession, user: User, provider: str, account_id: str, meta: Optional[str] = None
) -> None:
    stmt = select(UserAccount).where(
        UserAccount.provider == provider, UserAccount.provider_account_id == str(account_id)
    )
    existing = (await db.execute(stmt)).scalars().first()
    if existing is None:
        db.add(
            UserAccount(
                user_id=user.id,
                provider=provider,
                provider_account_id=str(account_id),
                is_primary=provider == "email",
                meta=meta,
            )
        )
    elif existing.user_id != user.id:
        raise ConflictError("Bu akkaunt boshqa foydalanuvchiga bog'langan", code="account_already_linked")


async def apply_referral(db: AsyncSession, new_user: User, referral_code: Optional[str]) -> Optional[Referral]:
    """Register the referral and credit the referrer once (duplicate-safe)."""
    if not referral_code or not settings_service.get_bool("referral.enabled", True):
        return None
    code = referral_code.strip().upper()
    referrer = (await db.execute(select(User).where(User.referral_code == code))).scalars().first()
    if referrer is None or referrer.id == new_user.id:
        return None

    existing = (
        (await db.execute(select(Referral).where(Referral.referred_user_id == new_user.id))).scalars().first()
    )
    if existing:
        return existing

    referral = Referral(referrer_id=referrer.id, referred_user_id=new_user.id, source="link")
    db.add(referral)
    new_user.referred_by_id = referrer.id
    await db.flush()

    if settings_service.get_bool("referral.reward_on_signup", True):
        amount = settings_service.get_int("referral.reward_amount", 5000)
        if amount > 0:
            referrer.bonus_balance += amount
            referral.is_rewarded = True
            db.add(
                ReferralReward(
                    referral_id=referral.id,
                    user_id=referrer.id,
                    amount=amount,
                    reason="signup",
                    created_at=utcnow(),
                )
            )
    return referral


def issue_tokens(user: User, session_key: str) -> Tuple[str, str]:
    access = create_token(user.id, token_type="access", extra={"sid": session_key})
    refresh = create_token(user.id, token_type="refresh", extra={"sid": session_key})
    return access, refresh


def hash_refresh(token: str) -> str:
    return sha256(token)


async def rotate_refresh_token(
    db: AsyncSession,
    session,
    presented_token: str,
    *,
    commit: bool = True,
):
    """Rotate a refresh token and detect replay of an already-rotated token.

    A session stores the hash of the *current* refresh token. Presenting anything
    else means either token theft or a replay of a rotated token, so the whole
    session is revoked. This also covers the case where the hash was cleared.
    """
    presented_hash = sha256(presented_token)

    current_hash = session.refresh_token_hash
    previous_hash = session.refresh_token_prev_hash

    if not current_hash:
        # No live refresh token (already rotated / revoked) -> treat as replay.
        await _revoke_for_reuse(db, session, commit=commit)
        raise RefreshReuseError()

    if not constant_compare(current_hash, presented_hash):
        # Explicitly recognise the previous (already rotated) token as replay.
        is_replay = bool(previous_hash) and constant_compare(previous_hash, presented_hash)
        await _revoke_for_reuse(db, session, commit=commit, replay=is_replay)
        raise RefreshReuseError()

    new_token = random_token(32)
    session.refresh_token_prev_hash = presented_hash
    session.refresh_token_hash = sha256(new_token)
    session.refresh_rotated_at = utcnow()
    if commit:
        await db.commit()
    return session, new_token


async def _revoke_for_reuse(db: AsyncSession, session, *, commit: bool, replay: bool = True) -> None:
    session.refresh_reuse_detected = True
    session.is_active = False
    session.refresh_token_hash = None
    session.refresh_token_prev_hash = None
    session.revoked_at = utcnow()
    session.revoked_reason = "refresh_reuse" if replay else "invalid_refresh_token"
    if commit:
        await db.commit()



async def create_user(
    db: AsyncSession,
    *,
    email: Optional[str] = None,
    password: Optional[str] = None,
    full_name: Optional[str] = None,
    phone: Optional[str] = None,
    language: str = "uz",
    telegram_id: Optional[int] = None,
    telegram_username: Optional[str] = None,
    referral_code: Optional[str] = None,
    is_verified: bool = False,
) -> User:
    if not email and not telegram_id:
        raise ValidationError("Email yoki Telegram ID kerak", code="identity_required")

    if email:
        email = normalize_email(email)
        if await get_user_by_email(db, email):
            raise ConflictError("Bu email allaqachon ro'yxatdan o'tgan", code="email_taken")
    if telegram_id and await get_user_by_telegram_id(db, telegram_id):
        raise ConflictError("Bu Telegram akkaunt allaqachon bog'langan", code="telegram_taken")

    if password:
        problem = password_problem(password)
        if problem:
            raise ValidationError(
                "Parol kamida 8 belgidan iborat bo'lib, harf va raqam aralash bo'lishi kerak",
                code=problem,
            )

    user = User(
        email=email,
        password_hash=hash_password(password) if password else None,
        full_name=full_name,
        phone=phone,
        language=language if language in settings.SUPPORTED_LANGUAGES else "uz",
        telegram_id=telegram_id,
        telegram_username=telegram_username,
        telegram_linked_at=utcnow() if telegram_id else None,
        email_verified=is_verified,
        referral_code=await _unique_referral_code(db),
        balance=0,
        bonus_balance=0,
    )
    db.add(user)
    await db.flush()

    if email:
        await link_account(db, user, "email", email)
    if telegram_id:
        await link_account(db, user, "telegram", str(telegram_id))

    await apply_referral(db, user, referral_code)
    await db.commit()
    await db.refresh(user)
    return user


async def authenticate(db: AsyncSession, email: str, password: str) -> User:
    user = await get_user_by_email(db, email)
    if user is None or not user.password_hash or not verify_password(password, user.password_hash):
        raise UnauthorizedError("Email yoki parol xato", code="invalid_credentials")
    if user.is_banned:
        raise ForbiddenError(user.ban_reason or "Akkaunt bloklangan", code="user_banned")
    return user


async def change_password(db: AsyncSession, user: User, old_password: str, new_password: str) -> None:
    if user.password_hash and not verify_password(old_password, user.password_hash):
        raise UnauthorizedError("Eski parol xato", code="invalid_old_password")
    problem = password_problem(new_password)
    if problem:
        raise ValidationError("Yangi parol talabga javob bermaydi", code=problem)
    user.password_hash = hash_password(new_password)
    await db.commit()
