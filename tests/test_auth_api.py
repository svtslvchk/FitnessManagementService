import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.jwt import create_access_token, decode_access_token
from app.dependencies.auth import get_auth_service
from app.dependencies.user import get_user_service
from app.exceptions.auth import InactiveUserError, InvalidCredentialsError
from app.main import app
from app.schemas.auth import TokenSchema


class FakeAuthService:
    def __init__(self, user):
        self.user = user

    async def login(self, data):
        if data.email != self.user.email or data.password != "ExamplePassword123!":
            raise InvalidCredentialsError()
        if not self.user.is_active:
            raise InactiveUserError()
        return TokenSchema(
            access_token=create_access_token(self.user.id), token_type="bearer"
        )


class FakeUserService:
    def __init__(self, user):
        self.user = user

    async def get_user(self, user_id):
        return self.user

    async def register_client(self, data):
        return self.user


def make_user(active=True):
    return SimpleNamespace(
        id=uuid4(),
        full_name="Ivan Ivanov",
        email="ivan@example.com",
        role="client",
        is_active=active,
        created_at=datetime.now(timezone.utc),
        password_hash="private-hash",
    )


def test_login_me_registration_and_openapi():
    user = make_user()
    app.dependency_overrides[get_auth_service] = lambda: FakeAuthService(user)
    app.dependency_overrides[get_user_service] = lambda: FakeUserService(user)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/auth/login",
                data={"username": "IVAN@EXAMPLE.COM", "password": "ExamplePassword123!"},
            )
            assert response.status_code == 200
            token = TokenSchema.model_validate(response.json())
            assert decode_access_token(token.access_token).sub == user.id
            me = client.get(
                "/api/v1/users/me",
                headers={"Authorization": f"Bearer {token.access_token}"},
            )
            assert me.status_code == 200
            assert me.json()["id"] == str(user.id)
            assert "password" not in me.json()
            assert "password_hash" not in me.json()
            register = client.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Ivan Ivanov",
                    "email": "ivan@example.com",
                    "password": "ExamplePassword123!",
                },
            )
            assert register.status_code == 201
            assert register.json()["role"] == "client"
            openapi = client.get("/openapi.json").json()
            schemes = openapi["components"]["securitySchemes"]
            assert any(
                scheme.get("flows", {}).get("password", {}).get("tokenUrl")
                == "api/v1/auth/login"
                for scheme in schemes.values()
            )
    finally:
        app.dependency_overrides.clear()


def test_login_errors_have_expected_status_and_headers():
    user = make_user()
    app.dependency_overrides[get_auth_service] = lambda: FakeAuthService(user)
    try:
        with TestClient(app) as client:
            for credentials in (
                {"username": "ivan@example.com", "password": "wrong"},
                {"username": "missing@example.com", "password": "ExamplePassword123!"},
            ):
                response = client.post("/api/v1/auth/login", data=credentials)
                assert response.status_code == 401
                assert response.headers["www-authenticate"] == "Bearer"
                assert response.json()["detail"] == "Invalid email or password"
            for invalid in (
                {"username": "invalid", "password": "ExamplePassword123!"},
                {"username": "ivan@example.com"},
            ):
                assert client.post("/api/v1/auth/login", data=invalid).status_code == 422
            user.is_active = False
            assert client.post(
                "/api/v1/auth/login",
                data={"username": "ivan@example.com", "password": "ExamplePassword123!"},
            ).status_code == 403
    finally:
        app.dependency_overrides.clear()


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="Dedicated test PostgreSQL is not configured")
def test_login_and_me_against_test_database():
    from uuid import uuid4

    email = f"jwt-{uuid4().hex}@example.com"
    with TestClient(app) as client:
        registered = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "JWT Client",
                "email": email,
                "password": "ExamplePassword123!",
            },
        )
        assert registered.status_code == 201
        logged_in = client.post(
            "/api/v1/auth/login",
            data={"username": email.upper(), "password": "ExamplePassword123!"},
        )
        assert logged_in.status_code == 200
        token = logged_in.json()["access_token"]
        me = client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert me.status_code == 200
        assert me.json()["id"] == registered.json()["id"]
        assert "password_hash" not in me.json()
