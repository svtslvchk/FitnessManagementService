import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership_plan import MembershipPlanAlreadyExistsError
from app.repositories.membership_plan_repository import MembershipPlanRepository
from app.schemas.membership_plan import MembershipPlanCreateSchema, MembershipPlanUpdateSchema
from app.services.membership_plan_service import MembershipPlanService


requires_database = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="Dedicated test PostgreSQL is not configured"
)


def plan_data(**changes):
    return MembershipPlanCreateSchema(**{
        "name": f"Standard {uuid4().hex}", "description": "12 group workouts",
        "duration_days": 30, "visit_limit": 12, "price": "5000.00", **changes,
    })


@pytest.mark.parametrize("changes", [
    {"name": "  "}, {"name": "x" * 121}, {"description": "Bad\x00text"},
    {"duration_days": 0}, {"visit_limit": 0}, {"freeze_days_limit": -1},
    {"price": "-0.01"}, {"price": "0"}, {"price": "5000.001"},
    {"price": "10000000000.00"}, {"is_active": False},
])
def test_create_input_is_validated(changes):
    with pytest.raises(ValidationError):
        plan_data(**changes)


@pytest.mark.parametrize("field", ["name", "duration_days", "visit_limit", "freeze_days_limit", "price"])
def test_patch_accepts_null_only_for_description(field):
    with pytest.raises(ValidationError):
        MembershipPlanUpdateSchema(**{field: None})
    assert MembershipPlanUpdateSchema().model_dump(exclude_unset=True) == {}
    assert MembershipPlanUpdateSchema(description=None).model_dump(exclude_unset=True) == {
        "description": None,
    }


@pytest.mark.asyncio
@requires_database
async def test_simultaneous_create_translates_database_unique_violation(monkeypatch):
    service = MembershipPlanService(lambda: UnitOfWork(session_factory))
    data = plan_data()
    barrier = asyncio.Barrier(2)
    original_lookup = MembershipPlanRepository.get_by_name

    async def lookup_before_insert(repository, name):
        result = await original_lookup(repository, name)
        await barrier.wait()
        return result

    monkeypatch.setattr(MembershipPlanRepository, "get_by_name", lookup_before_insert)
    outcomes = await asyncio.wait_for(
        asyncio.gather(service.create_plan(data), service.create_plan(data), return_exceptions=True),
        timeout=10,
    )
    conflicts = [item for item in outcomes if isinstance(item, MembershipPlanAlreadyExistsError)]
    assert len(conflicts) == 1
    assert conflicts[0].__cause__ is not None
    assert sum(getattr(item, "name", None) == data.name for item in outcomes) == 1


async def require_price_history_function():
    async with session_factory() as session:
        exists = await session.scalar(text(
            "SELECT pg_catalog.to_regprocedure("
            "'public.change_membership_plan_price(bigint,numeric,uuid)') IS NOT NULL"
        ))
    if not exists:
        pytest.skip("The database migration for audited price changes has not been installed")


async def create_test_admin():
    async with UnitOfWork(session_factory) as uow:
        user = await uow.users.create(
            full_name="Price History Test Admin",
            email=f"price-test-{uuid4().hex}@example.com",
            password_hash="unused",
            role="admin",
        )
        await uow.commit()
        return user.id


@pytest.mark.asyncio
@requires_database
async def test_price_and_history_roll_back_together():
    await require_price_history_function()
    service = MembershipPlanService(lambda: UnitOfWork(session_factory))
    plan = await service.create_plan(plan_data())
    admin_id = await create_test_admin()

    with pytest.raises(RuntimeError, match="abort transaction"):
        async with UnitOfWork(session_factory) as uow:
            locked = await uow.membership_plans.get_by_id_for_update(plan.id)
            await uow.membership_plans.change_price(locked, Decimal("5500.00"), admin_id)
            assert locked.price == Decimal("5500.00")
            assert await uow.plan_price_history.count_by_plan_id(plan.id) == 1
            raise RuntimeError("abort transaction")

    assert (await service.get_plan(plan.id)).price == Decimal("5000.00")
    assert (await service.get_price_history(plan.id)).total == 0


@pytest.mark.asyncio
@requires_database
async def test_simultaneous_prices_form_a_chain_with_attribution():
    await require_price_history_function()
    service = MembershipPlanService(lambda: UnitOfWork(session_factory))
    plan = await service.create_plan(plan_data())
    admins = [await create_test_admin(), await create_test_admin()]
    prices = [Decimal("5500.00"), Decimal("6000.00")]
    await asyncio.wait_for(asyncio.gather(*(
        service.update_plan(plan.id, MembershipPlanUpdateSchema(price=price), admin_id=admin)
        for price, admin in zip(prices, admins, strict=True)
    )), timeout=10)

    history = await service.get_price_history(plan.id)
    assert history.total == 2
    latest, first = history.items
    assert first.old_price == Decimal("5000.00")
    assert latest.old_price == first.new_price
    assert {entry.new_price: entry.changed_by for entry in history.items} == dict(zip(prices, admins))
    assert latest.new_price == (await service.get_plan(plan.id)).price
