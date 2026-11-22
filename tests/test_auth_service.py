from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.jwt import decode_access_token
from app.core.security import hash_password
from app.exceptions.auth import InactiveUserError, InvalidCredentialsError
from app.schemas.auth import LoginSchema, TokenSchema
from app.services.auth_service import AuthService


class FakeUsers:
    def __init__(self, user):
        self.user = user
        self.lookups = []

    async def get_by_email(self, email):
        self.lookups.append(email)
        return self.user if self.user and self.user.email == email else None


class FakeUow:
    def __init__(self, users):
        self.users = users
        self.commits = 0
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        self.closed = True

    async def commit(self):
        self.commits += 1

    def detach(self, entity):
        pass


def make_service(user):
    users = FakeUsers(user)
    uows = []

    def factory():
        uow = FakeUow(users)
        uows.append(uow)
        return uow

    return AuthService(factory), users, uows


def make_user(active=True):
    return SimpleNamespace(
        id=uuid4(),
        email="ivan@example.com",
        password_hash=hash_password("ExamplePassword123!"),
        is_active=active,
        role="client",
    )


@pytest.mark.asyncio
async def test_authenticate_and_login_use_one_read_only_uow():
    user = make_user()
    original_hash = user.password_hash
    service, users, uows = make_service(user)
    data = LoginSchema(email="  IVAN@EXAMPLE.COM  ", password="ExamplePassword123!")

    assert data.email == "ivan@example.com"
    assert await service.authenticate_user(data) is user
    token = await service.login(data)
    assert isinstance(token, TokenSchema)
    assert token.token_type == "bearer"
    assert decode_access_token(token.access_token).sub == user.id
    assert users.lookups == ["ivan@example.com", "ivan@example.com"]
    assert all(uow.closed and uow.commits == 0 for uow in uows)
    assert user.password_hash == original_hash


@pytest.mark.asyncio
async def test_invalid_email_and_password_share_one_error():
    user = make_user()
    service, _, uows = make_service(user)
    with pytest.raises(InvalidCredentialsError):
        await service.authenticate_user(
            LoginSchema(email="missing@example.com", password="ExamplePassword123!")
        )
    with pytest.raises(InvalidCredentialsError):
        await service.authenticate_user(
            LoginSchema(email="ivan@example.com", password="wrong-password")
        )
    assert all(uow.closed and uow.commits == 0 for uow in uows)


@pytest.mark.asyncio
async def test_inactive_user_is_rejected_after_password_check():
    service, _, uows = make_service(make_user(active=False))
    with pytest.raises(InactiveUserError):
        await service.login(
            LoginSchema(email="ivan@example.com", password="ExamplePassword123!")
        )
    assert uows[0].closed and uows[0].commits == 0
