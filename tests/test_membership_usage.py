import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership import MembershipAccessDeniedError, MembershipNotFoundError
from app.exceptions.membership_usage import (
    InsufficientVisitsError,
    MembershipReactivationConflictError,
    MembershipVisitBalanceIntegrityError,
    VisitAlreadyCompensatedError,
    VisitWriteOffNotAllowedError,
)
from app.models import Visit
from app.services.membership_usage_service import MembershipUsageService
from tests.lifecycle_cases import seed_booking, seed_case
from tests.membership_cases import database_owner, requires_database, seed_membership


pytestmark = [requires_database, pytest.mark.asyncio]


@asynccontextmanager
async def owner_uow():
    async with database_owner() as engine:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with UnitOfWork(factory) as uow:
            yield uow


async def test_usage_balance_counts_only_booked_and_requires_membership():
    case = await seed_case()
    now = datetime.now(UTC)
    await seed_booking(case, now + timedelta(hours=2))
    await seed_booking(case, now - timedelta(hours=2), status="no_show")
    await seed_booking(await seed_case(), now + timedelta(hours=2))
    async with UnitOfWork(session_factory) as uow:
        assert uow.membership_usage.session is uow.memberships.session is uow.session
        assert await uow.membership_usage.count_booked(case.membership) == 1
        usage = MembershipUsageService(uow)
        assert (await usage.get_balance(case.membership)).model_dump() == {
            "visits_left": 12, "reserved_visits": 1, "available_visits": 11,
        }
        assert await usage.get_available_visits(case.membership) == 11
        assert await usage.get_usage_history(case.membership) == []
        with pytest.raises(MembershipNotFoundError):
            await usage.get_balance(uuid4())
    assert uow.membership_usage is None


async def test_usage_balance_rejects_reservations_greater_than_the_remaining_balance():
    case = await seed_case(remaining=1, visit_limit=1)
    now = datetime.now(UTC)
    await seed_booking(case, now + timedelta(hours=1))
    await seed_booking(case, now + timedelta(hours=2))
    async with UnitOfWork(session_factory) as uow:
        usage = MembershipUsageService(uow)
        with pytest.raises(MembershipVisitBalanceIntegrityError) as error:
            await usage.get_balance(case.membership)
        assert error.value.membership_id == case.membership
        assert error.value.visits_left == 1 and error.value.reserved_visits == 2
        with pytest.raises(MembershipVisitBalanceIntegrityError):
            await usage.get_available_visits(case.membership)


async def test_check_in_and_debit_roll_back_with_supplied_uow():
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC))
    with pytest.raises(VisitWriteOffNotAllowedError):
        async with owner_uow() as uow:
            await MembershipUsageService(uow).write_off_visit(booking_id)
    async with owner_uow() as uow:
        usage = MembershipUsageService(uow)
        assert (await usage.get_balance(case.membership)).model_dump() == {
            "visits_left": 1, "reserved_visits": 1, "available_visits": 0,
        }
        _, session_id, _ = await uow.membership_usage.get_booking_references(booking_id)
        await uow.users.get_by_id_for_update(case.buyer)
        assert await uow.membership_usage.lock_class_session(session_id)
        await uow.memberships.get_by_id_for_update(case.membership)
        booking = await uow.membership_usage.get_booking_for_update(booking_id)
        booking.status = "attended"
        uow.session.add(Visit(booking_id=booking_id, checked_in_by=case.admin))
        await uow.session.flush()
        debit = await usage.write_off_visit(booking_id)
        assert debit.reason == "check_in" and debit.delta == -1
        assert (await usage.get_balance(case.membership)).model_dump() == {
            "visits_left": 0, "reserved_visits": 0, "available_visits": 0,
        }
        assert (await uow.memberships.get_by_id(case.membership)).status == "exhausted"
        assert (await usage.write_off_visit(booking_id)).id == debit.id
        async with UnitOfWork(session_factory) as observer:
            assert (await MembershipUsageService(observer).get_balance(case.membership)).visits_left == 1
            assert await observer.membership_usage.get_by_id(debit.id) is None
    async with owner_uow() as uow:
        assert await uow.membership_usage.get_by_id(debit.id) is None
        assert not await uow.membership_usage.has_visit(booking_id)
        booking = await uow.membership_usage.get_booking_for_update(booking_id)
        assert booking.status == "booked"
        membership = await uow.memberships.get_by_id(case.membership)
        assert membership.visits_left == 1 and membership.status == "active"


async def test_expired_membership_can_settle_its_last_booking_from_the_valid_period():
    now = datetime.now(UTC)
    starts_at = now - timedelta(days=1, hours=1)
    case = await seed_case(
        remaining=1, visit_limit=1, status="expired",
        starts_at=starts_at, expires_at=now - timedelta(days=1),
    )
    booking_id = await seed_booking(case, starts_at)
    async with owner_uow() as uow:
        usage = MembershipUsageService(uow)
        assert await usage.get_available_visits(case.membership) == 0
        _, session_id, _ = await uow.membership_usage.get_booking_references(booking_id)
        await uow.users.get_by_id_for_update(case.buyer)
        await uow.membership_usage.lock_class_session(session_id)
        await uow.memberships.get_by_id_for_update(case.membership)
        booking = await uow.membership_usage.get_booking_for_update(booking_id)
        booking.status = "no_show"
        await uow.session.flush()
        debit = await usage.write_off_visit(booking_id)
        assert debit.reason == "no_show" and debit.delta == -1
        await uow.commit()

    async with owner_uow() as uow:
        usage = MembershipUsageService(uow)
        assert await usage.write_off_visit(booking_id) == debit
        membership = await uow.memberships.get_by_id(case.membership)
        assert membership.visits_left == 0 and membership.status == "expired"
        assert await usage.get_usage_history(case.membership) == [debit]

        booking = await uow.membership_usage.get_booking_for_update(booking_id)
        booking.status = "attended"
        uow.session.add(Visit(booking_id=booking_id, checked_in_by=case.admin, checked_in_at=starts_at))
        await uow.session.flush()
        with pytest.raises(VisitWriteOffNotAllowedError):
            await usage.write_off_visit(booking_id)
        assert await usage.get_usage_history(case.membership) == [debit]


@pytest.mark.parametrize("condition", [
    "before_period", "at_expiry", "during_freeze", "cancelled_membership",
    "cancelled_session", "early_no_show", "early_check_in",
])
async def test_write_off_rejects_invalid_lifecycle_or_session_time(condition):
    now = datetime.now(UTC)
    starts_at = now + timedelta(hours=1) if condition == "early_no_show" else now - timedelta(hours=2)
    properties = {
        "before_period": {"starts_at": starts_at + timedelta(microseconds=1)},
        "at_expiry": {"expires_at": starts_at},
        "during_freeze": {"freeze": starts_at, "status": "frozen"},
        "cancelled_membership": {"status": "cancelled"},
    }
    case = await seed_case(**properties.get(condition, {}))
    status = "attended" if condition == "early_check_in" else "no_show"
    booking_id = await seed_booking(case, starts_at, status=status)
    async with owner_uow() as uow:
        if condition == "cancelled_session":
            _, session_id, _ = await uow.membership_usage.get_booking_references(booking_id)
            await uow.session.execute(text(
                "UPDATE public.class_sessions SET status = 'cancelled' WHERE id = :id"
            ), {"id": session_id})
        if condition == "early_check_in":
            uow.session.add(Visit(
                booking_id=booking_id, checked_in_by=case.admin,
                checked_in_at=starts_at - timedelta(minutes=16),
            ))
            await uow.session.flush()
        with pytest.raises(VisitWriteOffNotAllowedError):
            await MembershipUsageService(uow).write_off_visit(booking_id)
        assert await uow.membership_usage.get_debit_by_booking_id(booking_id) is None
        assert (await uow.memberships.get_by_id(case.membership)).visits_left == 12


async def test_no_show_respects_reserved_visits_then_compensation_restores_balance():
    case = await seed_case(remaining=1)
    past = datetime.now(UTC) - timedelta(hours=2)
    booking_id = await seed_booking(case, past, status="no_show")
    reserved_id = await seed_booking(case, past + timedelta(days=1))
    async with owner_uow() as uow:
        usage = MembershipUsageService(uow)
        with pytest.raises(InsufficientVisitsError):
            await usage.write_off_visit(booking_id)
        assert await uow.membership_usage.get_debit_by_booking_id(booking_id) is None

    async with owner_uow() as uow:
        await uow.session.execute(text(
            "UPDATE public.class_bookings SET status = 'cancelled', "
            "cancelled_at = clock_timestamp() WHERE id = :id"
        ), {"id": reserved_id})
        await uow.commit()
    async with owner_uow() as uow:
        debit = await MembershipUsageService(uow).write_off_visit(booking_id)
        assert debit.reason == "no_show"
        assert (await uow.memberships.get_by_id(case.membership)).status == "exhausted"
        await uow.commit()
    with pytest.raises(MembershipAccessDeniedError):
        async with owner_uow() as uow:
            await MembershipUsageService(uow).compensate_visit(debit.id, case.buyer)
    async with owner_uow() as uow:
        usage = MembershipUsageService(uow)
        credit = await usage.compensate_visit(debit.id, case.admin)
        assert credit.delta == 1 and credit.compensates_usage_id == debit.id
        assert credit.membership_id == debit.membership_id and credit.booking_id == debit.booking_id
        await uow.commit()
    async with owner_uow() as uow:
        usage = MembershipUsageService(uow)
        with pytest.raises(VisitAlreadyCompensatedError):
            await usage.compensate_visit(debit.id, case.admin)
        assert (await usage.get_balance(case.membership)).visits_left == 1
        assert (await uow.memberships.get_by_id(case.membership)).status == "active"
        assert (await uow.membership_usage.get_compensation_by_debit_id(debit.id)).id == credit.id
        assert await usage.get_usage_history(case.membership, limit=1) == [credit]
        assert await usage.get_usage_history(case.membership, limit=1, offset=1) == [debit]


async def test_compensation_cannot_reactivate_a_second_live_membership():
    case = await seed_case(remaining=1)
    booking_id = await seed_booking(case, datetime.now(UTC) - timedelta(hours=2), status="no_show")
    async with owner_uow() as uow:
        debit = await MembershipUsageService(uow).write_off_visit(booking_id)
        await uow.commit()
    other, _ = await seed_membership(case.buyer, case.plan)
    with pytest.raises(MembershipReactivationConflictError):
        async with owner_uow() as uow:
            await MembershipUsageService(uow).compensate_visit(debit.id, case.admin)
    async with UnitOfWork(session_factory) as uow:
        original = await uow.memberships.get_by_id(case.membership)
        assert original.status == "exhausted" and original.visits_left == 0
        assert (await uow.memberships.get_by_id(other)).status == "active"
        assert await uow.membership_usage.get_compensation_by_debit_id(debit.id) is None


async def test_concurrent_write_off_is_idempotent():
    case = await seed_case()
    booking_id = await seed_booking(case, datetime.now(UTC) - timedelta(hours=2), status="no_show")
    barrier = asyncio.Barrier(2)
    pids = set()

    async def write_off():
        async with owner_uow() as uow:
            pids.add(await uow.session.scalar(text("SELECT pg_backend_pid()")))
            await barrier.wait()
            usage = await MembershipUsageService(uow).write_off_visit(booking_id)
            await uow.commit()
            return usage.id

    first, second = await asyncio.wait_for(asyncio.gather(write_off(), write_off()), timeout=10)
    assert len(pids) == 2 and first == second
    async with UnitOfWork(session_factory) as uow:
        usage = MembershipUsageService(uow)
        assert len(await usage.get_usage_history(case.membership)) == 1
        assert (await usage.get_balance(case.membership)).visits_left == 11
