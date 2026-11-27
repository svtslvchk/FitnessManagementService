import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.commands.sync_membership_statuses import sync_membership_statuses
from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.schemas.membership import MembershipPurchaseSchema
from tests.lifecycle_cases import lifecycle_service, seed_case
from tests.membership_cases import require_purchase_function, requires_database


pytestmark = [requires_database, pytest.mark.asyncio]


async def test_sync_updates_only_stale_live_statuses_and_is_idempotent():
    now = datetime.now(UTC)
    expired = await seed_case(expires_at=now - timedelta(hours=1))
    thawed = await seed_case(status="frozen", freeze=now - timedelta(days=2))
    exhausted = await seed_case(status="frozen", freeze=now - timedelta(days=2), remaining=0)
    cancelled = await seed_case(status="cancelled", freeze=now - timedelta(hours=2))
    unchanged = await seed_case(status="frozen", freeze=now - timedelta(hours=1))

    expected = {
        expired.membership: "expired",
        thawed.membership: "active",
        exhausted.membership: "exhausted",
        cancelled.membership: "cancelled",
        unchanged.membership: "frozen",
    }
    assert await sync_membership_statuses(os.environ["DATABASE_URL"], batch_size=1) >= 3
    assert await sync_membership_statuses(os.environ["DATABASE_URL"], batch_size=1) == 0
    async with UnitOfWork(session_factory) as uow:
        for membership_id, status in expected.items():
            assert (await uow.memberships.get_by_id(membership_id)).status == status


async def test_runtime_lifecycle_privileges_do_not_allow_direct_writes():
    async with UnitOfWork(session_factory) as uow:
        assert uow.memberships.session is uow.membership_freezes.session is uow.payments.session
        assert await uow.session.scalar(text("SELECT current_user")) == "fitness_app"
        assert not await uow.session.scalar(text(
            "SELECT has_any_column_privilege('public.memberships', 'INSERT,UPDATE') "
            "OR has_any_column_privilege('public.membership_freezes', 'INSERT,UPDATE') "
            "OR has_any_column_privilege('public.payments', 'INSERT,UPDATE')"
        ))
        for signature in ("freeze_membership(uuid,uuid,integer)", "refund_membership(uuid,uuid)"):
            assert await uow.session.scalar(text(
                "SELECT has_function_privilege(:signature, 'EXECUTE')"
            ), {"signature": f"public.{signature}"})


async def test_purchase_succeeds_after_previous_membership_is_synchronized():
    await require_purchase_function()
    old = await seed_case(expires_at=datetime.now(UTC) - timedelta(hours=1))
    await sync_membership_statuses(os.environ["DATABASE_URL"])
    result = await lifecycle_service().purchase_membership(
        old.buyer, MembershipPurchaseSchema(plan_id=old.plan, payment_method="cash")
    )
    assert result.membership.id != old.membership
    assert result.membership.status == "active"
