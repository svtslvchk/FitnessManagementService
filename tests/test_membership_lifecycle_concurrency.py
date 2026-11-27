import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership import (
    MembershipAlreadyRefundedError,
    MembershipFreezeBookingConflictError,
    MembershipNotActiveError,
    MembershipRefundNotAllowedError,
)
from app.repositories.membership_freeze_repository import MembershipFreezeRepository
from app.repositories.payment_repository import PaymentRepository
from app.schemas.membership import MembershipRefundResultSchema
from app.schemas.membership_freeze import MembershipFreezeCreateSchema, MembershipFreezeResultSchema
from tests.lifecycle_cases import insert_booking, lifecycle_service, seed_case, seed_session
from tests.membership_cases import database_owner, requires_database, seed_user


pytestmark = [requires_database, pytest.mark.asyncio]


@pytest.mark.parametrize("operation", ["freeze", "refund"])
async def test_two_independent_operations_commit_one_result(operation, monkeypatch):
    case = await seed_case()
    service = lifecycle_service()
    barrier = asyncio.Barrier(2)
    backend_pids = set()
    if operation == "freeze":
        repo_type = MembershipFreezeRepository
        expected, conflict = MembershipFreezeResultSchema, MembershipNotActiveError
    else:
        repo_type = PaymentRepository
        expected, conflict = MembershipRefundResultSchema, MembershipAlreadyRefundedError
    original = getattr(repo_type, f"{operation}_membership")

    async def concurrent(repository, *args):
        backend_pids.add(await repository.session.scalar(text("SELECT pg_backend_pid()")))
        await barrier.wait()
        return await original(repository, *args)

    monkeypatch.setattr(repo_type, f"{operation}_membership", concurrent)
    if operation == "freeze":
        pending = [
            service.freeze_membership(
                case.buyer, case.membership, MembershipFreezeCreateSchema(days_count=2)
            )
            for _ in range(2)
        ]
    else:
        another_admin = await seed_user("admin")
        pending = [
            service.refund_membership(actor, case.membership) for actor in (case.admin, another_admin)
        ]
    outcomes = await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=10)
    assert len(backend_pids) == 2
    assert sum(isinstance(item, expected) for item in outcomes) == 1
    assert sum(isinstance(item, conflict) for item in outcomes) == 1
    async with UnitOfWork(session_factory) as uow:
        if operation == "freeze":
            assert await uow.membership_freezes.get_total_frozen_days(case.membership) == 2
        else:
            assert len(await uow.payments.get_by_membership_id(case.membership)) == 2
            assert (await uow.payments.get_successful_refund(case.membership)) is not None


@pytest.mark.parametrize("operation", ["freeze", "refund"])
async def test_operation_waits_for_booking_lock_and_rechecks_after_commit(operation):
    case = await seed_case()
    slot = await seed_session(datetime.now(UTC) + timedelta(hours=2))
    service = lifecycle_service()
    pending = None
    blocked = False
    try:
        async with database_owner() as engine:
            async with engine.begin() as booking:
                await booking.execute(
                    text("SELECT id FROM public.users WHERE id = :id FOR UPDATE"),
                    {"id": case.buyer},
                )
                pid = await booking.scalar(text("SELECT pg_backend_pid()"))
                if operation == "freeze":
                    conflict = MembershipFreezeBookingConflictError
                    request = service.freeze_membership(
                        case.buyer, case.membership, MembershipFreezeCreateSchema(days_count=1)
                    )
                else:
                    conflict = MembershipRefundNotAllowedError
                    request = service.refund_membership(case.admin, case.membership)
                pending = asyncio.create_task(request)
                async with engine.connect() as observer:
                    for _ in range(60):
                        blocked = await observer.scalar(text(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                            "WHERE CAST(:pid AS integer) = ANY(pg_blocking_pids(pid)))"
                        ), {"pid": pid})
                        if blocked or pending.done():
                            break
                        await asyncio.sleep(0.05)
                await booking.execute(
                    text("SELECT id FROM public.class_sessions WHERE id = :id FOR UPDATE"),
                    {"id": slot},
                )
                await booking.execute(
                    text("SELECT id FROM public.memberships WHERE id = :id FOR UPDATE"),
                    {"id": case.membership},
                )
                await insert_booking(booking, case, slot)
        assert blocked
        with pytest.raises(conflict):
            await asyncio.wait_for(pending, timeout=5)
    finally:
        if pending is not None:
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
    async with UnitOfWork(session_factory) as uow:
        assert await uow.memberships.count_booked(case.membership) == 1
        assert (await uow.memberships.get_by_id(case.membership)).status == "active"
        assert await uow.membership_freezes.count_by_membership_id(case.membership) == 0
        assert await uow.payments.get_successful_refund(case.membership) is None
