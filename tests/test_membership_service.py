from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership import ActiveMembershipAlreadyExistsError, MembershipAccessDeniedError
from app.exceptions.membership_plan import MembershipPlanInactiveError, MembershipPlanNotFoundError
from app.schemas.membership import MembershipPurchaseSchema
from app.services.membership_service import MembershipService
from tests.membership_cases import (
    database_owner,
    require_purchase_function,
    requires_database,
    seed_membership,
    seed_plan,
    seed_user,
)


class PurchaseDatabaseError(Exception):
    def __init__(self, sqlstate, constraint_name):
        self.sqlstate = sqlstate
        self.constraint_name = constraint_name


def service():
    return MembershipService(lambda: UnitOfWork(session_factory))


def purchase_request(plan_id):
    return MembershipPurchaseSchema(plan_id=plan_id, payment_method="card")


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "constraint", "expected"), [
    ("FM101", None, MembershipAccessDeniedError),
    ("FM102", None, MembershipPlanNotFoundError),
    ("FM103", None, MembershipPlanInactiveError),
    ("FM104", None, ActiveMembershipAlreadyExistsError),
    ("23505", "ux_memberships_one_live_per_user", ActiveMembershipAlreadyExistsError),
    ("23505", "ux_successful_purchase_per_membership", DBAPIError),
    ("42501", None, DBAPIError),
])
async def test_purchase_service_translates_only_declared_database_errors(code, constraint, expected):
    err = DBAPIError("SELECT ...", {}, PurchaseDatabaseError(code, constraint))
    repo = SimpleNamespace(purchase=AsyncMock(side_effect=err))
    commit = AsyncMock()

    @asynccontextmanager
    async def factory():
        yield SimpleNamespace(memberships=repo, payments=object(), commit=commit)

    with pytest.raises(expected) as raised:
        await MembershipService(factory).purchase_membership(uuid4(), purchase_request(1))
    if expected is DBAPIError:
        assert raised.value is err
    else:
        assert raised.value.__cause__ is err
    commit.assert_not_awaited()


@pytest.mark.asyncio
@requires_database
async def test_sql_purchase_saves_full_snapshot_and_exactly_one_payment():
    await require_purchase_function()
    client_id, plan_id = await seed_user(), await seed_plan()
    result = await service().purchase_membership(client_id, purchase_request(plan_id))
    membership, payment = result.membership, result.payment
    assert membership.user_id == client_id and membership.plan_id == plan_id
    assert membership.purchased_price == payment.amount == Decimal("4099.25")
    assert membership.purchased_duration_days == 30
    assert membership.purchased_visit_limit == membership.visits_left == 12
    assert membership.purchased_freeze_days_limit == 7
    assert membership.expires_at - membership.starts_at == timedelta(hours=30 * 24)
    assert membership.starts_at.utcoffset() == timedelta(0)
    assert membership.status == "active"
    assert payment.membership_id == membership.id
    assert (payment.operation, payment.method, payment.status) == ("purchase", "card", "succeeded")

    async with UnitOfWork(session_factory) as uow:
        assert await uow.memberships.count_by_user_id(client_id, as_of=datetime.now(UTC)) == 1
        assert await uow.payments.count_by_user_id(client_id) == 1
        assert (await uow.payments.get_successful_purchase(membership.id)).id == payment.id
        plan = await uow.membership_plans.get_by_id_for_update(plan_id)
        await uow.membership_plans.update(plan, {"duration_days": 45, "visit_limit": 16})
        await uow.commit()

    unchanged = await service().get_membership(membership.id, user_id=client_id)
    assert unchanged == membership


@pytest.mark.asyncio
@requires_database
async def test_sql_rechecks_client_and_plan():
    await require_purchase_function()
    buyer, trainer = await seed_user(), await seed_user("trainer")
    inactive_plan, active_plan = await seed_plan(active=False), await seed_plan()
    with pytest.raises(MembershipPlanInactiveError):
        await service().purchase_membership(buyer, purchase_request(inactive_plan))
    with pytest.raises(MembershipPlanNotFoundError):
        await service().purchase_membership(buyer, purchase_request(9_223_372_036_854_775_807))
    with pytest.raises(MembershipAccessDeniedError):
        await service().purchase_membership(trainer, purchase_request(active_plan))
    async with UnitOfWork(session_factory) as uow:
        locked = await uow.users.get_by_id_for_update(buyer)
        await uow.users.update(locked, is_active=False)
        await uow.commit()
    with pytest.raises(MembershipAccessDeniedError):
        await service().purchase_membership(buyer, purchase_request(active_plan))


@pytest.mark.asyncio
@requires_database
@pytest.mark.parametrize("old_state", ["active", "frozen", "expired", "exhausted"])
async def test_sql_reconciles_old_membership_before_purchasing(old_state):
    await require_purchase_function()
    buyer, plan = await seed_user(), await seed_plan()
    now = datetime.now(UTC)
    old_id, _ = await seed_membership(
        buyer, plan, status="active", remaining=0 if old_state == "exhausted" else 12,
        expires_at=now if old_state == "expired" else None,
        freeze=now - timedelta(hours=1) if old_state == "frozen" else None,
    )
    if old_state in ("active", "frozen"):
        with pytest.raises(ActiveMembershipAlreadyExistsError):
            await service().purchase_membership(buyer, purchase_request(plan))
        assert (await service().get_active_membership(buyer)).status == old_state
        async with UnitOfWork(session_factory) as uow:
            assert await uow.payments.count_by_user_id(buyer) == 0
    else:
        result = await service().purchase_membership(buyer, purchase_request(plan))
        assert result.membership.id != old_id
        async with UnitOfWork(session_factory) as uow:
            assert (await uow.memberships.get_by_id(old_id)).status == old_state
            assert await uow.payments.count_by_user_id(buyer) == 1


@pytest.mark.asyncio
@requires_database
async def test_failed_payment_insert_rolls_back_purchase():
    await require_purchase_function()
    buyer = await seed_user()
    plan = await seed_plan(price=Decimal("97341.63"))
    constraint = f"test_payment_failure_{uuid4().hex}"
    async with database_owner() as engine:
        async with engine.begin() as connection:
            await connection.execute(text(
                f"ALTER TABLE public.payments ADD CONSTRAINT {constraint} "
                "CHECK (amount <> 97341.63) NOT VALID"
            ))
        try:
            with pytest.raises(IntegrityError):
                await service().purchase_membership(buyer, purchase_request(plan))
            async with UnitOfWork(session_factory) as uow:
                assert await uow.memberships.count_by_user_id(buyer, as_of=datetime.now(UTC)) == 0
                assert await uow.payments.count_by_user_id(buyer) == 0
        finally:
            async with engine.begin() as connection:
                await connection.execute(text(f"ALTER TABLE public.payments DROP CONSTRAINT {constraint}"))
