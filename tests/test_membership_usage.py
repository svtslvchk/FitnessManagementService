import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership import MembershipAccessDeniedError, MembershipNotFoundError
from app.exceptions.membership_usage import (
    InsufficientVisitsError,
    MembershipReactivationConflictError,
    MembershipVisitBalanceIntegrityError,
    VisitWriteOffNotAllowedError,
)
from app.main import app
from app.models import Visit
from app.repositories.membership_usage_repository import MembershipUsageRepository
from app.schemas.membership_usage import MembershipUsageReadSchema
from app.services.membership_usage_service import MembershipUsageService
from tests.lifecycle_cases import seed_booking, seed_case
from tests.membership_cases import database_owner, headers_for, requires_database, seed_membership, seed_user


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
    async with UnitOfWork(session_factory) as uow:
        assert uow.membership_usage.session is uow.memberships.session is uow.session
        usage = MembershipUsageService(uow)
        assert (await usage.get_balance(case.membership)).model_dump() == {
            "visits_left": 12, "reserved_visits": 0, "available_visits": 12,
        }
        assert await usage.get_usage_history(case.membership) == []
        with pytest.raises(MembershipNotFoundError):
            await usage.get_balance(uuid4())
    assert uow.membership_usage is None

    await seed_booking(case, now + timedelta(hours=2))
    await seed_booking(case, now + timedelta(hours=3))
    for hours_ago, status in enumerate(("attended", "no_show", "cancelled", "cancelled_by_club"), start=1):
        await seed_booking(case, now - timedelta(hours=hours_ago), status=status)
    await seed_booking(await seed_case(), now + timedelta(hours=2))
    async with UnitOfWork(session_factory) as uow:
        usage = MembershipUsageService(uow)
        assert await uow.membership_usage.count_booked(case.membership) == 2
        assert (await usage.get_balance(case.membership)).model_dump() == {
            "visits_left": 12, "reserved_visits": 2, "available_visits": 10,
        }
        assert await usage.get_available_visits(case.membership) == 10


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
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/memberships/{case.membership}/balance", headers=headers_for(case.buyer),
        )
        assert response.status_code == 500
        assert response.json() == {"detail": "Membership usage data integrity violation"}


async def test_check_in_and_debit_roll_back_with_supplied_uow():
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC))
    with pytest.raises(VisitWriteOffNotAllowedError):
        async with UnitOfWork(session_factory) as uow:
            await MembershipUsageService(uow).write_off_visit(booking_id)
    with pytest.raises(RuntimeError, match="Booking workflow failed after write-off"):
        async with UnitOfWork(session_factory) as uow:
            usage = MembershipUsageService(uow)
            assert (await usage.get_balance(case.membership)).model_dump() == {
                "visits_left": 1, "reserved_visits": 1, "available_visits": 0,
            }
            booking = await uow.class_bookings.get_by_id(booking_id)
            assert booking.status == "booked"
            debit = await usage.register_check_in(booking_id, case.admin)
            assert booking.status == "attended"
            assert debit.reason == "check_in" and debit.delta == -1
            assert (await usage.get_balance(case.membership)).model_dump() == {
                "visits_left": 0, "reserved_visits": 0, "available_visits": 0,
            }
            assert (await uow.memberships.get_by_id(case.membership)).status == "exhausted"
            assert await usage.register_check_in(booking_id, case.admin) == debit
            async with UnitOfWork(session_factory) as observer:
                assert (await observer.memberships.get_by_id(case.membership)).visits_left == 1
                assert await observer.membership_usage.get_by_id(debit.id) is None
            raise RuntimeError("Booking workflow failed after write-off")
    async with owner_uow() as uow:
        assert await uow.membership_usage.get_by_id(debit.id) is None
        assert not await uow.membership_usage.has_visit(booking_id)
        booking = await uow.membership_usage.get_booking_for_update(booking_id)
        assert booking.status == "booked"
        membership = await uow.memberships.get_by_id(case.membership)
        assert membership.visits_left == 1 and membership.status == "active"
        assert await uow.membership_usage.count_booked(case.membership) == 1


async def test_failed_check_in_keeps_booking_and_visit_unchanged():
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC) + timedelta(hours=1))
    with pytest.raises(VisitWriteOffNotAllowedError):
        async with UnitOfWork(session_factory) as uow:
            await MembershipUsageService(uow).register_check_in(booking_id, case.admin)
    async with UnitOfWork(session_factory) as uow:
        assert (await uow.class_bookings.get_by_id(booking_id)).status == "booked"
        assert not await uow.membership_usage.has_visit(booking_id)
        assert await uow.membership_usage.get_debit_by_booking_id(booking_id) is None
        assert (await uow.memberships.get_by_id(case.membership)).visits_left == 1


async def test_expired_membership_can_settle_its_last_booking_from_the_valid_period():
    now = datetime.now(UTC)
    starts_at = now - timedelta(days=1, hours=1)
    case = await seed_case(
        remaining=1, visit_limit=1, status="expired",
        starts_at=starts_at, expires_at=now - timedelta(days=1),
    )
    booking_id = await seed_booking(case, starts_at)
    async with UnitOfWork(session_factory) as uow:
        usage = MembershipUsageService(uow)
        assert await usage.get_available_visits(case.membership) == 0
        _, session_id, _ = await uow.membership_usage.get_booking_references(booking_id)
        await uow.users.get_by_id_for_update(case.buyer)
        await uow.membership_usage.lock_class_session(session_id)
        assert await uow.class_bookings.lock_membership(case.buyer, case.membership) == case.membership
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

    with pytest.raises(VisitWriteOffNotAllowedError):
        async with owner_uow() as uow:
            booking = await uow.membership_usage.get_booking_for_update(booking_id)
            booking.status = "attended"
            uow.session.add(Visit(booking_id=booking_id, checked_in_by=case.admin, checked_in_at=starts_at))
            await MembershipUsageService(uow).write_off_visit(booking_id)
    async with UnitOfWork(session_factory) as uow:
        usage = MembershipUsageService(uow)
        assert await usage.get_usage_history(case.membership) == [debit]


@pytest.mark.parametrize("condition", [
    "before_period", "at_expiry", "during_freeze", "cancelled_membership",
    "cancelled_session", "cancelled_booking", "early_no_show", "early_check_in",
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
    status = {"early_check_in": "attended", "cancelled_booking": "cancelled"}.get(condition, "no_show")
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
            async with uow.session.begin_nested():
                await MembershipUsageService(uow).write_off_visit(booking_id)
        assert await uow.membership_usage.get_debit_by_booking_id(booking_id) is None
        assert (await uow.memberships.get_by_id(case.membership)).visits_left == 12


async def test_new_write_off_at_zero_leaves_balance_and_ledger_unchanged():
    case = await seed_case(remaining=1, visit_limit=1)
    past = datetime.now(UTC) - timedelta(hours=3)
    first_booking = await seed_booking(case, past, status="no_show")
    async with owner_uow() as uow:
        debit = await MembershipUsageService(uow).write_off_visit(first_booking)
        await uow.commit()

    another_booking = await seed_booking(case, past + timedelta(hours=1), status="no_show")
    with pytest.raises(InsufficientVisitsError):
        async with owner_uow() as uow:
            await MembershipUsageService(uow).write_off_visit(another_booking)
    async with UnitOfWork(session_factory) as uow:
        membership = await uow.memberships.get_by_id(case.membership)
        assert membership.visits_left == 0 and membership.status == "exhausted"
        assert await uow.membership_usage.count_by_membership_id(case.membership) == 1
        assert (await uow.membership_usage.get_debit_by_booking_id(first_booking)).id == debit.id
        assert await uow.membership_usage.get_debit_by_booking_id(another_booking) is None


async def test_no_show_respects_reserved_visits_then_compensation_restores_balance():
    case = await seed_case(remaining=1)
    past = datetime.now(UTC) - timedelta(hours=2)
    booking_id = await seed_booking(case, past, status="no_show")
    reserved_id = await seed_booking(case, past + timedelta(days=1))
    with pytest.raises(InsufficientVisitsError):
        async with UnitOfWork(session_factory) as uow:
            await MembershipUsageService(uow).write_off_visit(booking_id)
    async with UnitOfWork(session_factory) as uow:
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
        async with UnitOfWork(session_factory) as uow:
            await MembershipUsageService(uow).compensate_visit(debit.id, case.buyer)
    async with UnitOfWork(session_factory) as uow:
        usage = MembershipUsageService(uow)
        membership = await uow.memberships.get_by_id(case.membership)
        assert membership.status == "exhausted"
        credit = await usage.compensate_visit(debit.id, case.admin)
        assert credit.delta == 1 and credit.compensates_usage_id == debit.id
        assert credit.membership_id == debit.membership_id and credit.booking_id == debit.booking_id
        assert membership.status == "active" and membership.visits_left == 1
        await uow.commit()
    async with UnitOfWork(session_factory) as uow:
        usage = MembershipUsageService(uow)
        assert await usage.compensate_visit(debit.id, case.admin) == credit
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
        async with UnitOfWork(session_factory) as uow:
            await MembershipUsageService(uow).compensate_visit(debit.id, case.admin)
    async with UnitOfWork(session_factory) as uow:
        original = await uow.memberships.get_by_id(case.membership)
        assert original.status == "exhausted" and original.visits_left == 0
        assert (await uow.memberships.get_by_id(other)).status == "active"
        assert await uow.membership_usage.get_compensation_by_debit_id(debit.id) is None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/v1/membership-usage/{debit.id}/compensate", headers=headers_for(case.admin))
        assert response.status_code == 409
        assert response.json() == {"detail": "A live membership already exists"}


async def run_usage_race(first, second):
    barrier = asyncio.Barrier(2)

    async def run(operation):
        async with UnitOfWork(session_factory) as uow:
            pid = await uow.session.scalar(text("SELECT pg_backend_pid()"))
            await barrier.wait()
            result = await operation(MembershipUsageService(uow))
            await uow.commit()
            return pid, result

    (first_pid, first_result), (second_pid, second_result) = await asyncio.wait_for(
        asyncio.gather(run(first), run(second)), timeout=10,
    )
    assert first_pid != second_pid
    return first_result, second_result


async def assert_persisted_usage(membership_id, *expected, visits_left, status):
    async with UnitOfWork(session_factory) as uow:
        membership = await uow.memberships.get_by_id(membership_id)
        rows = await uow.membership_usage.get_by_membership_id(membership_id)
        actual = {row.id: MembershipUsageReadSchema.model_validate(row) for row in rows}
        assert actual == {item.id: item for item in expected}
        assert membership.visits_left == visits_left and membership.status == status
        assert membership.visits_left == membership.purchased_visit_limit + sum(row.delta for row in rows)


@pytest.mark.parametrize("same_booking", [True, False], ids=["same_booking", "different_bookings"])
async def test_concurrent_write_offs_preserve_balance_and_ledger(same_booking):
    case = await seed_case(remaining=2, visit_limit=2)
    past = datetime.now(UTC) - timedelta(hours=3)
    first_booking = await seed_booking(case, past, status="no_show")
    second_booking = first_booking if same_booking else await seed_booking(
        case, past + timedelta(hours=1), status="no_show",
    )
    first, second = await run_usage_race(
        lambda service: service.write_off_visit(first_booking),
        lambda service: service.write_off_visit(second_booking),
    )
    assert first.booking_id == first_booking and second.booking_id == second_booking
    assert first.delta == second.delta == -1
    if same_booking:
        assert first == second
        await assert_persisted_usage(case.membership, first, visits_left=1, status="active")
    else:
        assert first.id != second.id
        await assert_persisted_usage(case.membership, first, second, visits_left=0, status="exhausted")


async def test_concurrent_write_off_and_compensation_preserve_balance_and_ledger():
    case = await seed_case(remaining=2, visit_limit=2)
    past = datetime.now(UTC) - timedelta(hours=3)
    first_booking = await seed_booking(case, past, status="no_show")
    second_booking = await seed_booking(case, past + timedelta(hours=1), status="no_show")
    async with owner_uow() as uow:
        original = await MembershipUsageService(uow).write_off_visit(first_booking)
        await uow.commit()

    debit, credit = await run_usage_race(
        lambda service: service.write_off_visit(second_booking),
        lambda service: service.compensate_visit(original.id, case.admin),
    )
    assert debit.booking_id == second_booking and debit.delta == -1
    assert credit.compensates_usage_id == original.id and credit.delta == 1
    await assert_persisted_usage(case.membership, original, debit, credit, visits_left=1, status="active")


async def test_usage_api_enforces_ownership_and_compensates_once_with_audit(monkeypatch):
    case = await seed_case(remaining=1, visit_limit=1)
    booking_id = await seed_booking(case, datetime.now(UTC))
    trainer_id = await seed_user("trainer")
    for denied_actor in (case.buyer, trainer_id):
        with pytest.raises(MembershipAccessDeniedError):
            async with UnitOfWork(session_factory) as uow:
                await MembershipUsageService(uow).register_check_in(booking_id, denied_actor)
    async with UnitOfWork(session_factory) as uow:
        assert not await uow.session.scalar(text(
            "SELECT has_any_column_privilege('public.visits', 'INSERT,UPDATE')"
        ))
        assigned_trainer = await uow.session.scalar(text(
            "SELECT s.trainer_id FROM public.class_sessions s "
            "JOIN public.class_bookings b ON b.session_id=s.id WHERE b.id=:booking"
        ), {"booking": booking_id})
        debit = await MembershipUsageService(uow).register_check_in(booking_id, assigned_trainer)
        assert await uow.session.scalar(text(
            "SELECT checked_in_by FROM public.visits WHERE booking_id=:booking"
        ), {"booking": booking_id}) == assigned_trainer
        await uow.commit()

    buyer, admin = map(headers_for, (case.buyer, case.admin))
    other, trainer = headers_for(await seed_user()), headers_for(trainer_id)
    membership_path = f"/api/v1/memberships/{case.membership}"
    debit_path = f"/api/v1/membership-usage/{debit.id}/compensate"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        paths = (await client.get("/openapi.json")).json()["paths"]
        assert "get" in paths["/api/v1/memberships/{membership_id}/balance"]
        assert "get" in paths["/api/v1/memberships/{membership_id}/usage"]
        assert "requestBody" in paths["/api/v1/membership-usage/{usage_id}/compensate"]["post"]
        for resource in ("balance", "usage"):
            url = f"{membership_path}/{resource}"
            assert (await client.get(url)).status_code == 401
            assert (await client.get(url, headers=other)).status_code == 403
            assert (await client.get(url, headers=trainer)).status_code == 403
            assert (await client.get(url, headers=buyer)).status_code == 200
            assert (await client.get(url, headers=admin)).status_code == 200
            assert (await client.get(f"/api/v1/memberships/{uuid4()}/{resource}", headers=admin)).status_code == 404
        before = (await client.get(membership_path, headers=buyer)).json()
        assert before["status"] == "exhausted" and before["visits_left"] == 0
        assert (await client.get(f"{membership_path}/usage?limit=0", headers=buyer)).status_code == 422
        assert (await client.post(debit_path)).status_code == 401
        assert (await client.post(debit_path, headers=buyer, json={})).status_code == 403
        assert (await client.post(debit_path, headers=admin, json={"actor_id": str(case.buyer)})).status_code == 422
        assert (await client.post(f"/api/v1/membership-usage/{uuid4()}/compensate", headers=admin)).status_code == 404

        barrier = asyncio.Barrier(2)
        backend_pids = set()
        compensate_visit = MembershipUsageRepository.compensate_visit

        async def concurrent_compensation(repository, usage_id, actor_id):
            backend_pids.add(await repository.session.scalar(text("SELECT pg_backend_pid()")))
            await barrier.wait()
            return await compensate_visit(repository, usage_id, actor_id)

        with monkeypatch.context() as patch:
            patch.setattr(MembershipUsageRepository, "compensate_visit", concurrent_compensation)
            first, replay = await asyncio.wait_for(asyncio.gather(
                client.post(debit_path, headers=admin, json={}), client.post(debit_path, headers=admin),
            ), timeout=10)
        assert len(backend_pids) == 2
        assert first.status_code == replay.status_code == 200
        credit = first.json()
        assert credit == replay.json()
        assert credit["reason"] == "admin_correction" and credit["delta"] == 1
        assert credit["membership_id"] == str(case.membership) and credit["booking_id"] == str(booking_id)
        assert credit["compensates_usage_id"] == str(debit.id)
        credit_path = f"/api/v1/membership-usage/{credit['id']}/compensate"
        assert (await client.post(credit_path, headers=admin)).status_code == 409
        after = (await client.get(membership_path, headers=buyer)).json()
        assert after["status"] == "active" and after["expires_at"] == before["expires_at"]
        assert (await client.get(f"{membership_path}/balance", headers=buyer)).json() == {
            "visits_left": 1, "reserved_visits": 0, "available_visits": 1,
        }
        assert (await client.get(f"{membership_path}/usage?limit=1", headers=admin)).json() == {
            "items": [credit], "total": 2, "limit": 1, "offset": 0,
        }
        assert (await client.get(f"{membership_path}/usage?limit=1&offset=1", headers=buyer)).json() == {
            "items": [debit.model_dump(mode="json")], "total": 2, "limit": 1, "offset": 1,
        }
        assert (await client.post(f"{membership_path}/refund", headers=admin)).status_code == 409
        assert (await client.get("/api/v1/payments/me", headers=buyer)).json()["total"] == 1

    await assert_persisted_usage(
        case.membership, debit, MembershipUsageReadSchema.model_validate(credit), visits_left=1, status="active",
    )
    async with owner_uow() as uow:
        result = await uow.session.scalars(text(
            "SELECT changed_by FROM public.audit_logs WHERE table_name = 'membership_usage' AND record_id = :id"
        ), {"id": credit["id"]})
        assert result.all() == [case.admin]
        assert await uow.membership_usage.has_visit(booking_id)
        assert (await uow.membership_usage.get_booking_for_update(booking_id)).status == "attended"


@pytest.mark.parametrize("terminal_status", ["expired", "cancelled"])
async def test_compensation_does_not_activate_a_terminal_membership(terminal_status):
    now = datetime.now(UTC)
    case = await seed_case(remaining=1, visit_limit=1, starts_at=now - timedelta(days=2))
    booking_id = await seed_booking(case, now - timedelta(days=1), status="no_show")
    async with owner_uow() as uow:
        debit = await MembershipUsageService(uow).write_off_visit(booking_id)
        membership = await uow.memberships.get_by_id(case.membership)
        membership.status = terminal_status
        if terminal_status == "expired":
            membership.expires_at = now - timedelta(hours=1)
        expires_at = membership.expires_at
        await uow.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            f"/api/v1/membership-usage/{debit.id}/compensate", headers=headers_for(case.admin),
        )
        assert response.status_code == (200 if terminal_status == "expired" else 409)
    async with UnitOfWork(session_factory) as uow:
        membership = await uow.memberships.get_by_id(case.membership)
        assert membership.status == terminal_status and membership.expires_at == expires_at
        assert membership.visits_left == (1 if terminal_status == "expired" else 0)
        credit = await uow.membership_usage.get_compensation_by_debit_id(debit.id)
        assert (credit is not None) == (terminal_status == "expired")
