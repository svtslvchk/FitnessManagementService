import asyncio
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.jwt import create_access_token
from app.dependencies.auth import require_roles
from app.dependencies.user import get_user_service
from app.main import app
from app.models import User


class FakeUserService:
    def __init__(self, user):
        self.user = user
        self.lookups = 0

    async def get_user(self, user_id):
        self.lookups += 1
        return self.user


def role_probe():
    probe = FastAPI()

    @probe.get("/client")
    async def client_route(user: User = Depends(require_roles("client"))):
        return {"role": user.role}

    @probe.get("/trainer")
    async def trainer_route(user: User = Depends(require_roles("trainer"))):
        return {"role": user.role}

    @probe.get("/admin")
    async def admin_route(user: User = Depends(require_roles("admin"))):
        return {"role": user.role}

    @probe.get("/staff")
    async def staff_route(user: User = Depends(require_roles("trainer", "admin"))):
        return {"role": user.role}

    return probe


def test_role_matrix_uses_current_user_and_blocks_inactive():
    user = SimpleNamespace(id=uuid4(), role="client", is_active=True)
    service = FakeUserService(user)
    probe = role_probe()
    probe.dependency_overrides[get_user_service] = lambda: service
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    expected = {
        "client": (200, 403, 403, 403),
        "trainer": (403, 200, 403, 200),
        "admin": (403, 403, 200, 200),
    }
    with TestClient(probe) as client:
        for role, statuses in expected.items():
            user.role = role
            assert tuple(
                client.get(path, headers=headers).status_code
                for path in ("/client", "/trainer", "/admin", "/staff")
            ) == statuses
        user.is_active = False
        assert all(
            client.get(path, headers=headers).status_code == 403
            for path in ("/client", "/trainer", "/admin", "/staff")
        )
    assert service.lookups == 16


def test_require_roles_needs_at_least_one_role():
    with pytest.raises(ValueError):
        require_roles()


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="Dedicated test PostgreSQL is not configured")
def test_database_role_change_takes_effect_on_next_request():
    assert make_url(os.environ["DATABASE_URL"]).database.endswith("_test")
    email = f"rbac-{uuid4().hex}@example.com"
    with TestClient(app) as client:
        registered = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "RBAC Client",
                "email": email,
                "password": "ExamplePassword123!",
            },
        )
        assert registered.status_code == 201
        user_id = UUID(registered.json()["id"])

    probe = role_probe()
    headers = {"Authorization": f"Bearer {create_access_token(user_id)}"}
    with TestClient(probe) as client:
        assert client.get("/admin", headers=headers).status_code == 403

        async def update_user(statement):
            engine = create_async_engine(os.environ["DATABASE_URL"])
            try:
                async with engine.begin() as connection:
                    await connection.execute(statement, {"user_id": user_id})
            finally:
                await engine.dispose()

        asyncio.run(update_user(text("UPDATE users SET role = 'admin' WHERE id = :user_id")))
        assert client.get("/admin", headers=headers).status_code == 200
        asyncio.run(update_user(text("UPDATE users SET is_active = false WHERE id = :user_id")))
        assert client.get("/admin", headers=headers).status_code == 403
