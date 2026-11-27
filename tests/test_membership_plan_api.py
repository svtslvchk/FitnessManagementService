import asyncio
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.jwt import create_access_token
from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.main import app


pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="Dedicated test PostgreSQL is not configured"
)
PLANS = "/api/v1/membership-plans"


@pytest.fixture
def actors():
    async def create_actors():
        async with UnitOfWork(session_factory) as uow:
            accounts = []
            for role in ("admin", "client"):
                user = await uow.users.create(
                    full_name=f"Plans Test {role}",
                    email=f"plans-{uuid4().hex}@example.com",
                    password_hash="unused",
                    role=role,
                )
                accounts.append(user.id)
            await uow.commit()
            return accounts

    admin_id, client_id = asyncio.run(create_actors())
    return {
        "admin": {"Authorization": f"Bearer {create_access_token(admin_id)}"},
        "client": {"Authorization": f"Bearer {create_access_token(client_id)}"},
        "admin_id": admin_id,
        "client_id": client_id,
    }


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield client


def payload(**changes):
    return {
        "name": f"Standard {uuid4().hex}",
        "description": "12 group workouts",
        "duration_days": 30,
        "visit_limit": 12,
        "freeze_days_limit": 7,
        "price": "5000.00",
        **changes,
    }


def create_plan(api, admin, data=None):
    response = api.post(PLANS, headers=admin, json=data if data is not None else payload())
    assert response.status_code == 201
    return response.json()


def price_history_function_exists():
    async def check_function():
        async with session_factory() as session:
            return await session.scalar(text(
                "SELECT pg_catalog.to_regprocedure("
                "'public.change_membership_plan_price(bigint,numeric,uuid)') IS NOT NULL"
            ))

    return asyncio.run(check_function())


def test_create_edit_validation_and_access(api, actors):
    admin, client = actors["admin"], actors["client"]
    data = payload()
    plan = create_plan(api, admin, {**data, "name": f"  {data['name']}  ", "price": 5000})
    url = f"{PLANS}/{plan['id']}"
    assert plan == {**data, "id": plan["id"], "is_active": True}
    assert api.get(PLANS).status_code == 401
    assert api.get(url, headers=client).json() == plan

    for method, path, body in (
        ("POST", PLANS, data),
        ("PATCH", url, {"description": "Forbidden"}),
        ("PATCH", f"{url}/status", {"is_active": False}),
        ("GET", f"{url}/price-history", None),
    ):
        assert api.request(method, path, headers=client, json=body).status_code == 403
    assert api.post(PLANS, headers=admin, json=data).status_code == 409
    for changes in ({"duration_days": 0}, {"visit_limit": 0}, {"price": "-0.01"}):
        assert api.post(PLANS, headers=admin, json={**payload(), **changes}).status_code == 422
    for changes in ({"price": None}, {"name": None}, {"is_active": False}):
        assert api.patch(url, headers=admin, json=changes).status_code == 422

    other = create_plan(api, admin)
    assert api.patch(url, headers=admin, json={"name": other["name"]}).status_code == 409
    edited = api.patch(url, headers=admin, json={"description": None, "visit_limit": 14})
    assert edited.status_code == 200
    assert edited.json() == {**plan, "description": None, "visit_limit": 14}
    assert api.patch(url, headers=admin, json={"price": "5000.00"}).json() == edited.json()
    assert api.get(f"{url}/price-history", headers=admin).json() == {
        "items": [], "total": 0, "limit": 20, "offset": 0,
    }


def test_filtered_list_pagination_and_inactive_visibility(api, actors):
    admin, client = actors["admin"], actors["client"]
    tag = uuid4().hex
    first = create_plan(api, admin, payload(name=f"{tag} Standard A"))
    second = create_plan(api, admin, payload(name=f"{tag} Standard B"))
    expensive = create_plan(api, admin, payload(name=f"{tag} Premium", price="7500.00"))
    url = f"{PLANS}/{second['id']}"
    response = api.patch(f"{url}/status", headers=admin, json={"is_active": False})
    assert response.status_code == 200
    inactive = {**second, "is_active": False}
    assert response.json() == inactive
    assert api.get(url, headers=admin).json() == inactive
    assert api.get(url, headers=client).status_code == 404

    params = {
        "search": tag.upper(), "min_price": "4999.99", "max_price": "7500.00",
        "sort_by": "price", "sort_order": "asc", "limit": 1,
    }
    for headers, expected in ((admin, [first, inactive, expensive]), (client, [first, expensive])):
        for offset in range(len(expected) + 1):
            response = api.get(PLANS, headers=headers, params={**params, "offset": offset})
            assert response.status_code == 200
            assert response.json() == {
                "items": expected[offset:offset + 1], "total": len(expected),
                "limit": 1, "offset": offset,
            }
    filtered = {**params, "is_active": False}
    assert api.get(PLANS, headers=admin, params=filtered).json()["items"] == [inactive]
    assert api.get(PLANS, headers=client, params=filtered).json()["total"] == 0
    assert api.get(PLANS, headers=admin, params={**params, "search": f"%{tag}"}).json()["total"] == 0
    for invalid in (
        {"limit": 101}, {"offset": -1}, {"sort_by": "is_active"}, {"sort_order": "invalid"},
        {"min_price": "10", "max_price": "1"}, {"min_price": "-1"},
    ):
        assert api.get(PLANS, headers=client, params=invalid).status_code == 422
    assert api.get(f"{PLANS}/9223372036854775807/price-history", headers=admin).status_code == 404


def test_price_update_without_database_mechanism_rolls_back_whole_patch(api, actors):
    if price_history_function_exists():
        pytest.skip("The database migration for audited price changes is installed")
    admin = actors["admin"]
    plan = create_plan(api, admin)
    url = f"{PLANS}/{plan['id']}"
    result = api.patch(url, headers=admin, json={"price": "5500.00", "description": "New"})
    assert result.status_code == 503
    assert api.get(url, headers=admin).json() == plan
    assert api.get(f"{url}/price-history", headers=admin).json()["total"] == 0


def test_audited_price_patch_records_once_and_tracks_actor(api, actors):
    if not price_history_function_exists():
        pytest.skip("The database migration for audited price changes has not been installed")
    admin = actors["admin"]
    plan = create_plan(api, admin)
    url = f"{PLANS}/{plan['id']}"
    for price in ("5500.00", "5500.00", "6000.00"):
        result = api.patch(url, headers=admin, json={"price": price})
        assert result.status_code == 200
        assert result.json()["price"] == price

    expected_prices = (("5500.00", "6000.00"), ("5000.00", "5500.00"))
    for offset, (old_price, new_price) in enumerate(expected_prices):
        result = api.get(
            f"{url}/price-history", headers=admin, params={"limit": 1, "offset": offset}
        )
        assert result.status_code == 200
        assert result.json()["total"] == 2
        entry, = result.json()["items"]
        assert entry["plan_id"] == plan["id"]
        assert entry["old_price"] == old_price and entry["new_price"] == new_price
        assert entry["changed_by"] == str(actors["admin_id"])


def test_purchased_membership_keeps_snapshot(api, actors):
    admin = actors["admin"]
    plan = create_plan(api, admin)
    url = f"{PLANS}/{plan['id']}"

    async def membership_snapshot(membership_id=None):
        db_url = make_url(os.environ["DATABASE_URL"])
        assert db_url.database.endswith("_test")
        engine = create_async_engine(db_url)
        try:
            async with engine.begin() as connection:
                if membership_id is None:
                    membership_id = await connection.scalar(text(
                        "INSERT INTO memberships "
                        "(user_id, plan_id, purchased_price, purchased_duration_days, "
                        "purchased_visit_limit, purchased_freeze_days_limit, visits_left, "
                        "starts_at, expires_at) "
                        "VALUES (:user_id, :plan_id, 5000.00, 30, 12, 7, 12, "
                        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP + interval '30 days') RETURNING id"
                    ), {"user_id": actors["client_id"], "plan_id": plan["id"]})
                row = (await connection.execute(text(
                    "SELECT purchased_price, purchased_duration_days, purchased_visit_limit, "
                    "purchased_freeze_days_limit, visits_left, starts_at, expires_at, status "
                    "FROM memberships WHERE id = :id"
                ), {"id": membership_id})).one()
                return membership_id, row
        finally:
            await engine.dispose()

    original = asyncio.run(membership_snapshot())
    changes = {"duration_days": 45, "visit_limit": 16, "freeze_days_limit": 10}
    if price_history_function_exists():
        changes["price"] = "5500.00"
    assert api.patch(url, headers=admin, json=changes).status_code == 200
    assert api.patch(f"{url}/status", headers=admin, json={"is_active": False}).status_code == 200
    assert asyncio.run(membership_snapshot(original[0])) == original
