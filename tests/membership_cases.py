import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.jwt import create_access_token
from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.models import Membership, MembershipFreeze, Payment


requires_database = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="Dedicated test PostgreSQL is not configured"
)
PURCHASE_SIGNATURE = "public.purchase_membership(uuid,bigint,text)"


@asynccontextmanager
async def database_owner():
    owner_url = make_url(os.environ["DATABASE_URL"])
    test_url = make_url(os.environ["TEST_DATABASE_URL"])
    assert owner_url.database.endswith("_test")
    assert (owner_url.host, owner_url.port, owner_url.database) == (
        test_url.host, test_url.port, test_url.database
    )
    engine = create_async_engine(owner_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        await engine.dispose()


async def seed_user(role="client"):
    async with UnitOfWork(session_factory) as uow:
        user = await uow.users.create(
            full_name=f"Membership test {role}", email=f"member-{uuid4().hex}@example.com",
            password_hash="unused", role=role,
        )
        user_id = user.id
        await uow.commit()
        return user_id


async def seed_plan(*, active=True, price=Decimal("4099.25")):
    async with UnitOfWork(session_factory) as uow:
        plan = await uow.membership_plans.create(
            name=f"Membership test {uuid4().hex}", description=None, duration_days=30,
            visit_limit=12, freeze_days_limit=7, price=price,
        )
        if not active:
            await uow.membership_plans.update_status(plan, False)
        plan_id = plan.id
        await uow.commit()
        return plan_id


async def seed_membership(
    user_id, plan_id, *, status="active", remaining=12, starts_at=None, expires_at=None,
    freeze=None, payment=False, visit_limit=12,
):
    now = datetime.now(UTC)
    async with database_owner() as engine:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with UnitOfWork(factory) as uow:
            membership = await uow.memberships.create(Membership(
                user_id=user_id, plan_id=plan_id, purchased_price=Decimal("4099.25"),
                purchased_duration_days=30, purchased_visit_limit=visit_limit,
                purchased_freeze_days_limit=7, visits_left=remaining,
                starts_at=starts_at if starts_at is not None else now - timedelta(days=1),
                expires_at=expires_at if expires_at is not None else now + timedelta(days=29),
                status=status,
            ))
            if freeze is not None:
                uow.session.add(MembershipFreeze(
                    membership_id=membership.id, starts_at=freeze,
                    ends_at=freeze + timedelta(days=1), days_count=1,
                ))
            record = None
            if payment:
                record = Payment(
                    membership_id=membership.id, operation="purchase",
                    amount=membership.purchased_price, method="card", status="succeeded",
                )
                uow.session.add(record)
            await uow.session.flush()
            ids = membership.id, record.id if record is not None else None
            await uow.commit()
            return ids


def headers_for(user_id):
    return {"Authorization": f"Bearer {create_access_token(user_id)}"}


async def purchase_function_installed():
    async with session_factory() as session:
        return bool(await session.scalar(text(
            "SELECT pg_catalog.to_regprocedure(:signature) IS NOT NULL"
        ), {"signature": PURCHASE_SIGNATURE}))


async def require_purchase_function():
    if not await purchase_function_installed():
        pytest.skip("The PostgreSQL purchase function from C has not been installed")
