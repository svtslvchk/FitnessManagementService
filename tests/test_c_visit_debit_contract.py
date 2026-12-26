"""Проверка списания посещений на уровне SQL от роли fitness_app."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import session_factory
from tests.lifecycle_cases import seed_booking, seed_case
from tests.membership_cases import database_owner, requires_database

pytestmark = [requires_database, pytest.mark.asyncio]


async def debit(session, booking):
    return await session.scalar(text(
        "SELECT public.debit_membership_visit(CAST(:id AS uuid))"
    ), {"id": booking})


async def snapshot(case):
    async with database_owner() as engine, engine.connect() as conn:
        membership = (await conn.execute(text(
            "SELECT visits_left, status FROM public.memberships WHERE id=:id"
        ), {"id": case.membership})).one()
        rows = (await conn.execute(text(
            "SELECT id, reason, delta FROM public.membership_usage WHERE membership_id=:id"
        ), {"id": case.membership})).all()
        return tuple(membership), [tuple(row) for row in rows]


def sqlstate(error):
    cause = error.orig
    while cause is not None:
        if code := getattr(cause, "sqlstate", None):
            return code
        cause = cause.__cause__
    return None


async def test_c_debit_permissions_and_missing_booking():
    async with session_factory() as session:
        assert await session.scalar(text("SELECT current_user")) == "fitness_app"
        assert await session.scalar(text("""
            SELECT has_function_privilege(current_user, 'public.debit_membership_visit(uuid)', 'EXECUTE')
            AND NOT has_column_privilege(current_user, 'public.memberships', 'visits_left', 'UPDATE')
            AND NOT has_column_privilege(current_user, 'public.membership_usage', 'delta', 'INSERT')
            AND NOT EXISTS (
                SELECT 1 FROM pg_catalog.pg_proc p
                CROSS JOIN LATERAL pg_catalog.aclexplode(p.proacl) a
                WHERE p.oid = 'public.debit_membership_visit(uuid)'::regprocedure
                  AND a.grantee = 0 AND a.privilege_type = 'EXECUTE'
            )
        """)) is True
        with pytest.raises(DBAPIError) as error:
            await debit(session, uuid4())
        assert sqlstate(error.value) == "FM125"


async def test_c_no_show_concurrent_repeat_is_idempotent():
    case = await seed_case(remaining=1)
    booking = await seed_booking(case, datetime.now(UTC) - timedelta(hours=2), status="no_show")

    async def call():
        async with session_factory() as session, session.begin():
            return await debit(session, booking)

    first, second = await asyncio.wait_for(asyncio.gather(call(), call()), timeout=20)
    assert first == second
    assert await snapshot(case) == ((0, "exhausted"), [(first, "no_show", -1)])


async def test_c_check_in_prepared_visit():
    case = await seed_case(remaining=1)
    start = datetime.now(UTC) - timedelta(minutes=5)
    booking = await seed_booking(case, start, status="attended")
    # Для контрольной записи посещения используем владельца БД: у fitness_app нет прямого INSERT.
    async with database_owner() as engine, engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO public.visits (booking_id, checked_in_by, checked_in_at) "
            "VALUES (:booking, :actor, :at)"
        ), {"booking": booking, "actor": case.admin, "at": start})
    async with session_factory() as session, session.begin():
        usage = await debit(session, booking)
    assert await snapshot(case) == ((0, "exhausted"), [(usage, "check_in", -1)])


async def test_c_debit_and_booking_status_rollback_together():
    case = await seed_case(remaining=1)
    booking = await seed_booking(case, datetime.now(UTC) - timedelta(hours=2))
    with pytest.raises(RuntimeError, match="workflow failed"):
        async with session_factory() as session, session.begin():
            # Перед изменением бронирования соблюдаем общий порядок блокировок.
            await session.execute(text("SELECT id FROM public.users WHERE id=:id FOR UPDATE"), {"id": case.buyer})
            await session.execute(text("""
                SELECT s.id FROM public.class_sessions s JOIN public.class_bookings b ON b.session_id=s.id
                WHERE b.id=:id FOR UPDATE OF s
            """), {"id": booking})
            await session.execute(text("SELECT public.lock_membership_for_booking(:u,:m)"), {"u": case.buyer, "m": case.membership})
            await session.execute(text("UPDATE public.class_bookings SET status='no_show' WHERE id=:id"), {"id": booking})
            assert await debit(session, booking)
            raise RuntimeError("workflow failed")
    assert await snapshot(case) == ((1, "active"), [])
    async with session_factory() as session:
        assert await session.scalar(text("SELECT status FROM public.class_bookings WHERE id=:id"), {"id": booking}) == "booked"


@pytest.mark.parametrize("mode,expected", [("early", "FM127"), ("reserved", "FM128")])
async def test_c_invalid_debit_does_not_change_balance(mode, expected):
    case = await seed_case(remaining=1)
    now = datetime.now(UTC)
    if mode == "reserved":
        await seed_booking(case, now + timedelta(hours=3))
    booking = await seed_booking(case, now + timedelta(hours=1) if mode == "early" else now - timedelta(hours=2), status="no_show")
    async with session_factory() as session:
        with pytest.raises(DBAPIError) as error:
            async with session.begin():
                await debit(session, booking)
        assert sqlstate(error.value) == expected
    assert await snapshot(case) == ((1, "active"), [])
