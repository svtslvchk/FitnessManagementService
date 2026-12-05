import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.exceptions.membership import (
    MembershipFreezeBookingConflictError,
    MembershipFreezeLimitExceededError,
    MembershipNotActiveError,
)
from app.main import app
from app.schemas.membership_freeze import MembershipFreezeCreateSchema
from tests.lifecycle_cases import lifecycle_service, reject_membership_status, seed_booking, seed_case
from tests.membership_cases import headers_for, requires_database, seed_user


pytestmark = requires_database


def test_freeze_and_history_api():
    now = datetime.now(UTC)

    async def setup():
        case = await seed_case(status="frozen", freeze=now - timedelta(days=3))
        return case, await seed_user()

    case, other = asyncio.run(setup())
    owner, admin, stranger = map(headers_for, (case.buyer, case.admin, other))
    url = f"/api/v1/memberships/{case.membership}"
    with TestClient(app) as client:
        before = client.get(url, headers=owner).json()
        assert before["status"] == "active"
        assert client.post(f"{url}/freeze", json={"days_count": 2}).status_code == 401
        for headers in (admin, stranger):
            assert client.post(f"{url}/freeze", headers=headers, json={"days_count": 2}).status_code == 403
        assert client.get(f"{url}/freezes", headers=stranger).status_code == 403
        assert client.get(f"/api/v1/memberships/{uuid4()}/freezes", headers=admin).status_code == 404
        for invalid in (
            {"days_count": 0}, {"days_count": True}, {"days_count": "2"},
            {"days_count": 1, "starts_at": "2027-01-01T00:00:00Z"},
        ):
            assert client.post(f"{url}/freeze", headers=owner, json=invalid).status_code == 422

        response = client.post(f"{url}/freeze", headers=owner, json={"days_count": 2})
        assert response.status_code == 201
        result = response.json()
        membership, frozen = result["membership"], result["freeze"]
        assert frozen["days_count"] == 2 and frozen["membership_id"] == str(case.membership)
        assert datetime.fromisoformat(frozen["ends_at"]) - datetime.fromisoformat(
            frozen["starts_at"]
        ) == timedelta(hours=48)
        assert datetime.fromisoformat(membership["expires_at"]) - datetime.fromisoformat(
            before["expires_at"]
        ) == timedelta(hours=48)
        assert membership["visits_left"] == before["visits_left"]
        assert membership["status"] == "frozen"
        assert client.get("/api/v1/memberships/me/active", headers=owner).json() == membership
        assert client.post(f"{url}/freeze", headers=owner, json={"days_count": 1}).status_code == 409
        for headers in (owner, admin):
            history = client.get(f"{url}/freezes", headers=headers, params={"limit": 1})
            assert history.status_code == 200 and history.json()["total"] == 2
            assert history.json()["items"] == [frozen]
            older = client.get(f"{url}/freezes", headers=headers, params={"limit": 1, "offset": 1})
            assert older.json()["items"][0]["days_count"] == 1


@pytest.mark.asyncio
async def test_freeze_uses_sum_and_purchase_limit_and_preserves_outside_booking():
    now = datetime.now(UTC)
    case = await seed_case(status="frozen", freeze=now - timedelta(days=3))
    await seed_booking(case, now + timedelta(days=8))

    async with UnitOfWork(session_factory) as uow:
        tariff = await uow.membership_plans.get_by_id_for_update(case.plan)
        await uow.membership_plans.update(tariff, {"freeze_days_limit": 30})
        await uow.commit()
    with pytest.raises(MembershipFreezeLimitExceededError):
        await lifecycle_service().freeze_membership(
            case.buyer, case.membership, MembershipFreezeCreateSchema(days_count=7)
        )
    result = await lifecycle_service().freeze_membership(
        case.buyer, case.membership, MembershipFreezeCreateSchema(days_count=6)
    )
    async with UnitOfWork(session_factory) as uow:
        assert await uow.memberships.count_booked(case.membership) == 1
        assert await uow.membership_freezes.get_total_frozen_days(case.membership) == 7
        assert (
            await uow.membership_freezes.get_current_freeze(case.membership, result.freeze.starts_at)
        ).id == result.freeze.id
        assert await uow.membership_freezes.get_current_freeze(
            case.membership, result.freeze.ends_at
        ) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("old_state", ["expired", "exhausted", "cancelled"])
async def test_ineligible_memberships_cannot_be_frozen(old_state):
    case = await seed_case(
        status="cancelled" if old_state == "cancelled" else "active",
        expires_at=datetime.now(UTC) - timedelta(hours=1) if old_state == "expired" else None,
        remaining=0 if old_state == "exhausted" else 12,
    )
    with pytest.raises(MembershipNotActiveError):
        await lifecycle_service().freeze_membership(
            case.buyer, case.membership, MembershipFreezeCreateSchema(days_count=1)
        )


@pytest.mark.asyncio
async def test_booking_blocks_freeze_and_period_boundaries_are_half_open():
    case = await seed_case()
    starts = datetime.now(UTC) + timedelta(hours=2)
    await seed_booking(case, starts)

    async with UnitOfWork(session_factory) as uow:
        assert await uow.memberships.has_booked_in_period(
            case.membership, starts, starts + timedelta(hours=1)
        )
        assert not await uow.memberships.has_booked_in_period(
            case.membership, starts - timedelta(hours=1), starts
        )
    with pytest.raises(MembershipFreezeBookingConflictError):
        await lifecycle_service().freeze_membership(
            case.buyer, case.membership, MembershipFreezeCreateSchema(days_count=1)
        )
    async with UnitOfWork(session_factory) as uow:
        assert await uow.membership_freezes.count_by_membership_id(case.membership) == 0
        assert (await uow.memberships.get_by_id(case.membership)).status == "active"


@pytest.mark.asyncio
async def test_freeze_rolls_back_insert_if_status_update_fails():
    case = await seed_case()
    before = await lifecycle_service().get_membership(case.membership, user_id=case.buyer)
    async with reject_membership_status(case.membership, "frozen"):
        with pytest.raises(IntegrityError):
            await lifecycle_service().freeze_membership(
                case.buyer, case.membership, MembershipFreezeCreateSchema(days_count=1)
            )
    after = await lifecycle_service().get_membership(case.membership, user_id=case.buyer)
    assert after == before
    assert (await lifecycle_service().get_membership_freezes(
        case.membership, user_id=case.buyer
    )).total == 0
