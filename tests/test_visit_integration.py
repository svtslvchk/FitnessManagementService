"""Visits B ↔ membership usage A end-to-end on dedicated *_test PostgreSQL.

Never run these with an ordinary database; the existing project's test
fixtures enforce TEST_DATABASE_URL and use role-limited fitness_app.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.main import app
from tests.lifecycle_cases import seed_booking, seed_case
from tests.membership_cases import headers_for, requires_database, seed_user

pytestmark = [requires_database, pytest.mark.asyncio]


async def test_check_in_changes_status_creates_visit_and_debits_once():
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC) - timedelta(minutes=5))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        url = f"/api/v1/visits/{booking_id}/check-in"
        first = await client.post(url, headers=headers_for(case.admin))
        assert first.status_code == 200, first.text
        assert first.json()["booking_id"] == str(booking_id)
        retry = await client.post(url, headers=headers_for(case.admin))
        assert retry.status_code == 200, retry.text
        assert retry.json() == first.json()
        by_client = await client.get(f"/api/v1/visits/{booking_id}", headers=headers_for(case.buyer))
        assert by_client.status_code == 200, by_client.text
    async with UnitOfWork(session_factory) as uow:
        booking = await uow.class_bookings.get_by_id(booking_id)
        member = await uow.memberships.get_by_id(case.membership)
        debit = await uow.membership_usage.get_debit_by_booking_id(booking_id)
        visit = await uow.visits.get_by_booking_id(booking_id)
        assert booking.status == "attended"
        assert member.visits_left == 0
        assert debit.reason == "check_in" and debit.delta == -1
        assert await uow.membership_usage.count_by_membership_id(case.membership) == 1
        assert visit is not None and visit.checked_in_by == case.admin


async def test_no_show_changes_status_and_debits_without_visit():
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC) - timedelta(hours=2))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        url = f"/api/v1/visits/{booking_id}/no-show"
        first = await client.post(url, headers=headers_for(case.admin))
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "no_show"
        retry = await client.post(url, headers=headers_for(case.admin))
        assert retry.status_code == 200, retry.text
        assert retry.json() == first.json()
        not_a_visit = await client.get(f"/api/v1/visits/{booking_id}", headers=headers_for(case.admin))
        assert not_a_visit.status_code == 404
    async with UnitOfWork(session_factory) as uow:
        booking = await uow.class_bookings.get_by_id(booking_id)
        member = await uow.memberships.get_by_id(case.membership)
        debit = await uow.membership_usage.get_debit_by_booking_id(booking_id)
        assert booking.status == "no_show" and member.visits_left == 0
        assert debit.reason == "no_show" and debit.delta == -1
        assert await uow.membership_usage.count_by_membership_id(case.membership) == 1
        assert await uow.visits.get_by_booking_id(booking_id) is None


async def test_no_show_too_early_rolls_back_without_debit():
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC) + timedelta(hours=1))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        rejected = await client.post(
            f"/api/v1/visits/{booking_id}/no-show", headers=headers_for(case.admin),
        )
        assert rejected.status_code == 409, rejected.text
    async with UnitOfWork(session_factory) as uow:
        assert (await uow.class_bookings.get_by_id(booking_id)).status == "booked"
        assert (await uow.memberships.get_by_id(case.membership)).visits_left == 1
        assert await uow.membership_usage.get_debit_by_booking_id(booking_id) is None


async def test_check_in_rejects_unassigned_trainer_without_mutation():
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC) - timedelta(minutes=5))
    other_trainer = await seed_user("trainer")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        denied = await client.post(
            f"/api/v1/visits/{booking_id}/check-in", headers=headers_for(other_trainer),
        )
        assert denied.status_code == 403, denied.text
    async with UnitOfWork(session_factory) as uow:
        assert (await uow.class_bookings.get_by_id(booking_id)).status == "booked"
        assert (await uow.memberships.get_by_id(case.membership)).visits_left == 1
        assert await uow.visits.get_by_booking_id(booking_id) is None


async def test_repeated_outcome_conflict_does_not_create_new_ledger_row():
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC) - timedelta(hours=2))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        marked = await client.post(
            f"/api/v1/visits/{booking_id}/no-show", headers=headers_for(case.admin),
        )
        assert marked.status_code == 200, marked.text
        conflicting = await client.post(
            f"/api/v1/visits/{booking_id}/check-in", headers=headers_for(case.admin),
        )
        assert conflicting.status_code == 409, conflicting.text
    async with UnitOfWork(session_factory) as uow:
        assert await uow.membership_usage.count_by_membership_id(case.membership) == 1
        assert (await uow.memberships.get_by_id(case.membership)).visits_left == 0
        assert (await uow.class_bookings.get_by_id(booking_id)).status == "no_show"
