"""Проверки развёртывания и аудита цен через SQL, включая административные изменения."""
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import session_factory
from tests.membership_cases import database_owner, requires_database, seed_plan, seed_user

pytestmark = [requires_database, pytest.mark.asyncio]


async def test_c_price_function_is_installed_and_not_public():
    async with session_factory() as session:
        assert await session.scalar(text("SELECT current_user")) == "fitness_app"
        assert await session.scalar(text("""
            SELECT has_function_privilege('public.change_membership_plan_price(bigint,numeric,uuid)', 'EXECUTE')
        """))
        assert not await session.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_catalog.pg_proc p
                CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(p.proacl,
                    pg_catalog.acldefault('f', p.proowner))) a
                WHERE p.oid = 'public.change_membership_plan_price(bigint,numeric,uuid)'::regprocedure
                  AND a.grantee = 0 AND a.privilege_type = 'EXECUTE'
            )
        """))


async def test_c_direct_price_function_rejects_non_admin_and_invalid_numeric():
    plan, client, admin = await seed_plan(), await seed_user(), await seed_user("admin")
    for actor, price, state in ((client, "5000.00", "42501"), (admin, "0", "22023"),
                                (admin, "NaN", "22023"), (admin, "5000.001", "22023")):
        async with session_factory() as session:
            with pytest.raises(DBAPIError) as err:
                await session.execute(text("""
                    SELECT public.change_membership_plan_price(
                        CAST(:plan AS bigint), CAST(:price AS numeric), CAST(:actor AS uuid))
                """), {"plan": plan, "price": Decimal(price), "actor": actor})
            assert err.value.orig.sqlstate == state
    async with session_factory() as session:
        assert await session.scalar(text("SELECT price FROM public.membership_plans WHERE id=:plan"),
                                    {"plan": plan}) == Decimal("4099.25")
        assert await session.scalar(text("SELECT count(*) FROM public.plan_price_history WHERE plan_id=:plan"),
                                    {"plan": plan}) == 0


async def test_c_owner_price_update_is_audited_without_inventing_actor():
    plan = await seed_plan()
    async with database_owner() as engine:
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE public.membership_plans SET price=5500 WHERE id=:plan"), {"plan": plan})
            await conn.execute(text("UPDATE public.membership_plans SET price=5500 WHERE id=:plan"), {"plan": plan})
    async with session_factory() as session:
        row, = (await session.execute(text("""
            SELECT old_price, new_price, changed_by FROM public.plan_price_history WHERE plan_id=:plan
        """), {"plan": plan})).all()
        assert tuple(row) == (Decimal("4099.25"), Decimal("5500.00"), None)
