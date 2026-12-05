import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership import MembershipAccessDeniedError, MembershipRefundNotAllowedError
from app.main import app
from tests.lifecycle_cases import lifecycle_service, reject_membership_status, seed_booking, seed_case
from tests.membership_cases import database_owner, headers_for, requires_database


pytestmark = requires_database


def test_refund_api_cancels_and_adds_payment_while_preserving_purchase():
    case = asyncio.run(seed_case(status="frozen", freeze=datetime.now(UTC) - timedelta(hours=1)))
    admin, owner = map(headers_for, (case.admin, case.buyer))
    path = f"/api/v1/memberships/{case.membership}/refund"
    with TestClient(app) as client:
        assert client.post(path, headers=owner, json={}).status_code == 403
        assert client.post(path, headers=admin, json={"amount": "1.00"}).status_code == 422
        assert client.post(f"/api/v1/memberships/{uuid4()}/refund", headers=admin).status_code == 404
        original = client.get(f"/api/v1/payments/{case.payment}", headers=owner).json()
        response = client.post(path, headers=admin)
        assert response.status_code == 200
        membership, refund = response.json()["membership"], response.json()["payment"]
        assert membership["status"] == "cancelled"
        assert refund["id"] != original["id"]
        assert refund["membership_id"] == original["membership_id"] == str(case.membership)
        assert refund["operation"] == "refund" and refund["status"] == "succeeded"
        assert refund["method"] == original["method"]
        assert refund["amount"] == original["amount"] == membership["purchased_price"]
        assert client.get(f"/api/v1/payments/{case.payment}", headers=owner).json() == original
        ledger = client.get("/api/v1/payments/me", headers=owner).json()
        assert ledger["total"] == 2
        assert {item["id"] for item in ledger["items"]} == {original["id"], refund["id"]}
        assert client.get("/api/v1/memberships/me/active", headers=owner).status_code == 404
        duplicate = client.post(path, headers=admin, json={})
        assert duplicate.status_code == 409 and duplicate.json()["detail"] == "Membership already refunded"


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", ["booked", "debited", "compensated", "missing_payment", "cancelled"])
async def test_refund_does_not_consider_bookings_or_debits_unused(refusal):
    now = datetime.now(UTC)
    case = await seed_case(
        payment=refusal != "missing_payment",
        status="cancelled" if refusal == "cancelled" else "active",
    )
    if refusal == "booked":
        await seed_booking(case, now + timedelta(days=1))
    if refusal in ("debited", "compensated"):
        booking = await seed_booking(case, now - timedelta(hours=2), status="attended")
        async with database_owner() as engine:
            async with engine.begin() as connection:
                debit = await connection.scalar(text(
                    "INSERT INTO public.membership_usage (membership_id, booking_id, delta, reason) "
                    "VALUES (:membership, :booking, -1, 'check_in') RETURNING id"
                ), {"membership": case.membership, "booking": booking})
                if refusal == "compensated":
                    await connection.execute(text(
                        "INSERT INTO public.membership_usage "
                        "(membership_id, booking_id, delta, reason, compensates_usage_id) "
                        "VALUES (:membership, :booking, 1, 'admin_correction', :debit)"
                    ), {"membership": case.membership, "booking": booking, "debit": debit})
        async with UnitOfWork(session_factory) as uow:
            assert await uow.memberships.has_visit_debit(case.membership)
    with pytest.raises(MembershipRefundNotAllowedError):
        await lifecycle_service().refund_membership(case.admin, case.membership)
    async with UnitOfWork(session_factory) as uow:
        assert await uow.payments.get_successful_refund(case.membership) is None


@pytest.mark.asyncio
async def test_database_rechecks_admin_and_refund_rolls_back_on_failed_status_update():
    case = await seed_case()
    with pytest.raises(MembershipAccessDeniedError):
        await lifecycle_service().refund_membership(case.buyer, case.membership)
    async with reject_membership_status(case.membership, "cancelled"):
        with pytest.raises(IntegrityError):
            await lifecycle_service().refund_membership(case.admin, case.membership)
    async with UnitOfWork(session_factory) as uow:
        assert (await uow.memberships.get_by_id(case.membership)).status == "active"
        assert await uow.payments.get_successful_refund(case.membership) is None
        assert (await uow.payments.get_successful_purchase(case.membership)).id == case.payment


@pytest.mark.asyncio
async def test_expired_unused_membership_can_be_refunded():
    case = await seed_case(expires_at=datetime.now(UTC) - timedelta(hours=1))
    refund = await lifecycle_service().refund_membership(case.admin, case.membership)
    assert refund.membership.status == "cancelled" and refund.payment.status == "succeeded"
