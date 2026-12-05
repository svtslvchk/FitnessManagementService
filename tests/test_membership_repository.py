from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from tests.membership_cases import database_owner, requires_database, seed_membership, seed_plan, seed_user


pytestmark = [requires_database, pytest.mark.asyncio]


async def test_runtime_role_can_only_read_memberships_and_payments():
    async with UnitOfWork(session_factory) as uow:
        assert uow.memberships.session is uow.payments.session is uow.users.session
        assert await uow.session.scalar(text("SELECT current_user")) == "fitness_app"
        for table in ("memberships", "membership_freezes", "payments"):
            can_read, can_write, can_delete = (await uow.session.execute(text(
                "SELECT has_table_privilege(:table, 'SELECT'), "
                "has_any_column_privilege(:table, 'INSERT,UPDATE'), "
                "has_table_privilege(:table, 'DELETE')"
            ), {"table": f"public.{table}"})).one()
            assert can_read and not can_write and not can_delete


@pytest.mark.parametrize(("stored", "remaining", "expired", "freeze_offset", "expected"), [
    ("cancelled", 0, True, 0, "cancelled"),
    ("active", 0, True, 0, "expired"),
    ("active", 0, False, 0, "frozen"),
    ("active", 0, False, None, "exhausted"),
    ("frozen", 2, False, -24, "active"),
    ("active", 2, False, 1, "active"),
])
async def test_effective_status_uses_half_open_intervals_without_writing(
    stored, remaining, expired, freeze_offset, expected,
):
    now = datetime.now(UTC)
    user_id, plan_id = await seed_user(), await seed_plan()
    membership_id, _ = await seed_membership(
        user_id, plan_id, status=stored, remaining=remaining,
        expires_at=now if expired else now + timedelta(days=7),
        freeze=now + timedelta(hours=freeze_offset) if freeze_offset is not None else None,
    )
    async with UnitOfWork(session_factory) as uow:
        assert await uow.memberships.get_effective_status(membership_id, as_of=now) == expected
        assert await uow.memberships.is_usable_at(membership_id, as_of=now) == (expected == "active")
        live = await uow.memberships.get_live_by_user_id(user_id, as_of=now)
        if expected in ("active", "frozen"):
            assert live is not None and live[0].id == membership_id and live[1] == expected
        else:
            assert live is None
        assert await uow.memberships.count_by_user_id(user_id, as_of=now, status=expected) == 1
        assert (await uow.memberships.get_by_id(membership_id)).status == stored


async def test_membership_is_usable_only_in_its_half_open_validity_period():
    starts = datetime.now(UTC) + timedelta(days=1)
    expires = starts + timedelta(days=1)
    user_id, plan_id = await seed_user(), await seed_plan()
    membership_id, _ = await seed_membership(
        user_id, plan_id, starts_at=starts, expires_at=expires
    )
    one_tick = timedelta(microseconds=1)
    async with UnitOfWork(session_factory) as uow:
        for at, usable, expected_status in (
            (starts - one_tick, False, "active"),
            (starts, True, "active"),
            (expires - one_tick, True, "active"),
            (expires, False, "expired"),
            (expires + one_tick, False, "expired"),
        ):
            assert await uow.memberships.is_usable_at(membership_id, as_of=at) == usable
            assert await uow.memberships.get_effective_status(membership_id, as_of=at) == expected_status
            live = await uow.memberships.get_live_by_user_id(user_id, as_of=at)
            assert (live is not None) == usable
        assert (await uow.memberships.get_by_id(membership_id)).status == "active"


async def test_status_sync_participates_in_callers_transaction():
    now = datetime.now(UTC)
    user_id, plan_id = await seed_user(), await seed_plan()
    membership_id, _ = await seed_membership(user_id, plan_id)
    async with database_owner() as engine:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with UnitOfWork(factory) as uow:
            assert await uow.users.get_by_id_for_update(user_id) is not None
            live = await uow.memberships.get_live_by_user_id_for_update(user_id)
            assert live.id == membership_id and live.status == "active"
            live.visits_left = 0
            await uow.memberships.synchronize_status(live, as_of=now)
            assert (await uow.memberships.get_by_id_for_update(membership_id)).status == "exhausted"
    async with UnitOfWork(session_factory) as uow:
        membership = await uow.memberships.get_by_id(membership_id)
        assert membership.status == "active" and membership.visits_left == 12
