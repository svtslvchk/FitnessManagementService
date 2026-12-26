"""Интеграционные проверки развёртывания и граничных случаев транзакций."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership import ActiveMembershipAlreadyExistsError
from app.schemas.membership import MembershipPurchaseSchema
from app.services.membership_service import MembershipService
from tests.membership_cases import database_owner, requires_database, seed_membership, seed_plan, seed_user

pytestmark = [requires_database, pytest.mark.asyncio]


def service():
    return MembershipService(lambda: UnitOfWork(session_factory))


async def test_c_purchase_is_installed_and_not_public():
    async with session_factory() as session:
        assert await session.scalar(text("SELECT current_user")) == "fitness_app"
        assert await session.scalar(text("""
            SELECT has_function_privilege('public.purchase_membership(uuid,bigint,text)', 'EXECUTE')
        """))
        assert not await session.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_catalog.pg_proc p
                CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(p.proacl,
                    pg_catalog.acldefault('f', p.proowner))) a
                WHERE p.oid = 'public.purchase_membership(uuid,bigint,text)'::regprocedure
                  AND a.grantee = 0 AND a.privilege_type = 'EXECUTE'
            )
        """))


async def test_c_purchase_preserves_future_live_reservation():
    buyer, plan = await seed_user(), await seed_plan()
    starts = datetime.now(UTC) + timedelta(days=1)
    old, _ = await seed_membership(buyer, plan, remaining=0, starts_at=starts,
                                   expires_at=starts + timedelta(days=30))
    with pytest.raises(ActiveMembershipAlreadyExistsError):
        await service().purchase_membership(buyer, MembershipPurchaseSchema(plan_id=plan, payment_method="card"))
    async with UnitOfWork(session_factory) as uow:
        assert (await uow.memberships.get_by_id(old)).status == "active"
        assert await uow.memberships.count_by_user_id(buyer, as_of=datetime.now(UTC)) == 1
        assert await uow.payments.count_by_user_id(buyer) == 0


async def test_c_payment_failure_also_rolls_back_old_status_reconciliation():
    buyer, plan = await seed_user(), await seed_plan(price=Decimal("97342.63"))
    old, _ = await seed_membership(buyer, plan, expires_at=datetime.now(UTC) - timedelta(hours=1))
    constraint = f"test_c_payment_failure_{uuid4().hex}"
    async with database_owner() as engine:
        async with engine.begin() as conn:
            await conn.execute(text(f"ALTER TABLE public.payments ADD CONSTRAINT {constraint} "
                                    "CHECK (amount <> 97342.63) NOT VALID"))
        try:
            with pytest.raises(IntegrityError):
                await service().purchase_membership(buyer, MembershipPurchaseSchema(plan_id=plan, payment_method="cash"))
            async with UnitOfWork(session_factory) as uow:
                # Проверяем сохранённый статус, а не вычисляемый статус из схемы ответа.
                assert (await uow.memberships.get_by_id(old)).status == "active"
                assert await uow.memberships.count_by_user_id(buyer, as_of=datetime.now(UTC)) == 1
                assert await uow.payments.count_by_user_id(buyer) == 0
        finally:
            async with engine.begin() as conn:
                await conn.execute(text(f"ALTER TABLE public.payments DROP CONSTRAINT {constraint}"))
