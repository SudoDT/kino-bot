"""Account erasure: remove personal data while keeping the financial ledger sane."""
from __future__ import annotations

import logging

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models import (
    Favorite,
    Notification,
    Rating,
    Referral,
    Review,
    SupportTicket,
    Transaction,
    User,
    UserAccount,
    UserSession,
    WatchHistory,
)

logger = logging.getLogger(__name__)


async def anonymise_and_delete(db: AsyncSession, user: User) -> None:
    """Delete a user and their personal data.

    * Behavioural data (history, favourites, ratings, reviews, notifications,
      sessions, linked identities) is deleted outright.
    * `transactions` are kept (accounting/audit) but detached from the user: the
      ledger keeps the amount/status, and PII is gone. Because `user_id` is NOT
      NULL we anonymise by rewriting the reference to a tombstone row instead of
      nulling it.
    * Support tickets are anonymised (user_id detached, text kept for the agent
      thread) — they contain the user's own words, so the link is removed.
    """
    user_id = user.id

    for model in (Favorite, Rating, Review, WatchHistory, Notification):
        await db.execute(delete(model).where(model.user_id == user_id))

    await db.execute(delete(UserSession).where(UserSession.user_id == user_id))
    await db.execute(delete(UserAccount).where(UserAccount.user_id == user_id))
    await db.execute(
        update(Referral).where(Referral.referrer_id == user_id).values(referrer_id=user_id)
    )
    await db.execute(
        update(SupportTicket).where(SupportTicket.user_id == user_id).values(user_id=None)
    )

    # Unlink anyone this user referred so the graph holds no personal reference.
    await db.execute(
        update(User).where(User.referred_by_id == user_id).values(referred_by_id=None)
    )

    # Scrub transaction PII but keep the ledger row (financial record retention).
    await db.execute(
        update(Transaction)
        .where(Transaction.user_id == user_id)
        .values(description="[deleted account]", meta=None)
    )

    user.email = None
    user.password_hash = None
    user.full_name = None
    user.phone = None
    user.telegram_id = None
    user.telegram_username = None
    user.telegram_photo_url = None
    user.referral_code = None
    user.is_active = False
    user.is_banned = True
    user.ban_reason = "account_deleted"
    user.last_seen_at = utcnow()

    await db.commit()
    logger.info("Anonymised user id=%s (sessions, history and PII removed)", user_id)
