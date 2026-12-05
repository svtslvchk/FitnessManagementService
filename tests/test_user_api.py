import asyncio
import os
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.commands.create_admin import AdminAlreadyExistsError, create_first_admin
from app.db.session import session_factory
from app.main import app
from app.models import Trainer
from app.schemas.user import UserCreateSchema, UserReadSchema


pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="Dedicated test PostgreSQL is not configured",
)

PASSWORD = "ExamplePassword123!"
USERS_URL = "/api/v1/users"
AUTH_URL = "/api/v1/auth"


def register(client, *, full_name="Test Client", email=None):
    response = client.post(
        f"{AUTH_URL}/register",
        json={
            "full_name": full_name,
            "email": email or f"test-{uuid4().hex}@example.com",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 201
    return response.json()


def login(client, email):
    response = client.post(f"{AUTH_URL}/login", data={"username": email, "password": PASSWORD})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield client


@pytest.fixture
def admin(api):
    user = register(api, full_name="Test Administrator")

    async def promote():
        url = make_url(os.environ["DATABASE_URL"])
        assert url.database.endswith("_test")
        engine = create_async_engine(url)
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text("UPDATE users SET role = 'admin' WHERE id = :id"), {"id": UUID(user["id"])}
                )
        finally:
            await engine.dispose()

    asyncio.run(promote())
    return user, login(api, user["email"])


def test_list_filters_sort_and_pagination(api, admin):
    _, headers = admin
    assert api.get(USERS_URL, headers=headers).json()["limit"] == 20
    tag = uuid4().hex
    matching = [
        register(api, full_name=f"First {tag}"),
        register(api, full_name=f"First {tag}"),
        register(api, full_name="Last", email=f"{tag}@example.com"),
    ]
    inactive = register(api, full_name=f"Hidden {tag}")
    assert api.patch(
        f"{USERS_URL}/{inactive['id']}/status", headers=headers, json={"is_active": False}
    ).status_code == 200
    params = {
        "search": tag.upper(),
        "role": "client",
        "is_active": "true",
        "limit": 1,
        "sort_by": "full_name",
        "sort_order": "asc",
    }
    expected = sorted(matching, key=lambda user: (user["full_name"], user["id"]))
    for offset in range(4):
        response = api.get(USERS_URL, params={**params, "offset": offset}, headers=headers)
        assert response.status_code == 200
        assert response.json() == {
            "items": expected[offset:offset + 1], "total": 3, "limit": 1, "offset": offset,
        }
    for changes, expected_items in (
        ({"sort_order": "desc"}, [matching[-1]]),
        ({"role": "trainer"}, []),
        ({"is_active": "false"}, [{**inactive, "is_active": False}]),
        ({"search": f"%{tag}"}, []),
    ):
        result = api.get(USERS_URL, params={**params, **changes}, headers=headers)
        assert result.status_code == 200
        assert result.json()["items"] == expected_items
    for invalid in (
        {"limit": 101}, {"limit": 0}, {"offset": -1}, {"offset": 2**31},
        {"role": "owner"}, {"sort_by": "password_hash"}, {"sort_order": "invalid"},
        {"search": "\x00"},
    ):
        assert api.get(USERS_URL, params=invalid, headers=headers).status_code == 422


def test_access_and_self_update(api, admin):
    _, admin_headers = admin
    user = register(api)
    headers = login(api, user["email"])
    url = f"{USERS_URL}/{user['id']}"
    for method, path, body in (
        ("GET", USERS_URL, None),
        ("GET", url, None),
        ("PATCH", f"{url}/status", {"is_active": False}),
        ("POST", f"{USERS_URL}/trainers", {
            "full_name": user["full_name"], "email": user["email"], "password": PASSWORD,
        }),
    ):
        assert api.request(method, path, json=body).status_code == 401
        assert api.request(method, path, headers=headers, json=body).status_code == 403
    assert api.get(url, headers=admin_headers).json() == user
    assert api.get(f"{USERS_URL}/{uuid4()}", headers=admin_headers).status_code == 404

    me_url = f"{USERS_URL}/me"
    assert api.patch(me_url, json={"full_name": "Updated"}).status_code == 401
    for invalid in (
        {"full_name": "Updated", "role": "admin"},
        {"id": str(uuid4())}, {"email": "other@example.com"},
        {"password": PASSWORD}, {"full_name": None}, {"full_name": "   "},
        {"full_name": "x" * 201}, {"full_name": "Invalid\x00name"},
    ):
        assert api.patch(me_url, headers=headers, json=invalid).status_code == 422
    assert api.patch(me_url, headers=headers, json={}).json() == user
    updated = api.patch(me_url, headers=headers, json={"full_name": "  Updated Name  "})
    assert updated.status_code == 200
    assert updated.json() == {**user, "full_name": "Updated Name"}
    assert set(updated.json()) == set(UserReadSchema.model_fields)
    assert api.get(me_url, headers=headers).json() == updated.json()


def test_deactivate_and_reactivate_account(api, admin):
    admin_user, admin_headers = admin
    user = register(api)
    user_headers = login(api, user["email"])
    url = f"{USERS_URL}/{user['id']}/status"

    disallowed = api.patch(
        f"{USERS_URL}/{admin_user['id']}/status", headers=admin_headers, json={"is_active": False}
    )
    assert disallowed.status_code == 409
    assert api.get(f"{USERS_URL}/me", headers=admin_headers).json()["is_active"]
    missing = api.patch(
        f"{USERS_URL}/{uuid4()}/status", headers=admin_headers, json={"is_active": False}
    )
    assert missing.status_code == 404

    invalid = api.patch(url, headers=admin_headers, json={"is_active": "false"})
    assert invalid.status_code == 422

    deactivated = api.patch(url, headers=admin_headers, json={"is_active": False})
    assert deactivated.status_code == 200
    assert deactivated.json() == {**user, "is_active": False}
    assert api.get(f"{USERS_URL}/me", headers=user_headers).status_code == 403
    assert api.patch(
        f"{USERS_URL}/me", headers=user_headers, json={"full_name": "Blocked"}
    ).status_code == 403
    assert api.post(
        f"{AUTH_URL}/login", data={"username": user["email"], "password": PASSWORD}
    ).status_code == 403

    reactivated = api.patch(url, headers=admin_headers, json={"is_active": True})
    assert reactivated.status_code == 200
    assert reactivated.json() == user
    assert api.get(f"{USERS_URL}/me", headers=login(api, user["email"])).status_code == 200


def test_trainer_account_is_created_without_profile(api, admin):
    _, headers = admin
    url = f"{USERS_URL}/trainers"
    payload = {
        "full_name": "  Test Trainer  ",
        "email": f"TRAINER-{uuid4().hex}@EXAMPLE.COM",
        "password": PASSWORD,
    }
    assert api.post(url, headers=headers, json={**payload, "role": "admin"}).status_code == 422
    response = api.post(url, headers=headers, json=payload)
    assert response.status_code == 201
    user = response.json()
    assert set(user) == set(UserReadSchema.model_fields)
    assert user["role"] == "trainer" and user["is_active"]
    assert user["email"] == payload["email"].lower()
    assert user["full_name"] == "Test Trainer"
    assert api.post(url, headers=headers, json=payload).status_code == 409
    assert api.post(f"{AUTH_URL}/register", json=payload).status_code == 409
    assert api.get(f"{USERS_URL}/me", headers=login(api, user["email"])).json() == user

    async def get_trainer_profile():
        async with session_factory() as session:
            return await session.scalar(
                select(Trainer.user_id).where(Trainer.user_id == UUID(user["id"]))
            )

    assert asyncio.run(get_trainer_profile()) is None


def test_admin_bootstrap_refuses_to_create_a_second_admin(api, admin):
    url = os.environ["DATABASE_URL"]
    assert make_url(url).database.endswith("_test")
    data = UserCreateSchema(
        full_name="Second Administrator",
        email=f"admin-{uuid4().hex}@example.com",
        password=PASSWORD,
    )
    with pytest.raises(AdminAlreadyExistsError):
        asyncio.run(create_first_admin(url, data))
    register(api, email=data.email)
