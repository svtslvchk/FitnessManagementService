import os
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.db.session import session_factory
from app.db.uow import UnitOfWork


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"), reason="Dedicated test PostgreSQL is not configured"
    ),
]


async def test_plan_repositories_share_session_and_repo_does_not_commit():
    name = f"Uncommitted {uuid4().hex}"
    async with UnitOfWork(session_factory) as uow:
        assert uow.membership_plans.session is uow.plan_price_history.session is uow.users.session
        plan = await uow.membership_plans.create(
            name=name, description=None, duration_days=30, visit_limit=12,
            freeze_days_limit=0, price=Decimal("1000.00"),
        )
        assert plan.is_active and plan.id
        assert (await uow.membership_plans.get_by_name(name)).id == plan.id
        assert await uow.plan_price_history.count_by_plan_id(plan.id) == 0
    assert uow.membership_plans is None and uow.plan_price_history is None

    async with UnitOfWork(session_factory) as uow:
        assert await uow.membership_plans.get_by_name(name) is None


async def test_database_role_cannot_bypass_price_history():
    async with session_factory() as session:
        assert await session.scalar(text("SELECT current_user")) == "fitness_app"
        assert await session.scalar(text(
            "SELECT has_table_privilege('public.membership_plans', 'SELECT') "
            "AND has_table_privilege('public.plan_price_history', 'SELECT')"
        ))
        with pytest.raises(ProgrammingError) as direct_price_change:
            await session.execute(text("UPDATE membership_plans SET price = 101 WHERE false"))
        assert direct_price_change.value.orig.sqlstate == "42501"

    async with session_factory() as session:
        history_is_writable = await session.scalar(text(
            "SELECT has_table_privilege('public.plan_price_history', 'INSERT,UPDATE,DELETE') "
            "OR has_any_column_privilege('public.plan_price_history', 'INSERT,UPDATE')"
        ))
        assert not history_is_writable
