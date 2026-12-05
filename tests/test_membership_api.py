import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.membership_cases import (
    headers_for,
    purchase_function_installed,
    requires_database,
    seed_membership,
    seed_plan,
    seed_user,
)


pytestmark = requires_database
MEMBERSHIPS = "/api/v1/memberships"
PAYMENTS = "/api/v1/payments"


def test_purchase_input_roles_and_empty_account():
    async def setup():
        return (await seed_user(), await seed_user("trainer"), await seed_user("admin"),
                await seed_plan(), await purchase_function_installed())

    client_id, trainer_id, admin_id, plan_id, installed = asyncio.run(setup())
    buyer = headers_for(client_id)
    body = {"plan_id": plan_id, "payment_method": "card"}
    with TestClient(app) as client:
        assert client.post(f"{MEMBERSHIPS}/purchase", json=body).status_code == 401
        for role_id in (trainer_id, admin_id):
            denied = client.post(f"{MEMBERSHIPS}/purchase", json=body, headers=headers_for(role_id))
            assert denied.status_code == 403
        for invalid in (
            {"plan_id": 0}, {"plan_id": "1"}, {"payment_method": "wire"},
            {"user_id": str(admin_id)}, {"price": "0.01"}, {"purchased_price": "0.01"},
            {"visits_left": 100}, {"status": "active"}, {"expires_at": "2027-01-01"},
        ):
            response = client.post(f"{MEMBERSHIPS}/purchase", json={**body, **invalid}, headers=buyer)
            assert response.status_code == 422
        if not installed:
            assert client.post(f"{MEMBERSHIPS}/purchase", json=body, headers=buyer).status_code == 503
        assert client.get(f"{MEMBERSHIPS}/me/active", headers=buyer).status_code == 404
        for url in (f"{MEMBERSHIPS}/me", f"{PAYMENTS}/me"):
            result = client.get(url, headers=buyer)
            assert result.status_code == 200 and result.json()["total"] == 0


def test_membership_and_payment_reads_check_ownership_and_admin_filters():
    now = datetime.now(UTC)

    async def setup():
        buyer = await seed_user()
        other = await seed_user()
        admin = await seed_user("admin")
        plan = await seed_plan()
        old_id, _ = await seed_membership(
            buyer, plan, status="expired", starts_at=now - timedelta(days=31),
            expires_at=now - timedelta(days=1),
        )
        membership_id, payment_id = await seed_membership(
            buyer, plan, freeze=now - timedelta(hours=1), payment=True,
        )
        return buyer, other, admin, plan, old_id, membership_id, payment_id

    buyer_id, other_id, admin_id, plan, old, membership, payment = asyncio.run(setup())
    buyer, other, admin = map(headers_for, (buyer_id, other_id, admin_id))
    with TestClient(app) as client:
        active = client.get(f"{MEMBERSHIPS}/me/active", headers=buyer)
        assert active.status_code == 200
        assert active.json()["id"] == str(membership) and active.json()["status"] == "frozen"
        for resource in (f"{MEMBERSHIPS}/{membership}", f"{PAYMENTS}/{payment}"):
            assert client.get(resource, headers=buyer).status_code == 200
            assert client.get(resource, headers=admin).status_code == 200
            assert client.get(resource, headers=other).status_code == 403
        for path in (MEMBERSHIPS, PAYMENTS):
            assert client.get(f"{path}/{uuid4()}", headers=admin).status_code == 404

        history = client.get(f"{MEMBERSHIPS}/me", headers=buyer, params={"limit": 1, "offset": 1})
        assert history.status_code == 200 and history.json()["total"] == 2
        assert history.json()["items"][0]["id"] == str(old)
        expired = client.get(f"{MEMBERSHIPS}/me", headers=buyer, params={"status": "expired"})
        assert expired.json()["total"] == 1 and expired.json()["items"][0]["id"] == str(old)

        assert client.get(MEMBERSHIPS, headers=buyer).status_code == 403
        criteria = {
            "user_id": str(buyer_id), "plan_id": plan, "status": "frozen", "limit": 1,
            "starts_from": (now - timedelta(days=2)).isoformat(), "expires_from": now.isoformat(),
        }
        listing = client.get(MEMBERSHIPS, headers=admin, params=criteria)
        assert listing.status_code == 200 and listing.json()["total"] == 1
        assert listing.json()["items"][0]["id"] == str(membership)
        invalid_time = client.get(MEMBERSHIPS, headers=admin, params={
            "starts_from": now.isoformat(), "starts_to": (now - timedelta(days=1)).isoformat(),
        })
        assert invalid_time.status_code == 422

        payments = client.get(f"{PAYMENTS}/me", headers=buyer, params={
            "operation": "purchase", "status": "succeeded", "created_from": now.isoformat(),
        })
        assert payments.status_code == 200 and payments.json()["total"] == 1
        assert payments.json()["items"][0]["id"] == str(payment)
        assert client.get(f"{PAYMENTS}/me", headers=other).json()["total"] == 0


def test_purchase_response_after_function_is_installed():
    if not asyncio.run(purchase_function_installed()):
        pytest.skip("The PostgreSQL purchase function from C has not been installed")

    async def setup():
        return await seed_user(), await seed_plan()

    buyer_id, plan_id = asyncio.run(setup())
    headers = headers_for(buyer_id)
    with TestClient(app) as client:
        data = {"plan_id": plan_id, "payment_method": "cash"}
        response = client.post(f"{MEMBERSHIPS}/purchase", headers=headers, json=data)
        assert response.status_code == 201
        purchased = response.json()
        assert purchased["membership"]["id"] == purchased["payment"]["membership_id"]
        assert purchased["membership"]["purchased_price"] == purchased["payment"]["amount"]
        assert client.post(f"{MEMBERSHIPS}/purchase", headers=headers, json=data).status_code == 409
        assert client.get(f"{MEMBERSHIPS}/me/active", headers=headers).json() == purchased["membership"]
        assert client.get(f"{PAYMENTS}/me", headers=headers).json()["items"] == [purchased["payment"]]


def test_future_membership_is_visible_but_cannot_be_used_or_frozen():
    async def setup():
        buyer = await seed_user()
        plan = await seed_plan()
        starts = datetime.now(UTC) + timedelta(days=1)
        membership, _ = await seed_membership(
            buyer, plan, starts_at=starts, expires_at=starts + timedelta(days=30), remaining=0
        )
        return buyer, membership

    buyer, membership = asyncio.run(setup())
    path = f"{MEMBERSHIPS}/{membership}"
    headers = headers_for(buyer)
    with TestClient(app) as client:
        details = client.get(path, headers=headers)
        assert details.status_code == 200 and details.json()["status"] == "active"
        assert client.get(f"{MEMBERSHIPS}/me/active", headers=headers).status_code == 404
        freeze = client.post(f"{path}/freeze", headers=headers, json={"days_count": 1})
        assert freeze.status_code == 409 and freeze.json() == {"detail": "Membership is not active"}
        history = client.get(f"{path}/freezes", headers=headers)
        assert history.status_code == 200 and history.json()["items"] == []


def test_backend_rejects_bad_ids_and_freeze_history_limit():
    admin = asyncio.run(seed_user("admin"))
    headers = headers_for(admin)
    with TestClient(app) as client:
        for path, location in (
            (f"{MEMBERSHIPS}/bad", ["path", "membership_id"]),
            (f"{MEMBERSHIPS}/{uuid4()}/freezes?limit=0", ["query", "limit"]),
            (f"{PAYMENTS}/bad", ["path", "payment_id"]),
        ):
            response = client.get(path, headers=headers)
            assert response.status_code == 422
            detail, = response.json()["detail"]
            assert detail["loc"] == location
            assert set(detail) == {"type", "loc", "msg"}
