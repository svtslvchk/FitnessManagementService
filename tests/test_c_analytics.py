"""Интеграционные проверки финансовой аналитики и абонементов в отдельной БД PostgreSQL от роли fitness_app."""
import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import app
from tests.membership_cases import database_owner, headers_for, requires_database, seed_plan, seed_user

pytestmark = requires_database
BASE = "/api/v1/analytics"
PERIOD = {"date_from": "2098-02-01", "date_to": "2098-03-01"}


async def add_purchase(user_id, plan_id, when, amount, *, refund=False, failed=False):
    membership_id = uuid4()
    async with database_owner() as engine, engine.begin() as conn:
        await conn.execute(text("""
            INSERT INTO public.memberships (id, user_id, plan_id, purchased_price,
                purchased_duration_days, purchased_visit_limit, purchased_freeze_days_limit,
                visits_left, starts_at, expires_at, status, created_at)
            VALUES (:id,:uid,:pid,:amount,30,12,7,12,:starts,:expires,:status,:starts)
        """), {"id": membership_id, "uid": user_id, "pid": plan_id, "amount": Decimal(amount),
                 "starts": when, "expires": when + timedelta(days=30), "status": "cancelled" if refund else "expired"})
        for operation, status, ts in [("purchase", "succeeded", when)] + (
            [("refund", "succeeded", when + timedelta(hours=1))] if refund else []
        ) + ([("purchase", "failed", when - timedelta(hours=1))] if failed else []):
            await conn.execute(text("""
                INSERT INTO public.payments (membership_id, operation, amount, method, status, created_at)
                VALUES (:id,:operation,:amount,'card',:status,:ts)
            """), {"id": membership_id, "operation": operation, "amount": Decimal(amount), "status": status, "ts": ts})
    return membership_id


def get(client, path, headers, params=None):
    response = client.get(BASE + path, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_analytics_access_and_validation():
    async def setup():
        return await seed_user("admin"), await seed_user("trainer"), await seed_user()
    admin, trainer, user = asyncio.run(setup())
    paths = ["/finance/summary", "/finance/monthly", "/finance/by-plan", "/finance/monthly-snapshot",
             "/clients/summary", "/clients/registrations", "/memberships/statuses", "/memberships/expiring",
             "/plans/price-history", "/memberships/repeat-purchases"]
    with TestClient(app) as client:
        for path in paths:
            assert client.get(BASE + path, params=PERIOD).status_code == 401
            for uid in (trainer, user):
                assert client.get(BASE + path, params=PERIOD, headers=headers_for(uid)).status_code == 403
        assert client.post(BASE + "/refresh").status_code == 401
        assert client.post(BASE + "/refresh", headers=headers_for(trainer)).status_code == 403
        h = headers_for(admin)
        for params in ({}, {"date_from": "bad", "date_to": "2098-03-01"},
                       {"date_from": "2098-03-01", "date_to": "2098-03-01"},
                       {"date_from": "2098-04-01", "date_to": "2098-03-01"},
                       {"date_from": "2000-01-01", "date_to": "2098-03-01"}, {**PERIOD, "plan_id": 0}):
            assert client.get(BASE + "/finance/summary", params=params, headers=h).status_code == 422
        assert client.get(BASE + "/finance/monthly-snapshot", params={**PERIOD, "date_from": "2098-02-02"}, headers=h).status_code == 422
        for params in ({"days": 0}, {"days": 366}, {"limit": 0}, {"offset": -1}):
            assert client.get(BASE + "/memberships/expiring", headers=h, params=params).status_code == 422


def test_finance_refunds_boundaries_repeat_purchases_and_ranking():
    async def setup():
        admin, buyer, other = await seed_user("admin"), await seed_user(), await seed_user()
        plan = await seed_plan()
        await add_purchase(buyer, plan, datetime(2098, 1, 15, tzinfo=UTC), "100.00")
        await add_purchase(buyer, plan, datetime(2098, 2, 1, tzinfo=UTC), "200.00", failed=True)
        await add_purchase(other, plan, datetime(2098, 2, 10, tzinfo=UTC), "300.00", refund=True)
        await add_purchase(other, plan, datetime(2098, 3, 1, tzinfo=UTC), "400.00")
        return admin, plan
    admin, plan = asyncio.run(setup())
    params = {**PERIOD, "plan_id": plan}
    h = headers_for(admin)
    with TestClient(app) as client:
        report = get(client, "/finance/summary", h, params)
        assert report["current"]["purchases"] == 2
        for key, amount in {"gross_revenue": 500, "refunds": 300, "net_revenue": 200, "average_purchase": 250}.items():
            assert Decimal(report["current"][key]) == amount
        assert report["previous"]["purchases"] == 1
        assert Decimal(report["net_revenue_change"]) == 100
        assert Decimal(report["net_revenue_change_percent"]) == 100
        monthly = get(client, "/finance/monthly", h, {**params, "date_to": "2098-05-01"})
        assert [x["purchases"] for x in monthly] == [2, 1, 0]
        assert monthly[-1]["average_purchase"] is None
        ranking = get(client, "/finance/by-plan", h, params)
        assert len(ranking) == 1 and ranking[0]["plan_id"] == plan
        assert ranking[0]["purchases"] == 2 and ranking[0]["popularity_rank"] >= 1
        repeats = get(client, "/memberships/repeat-purchases", h, params)
        assert (repeats["purchases"], repeats["first_purchases"], repeats["repeat_purchases"], repeats["buyers"], repeats["repeat_buyers"]) == (2,1,1,2,1)
        assert Decimal(repeats["repeat_purchase_percent"]) == 50
        empty = get(client, "/finance/summary", h, {**params, "date_from": "2099-01-01", "date_to": "2099-02-01"})
        assert empty["current"]["purchases"] == 0 and Decimal(empty["current"]["net_revenue"]) == 0
        assert empty["current"]["average_purchase"] is None and empty["net_revenue_change_percent"] is None


def test_clients_registration_and_membership_status_expiration():
    async def setup():
        from tests.membership_cases import seed_membership
        admin, buyer, other = await seed_user("admin"), await seed_user(), await seed_user()
        plan = await seed_plan()
        now = datetime.now(UTC)
        mid, _ = await seed_membership(buyer, plan, starts_at=now - timedelta(days=27), expires_at=now + timedelta(days=3))
        await seed_membership(other, plan, starts_at=now - timedelta(days=40), expires_at=now - timedelta(days=10))
        return admin, buyer, plan, mid
    admin, buyer, plan, mid = asyncio.run(setup())
    h = headers_for(admin)
    with TestClient(app) as client:
        before = get(client, "/clients/summary", h, PERIOD)
        async def register():
            # Используем отдельный интервал регистрации и сравниваем изменения, а не общие счётчики тестовой БД.
            async with database_owner() as engine, engine.begin() as conn:
                await conn.execute(text("UPDATE public.users SET created_at=:ts WHERE id=:uid"),
                                   {"ts": datetime(2098, 2, 1, tzinfo=UTC), "uid": buyer})
        asyncio.run(register())
        after = get(client, "/clients/summary", h, PERIOD)
        assert after["registered_in_period"] == before["registered_in_period"] + 1
        assert after["total_clients"] >= after["active_accounts"] >= after["clients_with_live_membership"] >= 1
        regs = get(client, "/clients/registrations", h, PERIOD)
        assert regs[0]["registrations"] == after["registered_in_period"]
        statuses = {row["status"]: row["count"] for row in get(client, "/memberships/statuses", h, {"plan_id": plan})}
        assert statuses == {"active":1,"expired":1,"cancelled":0,"exhausted":0,"frozen":0}
        expiring = get(client, "/memberships/expiring", h, {"plan_id": plan, "days": 7})
        assert expiring["total"] == 1 and expiring["items"][0]["membership_id"] == str(mid)
        assert get(client, "/memberships/expiring", h, {"plan_id": plan, "days": 1})["total"] == 0
        page = get(client, "/memberships/expiring", h, {"plan_id": plan, "offset": 100})
        assert page["total"] == 1 and page["items"] == []


def test_price_history_and_snapshot_refresh():
    async def setup():
        return await seed_user("admin"), await seed_user(), await seed_plan()
    admin, buyer, plan = asyncio.run(setup())
    h = headers_for(admin)
    with TestClient(app) as client:
        price = client.patch(f"/api/v1/membership-plans/{plan}", json={"price":"5000.00"}, headers=h)
        assert price.status_code == 200, price.text
        now = datetime.now(UTC).date()
        params = {"date_from": str(now - timedelta(days=1)), "date_to": str(now + timedelta(days=2)), "plan_id": plan}
        changes = get(client, "/plans/price-history", h, params)
        assert changes["total"] == 1 and Decimal(changes["items"][0]["new_price"]) == 5000
        assert get(client, "/plans/price-history", h, {**params, "offset":1})["items"] == []
        # После покупки текущий отчёт меняется сразу, снимок — только при обновлении.
        assert client.post(BASE + "/refresh", headers=h).status_code == 200
        before = get(client, "/finance/monthly-snapshot", h, PERIOD)
        asyncio.run(add_purchase(buyer, plan, datetime(2098,2,2,tzinfo=UTC), "555.25"))
        stale = get(client, "/finance/monthly-snapshot", h, PERIOD)
        assert stale == before
        refreshed = client.post(BASE + "/refresh", headers=h)
        assert refreshed.status_code == 200, refreshed.text
        fresh = get(client, "/finance/monthly-snapshot", h, PERIOD)
        live = get(client, "/finance/monthly", h, PERIOD)
        assert fresh["items"] == live
        assert Decimal(fresh["items"][0]["net_revenue"]) - Decimal(before["items"][0]["net_revenue"]) == Decimal("555.25")
        assert fresh["refreshed_at"] == refreshed.json()["refreshed_at"]


def test_analytics_db_role_can_read_but_not_write_snapshot_metadata():
    from sqlalchemy.exc import DBAPIError
    from app.db.session import session_factory

    async def verify():
        buyer = await seed_user()
        async with session_factory() as session:
            assert await session.scalar(text("SELECT current_user")) == "fitness_app"
            assert await session.scalar(text("SELECT has_table_privilege('public.c_analytics_monthly_snapshot', 'SELECT')"))
            assert not await session.scalar(text("SELECT has_table_privilege('public.c_analytics_snapshot_meta', 'UPDATE')"))
            assert await session.scalar(text("SELECT has_function_privilege('public.c_refresh_analytics_snapshot(uuid)', 'EXECUTE')"))
            with pytest.raises(DBAPIError) as error:
                await session.scalar(text("SELECT public.c_refresh_analytics_snapshot(:uid)"), {"uid": buyer})
            assert getattr(error.value.orig, "sqlstate", None) == "42501"
    asyncio.run(verify())
