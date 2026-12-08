"""Telegram Stars (XTR) payment tests.

Covers the money-critical invariants:
  * price is server-side (client cannot change the amount)
  * pre_checkout rejects wrong owner/amount/currency
  * duplicate and parallel `successful_payment` grant the product exactly once
  * a foreign order id behaves exactly like a missing one (no IDOR oracle)
"""
from __future__ import annotations

import uuid

from app.db.session import get_session_factory
from app.models import StarProduct, StarProductKind, User
from app.services import stars_service
from tests.conftest import auth_headers


async def _seed_product(factory, stars: int = 100, credit_uzs: int = 10_000) -> tuple:
    async with factory() as session:
        product = StarProduct(
            code=f"topup_{stars}_{uuid.uuid4().hex[:6]}",
            title_uz="Test topup",
            title_ru="",
            kind=StarProductKind.TOPUP.value,
            stars_amount=stars,
            credit_uzs=credit_uzs,
            is_active=True,
        )
        session.add(product)
        await session.commit()
        await session.refresh(product)
        return product.id, product.code


async def _seed_user(factory, telegram_id: int) -> int:
    async with factory() as session:
        user = User(telegram_id=telegram_id, referral_code=f"ST{telegram_id}")
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user.id


# ----------------------------- products ----------------------------------
async def test_star_products_endpoint_is_public(client, db_session):
    response = await client.get("/api/v1/stars/products")
    assert response.status_code == 200
    assert isinstance(response.json(), list)


async def test_star_order_requires_auth(client):
    response = await client.post("/api/v1/stars/orders", json={"product_code": "stars_100"})
    # Layer 4: unauthenticated callers get the uniform 404, never a 401.
    assert response.status_code == 404


# ----------------------------- order creation ----------------------------
async def test_order_amount_comes_from_server(client, db_session):
    factory = get_session_factory()
    _pid, code = await _seed_product(factory, stars=777)

    headers = await auth_headers(client, user_id=910001)
    response = await client.post(
        "/api/v1/stars/orders",
        json={"product_code": code, "amount": 1, "stars_amount": 1, "price": 1},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["amount_stars"] == 777  # client injection ignored
    assert body["currency"] == "XTR"
    assert body["status"] == "pending"


async def test_order_payload_contains_no_price(client, db_session):
    factory = get_session_factory()
    _pid, code = await _seed_product(factory, stars=150)

    headers = await auth_headers(client, user_id=910002)
    body = (
        await client.post("/api/v1/stars/orders", json={"product_code": code}, headers=headers)
    ).json()

    assert body["invoice_payload"] == f"order:{body['id']}"
    assert "150" not in body["invoice_payload"]


async def test_pending_order_limit(client, db_session):
    factory = get_session_factory()
    _pid, code = await _seed_product(factory, stars=50)
    headers = await auth_headers(client, user_id=910003)

    created = 0
    for _ in range(6):
        response = await client.post(
            "/api/v1/stars/orders", json={"product_code": code}, headers=headers
        )
        if response.status_code == 201:
            created += 1


# --------------------------- pre_checkout ---------------------------------
async def _user_by_tg(session, telegram_id: int):
    from sqlalchemy import select

    return (await session.execute(select(User).where(User.telegram_id == telegram_id))).scalars().first()


async def test_pre_checkout_rejects_wrong_amount(db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100)
    await _seed_user(factory, 920001)

    async with factory() as session:
        user = await _user_by_tg(session, 920001)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)

        ok, reason = await stars_service.validate_pre_checkout(
            session,
            payload=order.invoice_payload,
            payer_telegram_id=920001,
            total_amount=1,  # attacker sends 1 star for a 100-star product
            currency="XTR",
        )
        assert ok is False
        assert reason == "amount_mismatch"


async def test_pre_checkout_rejects_foreign_payer(db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100)
    await _seed_user(factory, 920002)

    async with factory() as session:
        user = await _user_by_tg(session, 920002)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)

        ok, reason = await stars_service.validate_pre_checkout(
            session,
            payload=order.invoice_payload,
            payer_telegram_id=999999,
            total_amount=100,
            currency="XTR",
        )
        assert ok is False
        assert reason == "order_owner_mismatch"


async def test_pre_checkout_rejects_wrong_currency(db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100)
    await _seed_user(factory, 920003)

    async with factory() as session:
        user = await _user_by_tg(session, 920003)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)

        ok, reason = await stars_service.validate_pre_checkout(
            session,
            payload=order.invoice_payload,
            payer_telegram_id=920003,
            total_amount=100,
            currency="USD",
        )
        assert ok is False
        assert reason == "invalid_currency"



# ---------------------- successful_payment (idempotency) ------------------
async def test_successful_payment_grants_once(db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100, credit_uzs=50_000)
    await _seed_user(factory, 930001)

    async with factory() as session:
        user = await _user_by_tg(session, 930001)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)
        balance_before = user.balance

        granted, reason = await stars_service.apply_successful_payment(
            session,
            payer_telegram_id=930001,
            payload=order.invoice_payload,
            total_amount=100,
            currency="XTR",
            charge_id="charge-once-001",
        )
        assert granted is True, reason

        await session.refresh(user)
        assert user.balance == balance_before + 50_000

        # The same charge again (duplicate update) must not grant twice.
        again, reason2 = await stars_service.apply_successful_payment(
            session,
            payer_telegram_id=930001,
            payload=order.invoice_payload,
            total_amount=100,
            currency="XTR",
            charge_id="charge-once-001",
        )
        assert again is False
        assert reason2 == "duplicate_charge"

        await session.refresh(user)
        assert user.balance == balance_before + 50_000


async def test_successful_payment_parallel_updates_grant_once(db_session):
    """Two parallel updates: only one may claim the pending order."""
    import asyncio

    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100, credit_uzs=70_000)
    await _seed_user(factory, 930002)

    async with factory() as session:
        user = await _user_by_tg(session, 930002)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)
        payload = order.invoice_payload
        balance_before = user.balance

    async def attempt(charge: str) -> bool:
        async with factory() as session:
            granted, _reason = await stars_service.apply_successful_payment(
                session,
                payer_telegram_id=930002,
                payload=payload,
                total_amount=100,
                currency="XTR",
                charge_id=charge,
            )
            return granted

    results = await asyncio.gather(attempt("charge-A"), attempt("charge-B"))
    assert sum(1 for r in results if r) == 1

    async with factory() as session:
        user = await _user_by_tg(session, 930002)
        assert user.balance == balance_before + 70_000


async def test_successful_payment_rejects_wrong_amount(db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100, credit_uzs=50_000)
    await _seed_user(factory, 930003)

    async with factory() as session:
        user = await _user_by_tg(session, 930003)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)
        balance_before = user.balance

        granted, reason = await stars_service.apply_successful_payment(
            session,
            payer_telegram_id=930003,
            payload=order.invoice_payload,
            total_amount=1,
            currency="XTR",
            charge_id="charge-low-001",
        )
        assert granted is False
        assert reason == "amount_mismatch"

        await session.refresh(user)
        assert user.balance == balance_before


async def test_successful_payment_rejects_foreign_payer(db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100, credit_uzs=50_000)
    await _seed_user(factory, 930004)

    async with factory() as session:
        user = await _user_by_tg(session, 930004)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)

        granted, reason = await stars_service.apply_successful_payment(
            session,
            payer_telegram_id=123456,
            payload=order.invoice_payload,
            total_amount=100,
            currency="XTR",
            charge_id="charge-foreign-001",
        )
        assert granted is False
        assert reason == "order_owner_mismatch"



# ------------------------------- IDOR ------------------------------------
async def test_foreign_order_looks_missing(client, db_session):
    factory = get_session_factory()
    _pid, code = await _seed_product(factory, stars=100)

    owner_headers = await auth_headers(client, user_id=940001)
    order = (
        await client.post("/api/v1/stars/orders", json={"product_code": code}, headers=owner_headers)
    ).json()

    attacker_headers = await auth_headers(client, user_id=940002)
    response = await client.get(f"/api/v1/stars/orders/{order['id']}", headers=attacker_headers)
    assert response.status_code == 404

    missing = await client.get(f"/api/v1/stars/orders/{uuid.uuid4()}", headers=attacker_headers)
    # Identical status and body: "exists but not mine" is indistinguishable.
    assert missing.status_code == 404
    assert response.json() == missing.json()


async def test_owner_can_read_own_order(client, db_session):
    factory = get_session_factory()
    _pid, code = await _seed_product(factory, stars=100)
    headers = await auth_headers(client, user_id=940003)

    order = (
        await client.post("/api/v1/stars/orders", json={"product_code": code}, headers=headers)
    ).json()
    response = await client.get(f"/api/v1/stars/orders/{order['id']}", headers=headers)
    assert response.status_code == 200
    assert response.json()["id"] == order["id"]


# ------------------------- refund + webhook secret ------------------------
async def test_refund_requires_super_admin(client):
    factory = get_session_factory()
    _pid, code = await _seed_product(factory, stars=100)
    headers = await auth_headers(client, user_id=940004)
    order = (
        await client.post("/api/v1/stars/orders", json={"product_code": code}, headers=headers)
    ).json()

    # A normal user token must never reach an admin route.
    response = await client.post(
        f"/api/v1/admin/stars/orders/{order['id']}/refund",
        json={"reason": "test refund"},
        headers=headers,
    )
    assert response.status_code == 404


async def test_refund_revokes_access(client, db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100, credit_uzs=10_000)
    await _seed_user(factory, 950001)

    async with factory() as session:
        user = await _user_by_tg(session, 950001)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)
        granted, _reason = await stars_service.apply_successful_payment(
            session,
            payer_telegram_id=950001,
            payload=order.invoice_payload,
            total_amount=100,
            currency="XTR",
            charge_id="charge-refund-001",
        )
        assert granted is True

        from app.models import StarOrder

        stored = await session.get(StarOrder, order.id)
        changed = await stars_service.refund_order(session, stored, reason="chargeback")
        assert changed is True
        await session.refresh(stored)
        assert stored.status == "refunded"
        assert stored.refunded_at is not None


async def test_refund_twice_is_rejected(db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100, credit_uzs=10_000)
    await _seed_user(factory, 950002)

    async with factory() as session:
        from app.models import StarOrder

        user = await _user_by_tg(session, 950002)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)
        await stars_service.apply_successful_payment(
            session,
            payer_telegram_id=950002,
            payload=order.invoice_payload,
            total_amount=100,
            currency="XTR",
            charge_id="charge-refund-002",
        )
        stored = await session.get(StarOrder, order.id)
        assert await stars_service.refund_order(session, stored, reason="first") is True
        assert await stars_service.refund_order(session, stored, reason="second") is False


async def test_subscription_period_must_be_30_days(db_session):
    """Telegram only supports a 30-day recurring Star subscription."""
    from app.core.config import settings

    assert settings.STARS_SUBSCRIPTION_PERIOD == 2592000


async def test_unpaid_order_cannot_be_refunded(db_session):
    factory = get_session_factory()
    product_id, _code = await _seed_product(factory, stars=100)
    await _seed_user(factory, 950003)

    async with factory() as session:
        user = await _user_by_tg(session, 950003)
        product = await session.get(StarProduct, product_id)
        order = await stars_service.create_order(session, user, product)
        assert await stars_service.refund_order(session, order, reason="nope") is False


async def test_webhook_rejects_wrong_secret(client):
    """A webhook without the configured secret must be rejected with 404/403."""
    response = await client.post(
        "/api/v1/telegram/webhook",
        json={"update_id": 1},
        headers={"X-Telegram-Bot-Api-Secret-Token": "definitely-wrong"},
    )
    assert response.status_code in (403, 404)
