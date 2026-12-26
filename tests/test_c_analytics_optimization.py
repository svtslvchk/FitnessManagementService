"""Проверка логики представления для разных состояний абонемента и валидности индексов."""
import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.db.session import session_factory
from tests.membership_cases import requires_database, seed_membership, seed_plan, seed_user

pytestmark = requires_database


def test_optimized_membership_view_matches_canonical_status():
    async def verify():
        plan = await seed_plan()
        now = datetime.now(UTC)
        cases = [
            ("active", True, {}),
            ("expired", False, {"starts_at": now - timedelta(days=40),
                                "expires_at": now - timedelta(days=10)}),
            ("cancelled", True, {"status": "cancelled"}),
            ("exhausted", True, {"remaining": 0}),
            ("frozen", True, {"freeze": now - timedelta(hours=12)}),
            ("active", False, {"starts_at": now + timedelta(days=2),
                               "expires_at": now + timedelta(days=32)}),
            ("frozen", False, {"status": "frozen", "starts_at": now + timedelta(days=2),
                               "expires_at": now + timedelta(days=32)}),
            ("active", True, {"freeze": now - timedelta(days=2)}),
            ("active", True, {"freeze": now + timedelta(days=2)}),
        ]
        for status, in_period, kwargs in cases:
            uid = await seed_user()
            mid, _ = await seed_membership(uid, plan, **kwargs)
            async with session_factory() as session:
                row = (await session.execute(text("""
                    SELECT v.status, v.in_period,
                           public.membership_effective_status(m, statement_timestamp()) AS canonical_status,
                           public.membership_is_in_period(m, statement_timestamp()) AS canonical_period
                    FROM public.c_analytics_memberships v
                    JOIN public.memberships m ON m.id = v.id
                    WHERE m.id = :mid
                """), {"mid": mid})).one()
                assert tuple(row) == (status, in_period, status, in_period)

    asyncio.run(verify())


def test_analytics_range_indexes_are_valid():
    async def verify():
        expected = {
            "ix_c_analytics_membership_expires",
            "ix_c_analytics_booking_booked",
            "ix_c_analytics_booking_cancelled",
            "ix_c_analytics_visit_checked_in",
            "ix_c_analytics_usage_created",
        }
        async with session_factory() as session:
            rows = (await session.execute(text("""
                SELECT idx.relname FROM pg_catalog.pg_index i
                JOIN pg_catalog.pg_class idx ON idx.oid = i.indexrelid
                JOIN pg_catalog.pg_namespace ns ON ns.oid = idx.relnamespace
                WHERE ns.nspname = 'public' AND i.indisvalid AND i.indisready
            """))).scalars().all()
            assert expected <= set(rows)
            assert not await session.scalar(text(
                "SELECT has_table_privilege('public.c_analytics_memberships', 'UPDATE')"
            ))

    asyncio.run(verify())
