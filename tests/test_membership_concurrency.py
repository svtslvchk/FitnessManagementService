import asyncio
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership import ActiveMembershipAlreadyExistsError
from app.repositories.membership_repository import MembershipRepository
from app.schemas.membership import MembershipPurchaseResultSchema, MembershipPurchaseSchema
from app.services.membership_service import MembershipService
from tests.membership_cases import (
    database_owner,
    require_purchase_function,
    requires_database,
    seed_plan,
    seed_user,
)


pytestmark = [requires_database, pytest.mark.asyncio]


async def test_two_independent_purchases_create_at_most_one_pair(monkeypatch):
    await require_purchase_function()
    buyer, plan = await seed_user(), await seed_plan()
    service = MembershipService(lambda: UnitOfWork(session_factory))
    request = MembershipPurchaseSchema(plan_id=plan, payment_method="card")
    barrier = asyncio.Barrier(2)
    backend_pids = set()
    original_purchase = MembershipRepository.purchase

    async def simultaneous_purchase(repository, *args):
        backend_pids.add(await repository.session.scalar(text("SELECT pg_backend_pid()")))
        await barrier.wait()
        return await original_purchase(repository, *args)

    monkeypatch.setattr(MembershipRepository, "purchase", simultaneous_purchase)
    first, second = await asyncio.wait_for(asyncio.gather(
        service.purchase_membership(buyer, request), service.purchase_membership(buyer, request),
        return_exceptions=True,
    ), timeout=10)
    assert len(backend_pids) == 2
    outcomes = (first, second)
    assert sum(isinstance(item, MembershipPurchaseResultSchema) for item in outcomes) == 1
    assert sum(isinstance(item, ActiveMembershipAlreadyExistsError) for item in outcomes) == 1
    async with UnitOfWork(session_factory) as uow:
        assert await uow.memberships.count_by_user_id(buyer, as_of=datetime.now(UTC)) == 1
        assert await uow.payments.count_by_user_id(buyer) == 1


async def test_purchase_waits_for_concurrent_plan_update():
    await require_purchase_function()
    buyer, plan = await seed_user(), await seed_plan()
    service = MembershipService(lambda: UnitOfWork(session_factory))
    request = MembershipPurchaseSchema(plan_id=plan, payment_method="cash")
    pending = None
    blocked = False
    try:
        async with database_owner() as engine:
            async with engine.begin() as connection:
                blocker = await connection.scalar(text("SELECT pg_backend_pid()"))
                await connection.execute(text(
                    "UPDATE public.membership_plans SET price = 5450.50, duration_days = 60, "
                    "visit_limit = 24, freeze_days_limit = 14 WHERE id = :id"
                ), {"id": plan})
                pending = asyncio.create_task(service.purchase_membership(buyer, request))
                async with engine.connect() as observer:
                    for _ in range(60):
                        blocked = await observer.scalar(text(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                            "WHERE CAST(:blocker AS integer) = ANY(pg_blocking_pids(pid)))"
                        ), {"blocker": blocker})
                        if blocked or pending.done():
                            break
                        await asyncio.sleep(0.05)
        result = await asyncio.wait_for(pending, timeout=5)
        assert blocked
        assert result.membership.purchased_price == result.payment.amount == Decimal("5450.50")
        assert result.membership.purchased_duration_days == 60
        assert result.membership.purchased_visit_limit == result.membership.visits_left == 24
        assert result.membership.purchased_freeze_days_limit == 14
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
