from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import jwt
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.jwt import create_access_token
from app.dependencies.auth import get_current_user
from app.dependencies.user import get_uow_factory
from app.main import app
from app.models import User


class FakeUsers:
    def __init__(self, user):
        self.user = user
        self.lookups = 0

    async def get_by_id(self, user_id):
        self.lookups += 1
        return self.user if self.user.id == user_id else None


class FakeUow:
    def __init__(self, users):
        self.users = users
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        self.closed = True

    def detach(self, entity):
        pass


def make_user():
    return SimpleNamespace(
        id=uuid4(),
        full_name="Ivan Ivanov",
        email="ivan@example.com",
        role="client",
        is_active=True,
        created_at=datetime.now(timezone.utc),
    )


def make_factory(user):
    users = FakeUsers(user)
    uows = []

    def factory():
        uow = FakeUow(users)
        uows.append(uow)
        return uow

    return factory, users, uows


def test_current_user_token_lookup_missing_and_inactive():
    user = make_user()
    factory, users, uows = make_factory(user)
    app.dependency_overrides[get_uow_factory] = lambda: factory
    try:
        with TestClient(app) as client:
            token = create_access_token(user.id)
            headers = {"Authorization": f"Bearer {token}"}
            assert client.get("/api/v1/users/me", headers=headers).status_code == 200
            assert users.lookups == 1
            assert uows[-1].closed

            absent = client.get("/api/v1/users/me")
            assert absent.status_code == 401
            assert absent.headers["www-authenticate"] == "Bearer"

            invalid = client.get(
                "/api/v1/users/me",
                headers={"Authorization": "Bearer malformed"},
            )
            assert invalid.status_code == 401
            assert invalid.headers["www-authenticate"] == "Bearer"
            assert users.lookups == 1

            missing_user = client.get(
                "/api/v1/users/me",
                headers={"Authorization": f"Bearer {create_access_token(uuid4())}"},
            )
            assert missing_user.status_code == 401
            assert users.lookups == 2
            assert uows[-1].closed

            user.is_active = False
            inactive = client.get("/api/v1/users/me", headers=headers)
            assert inactive.status_code == 403
            assert uows[-1].closed

            now = int(datetime.now(timezone.utc).timestamp())
            expired_token = jwt.encode(
                {
                    "sub": str(user.id),
                    "iat": now - 120,
                    "exp": now - 60,
                    "iss": settings.jwt_issuer,
                    "aud": settings.jwt_audience,
                    "token_type": "access",
                },
                settings.jwt_secret_key,
                algorithm="HS256",
            )
            expired = client.get(
                "/api/v1/users/me",
                headers={"Authorization": f"Bearer {expired_token}"},
            )
            assert expired.status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_dependency_cache_and_override_avoid_duplicate_lookups():
    user = make_user()
    factory, users, uows = make_factory(user)
    probe = FastAPI()

    @probe.get("/probe")
    async def check(
        first: User = Depends(get_current_user),
        second: User = Depends(get_current_user),
    ):
        return {"same": first is second}

    probe.dependency_overrides[get_uow_factory] = lambda: factory
    with TestClient(probe) as client:
        response = client.get(
            "/probe",
            headers={"Authorization": f"Bearer {create_access_token(user.id)}"},
        )
        assert response.json() == {"same": True}
    assert users.lookups == 1
    assert len(uows) == 1 and uows[0].closed

    probe.dependency_overrides[get_current_user] = lambda: user
    with TestClient(probe) as client:
        assert client.get("/probe").json() == {"same": True}
    assert users.lookups == 1
