from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from unittest.mock import AsyncMock

from app.core.security import hash_password, verify_password
from app.db.uow import SqlAlchemyUnitOfWork
from app.dependencies.user import get_user_service
from app.exceptions.user import UserAlreadyExistsError, UserNotFoundError
from app.main import app
from app.repositories.user_repository import UserRepository
from app.schemas.user import UserCreate, UserRead
from app.services.user_service import UserService


class FakeSession:
    def __init__(self):
        self.active = True
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def in_transaction(self):
        return self.active

    async def commit(self):
        self.committed = True
        self.active = False

    async def rollback(self):
        self.rolled_back = True
        self.active = False

    async def close(self):
        self.closed = True


class FakeUsers:
    def __init__(self):
        self.by_email = {}
        self.by_id = {}
        self.create_error = None
        self.created = []

    async def get_by_email(self, email):
        return self.by_email.get(email)

    async def get_by_id(self, user_id):
        return self.by_id.get(user_id)

    async def create(self, **values):
        if self.create_error:
            raise self.create_error
        user = SimpleNamespace(
            id=uuid4(), is_active=True, created_at=datetime.now(timezone.utc), **values,
        )
        self.by_email[user.email] = user
        self.by_id[user.id] = user
        self.created.append(user)
        return user


class FakeUow:
    def __init__(self, users):
        self.users = users
        self.committed = False
        self.rolled_back = False
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        self.rolled_back = exc_type is not None or not self.committed
        self.closed = True

    async def commit(self):
        self.committed = True


def valid_data(**changes):
    values = {
        "full_name": "  Ivan Ivanov  ",
        "email": "  IVAN@EXAMPLE.COM  ",
        "password": "ExamplePassword123!",
    }
    values.update(changes)
    return UserCreate(**values)


def test_user_schemas_and_argon2_passwords():
    data = valid_data()
    assert data.full_name == "Ivan Ivanov"
    assert data.email == "ivan@example.com"
    assert "ExamplePassword123!" not in repr(data)
    hashed = hash_password(data.password)
    assert hashed.startswith("$argon2id$")
    assert hashed != data.password
    assert verify_password(data.password, hashed)
    assert not verify_password("wrong password", hashed)
    assert not verify_password(data.password, "invalid hash")

    for changes in (
        {"full_name": "   "}, {"email": "invalid"},
        {"password": "short"}, {"password": "x" * 129},
        {"role": "admin"},
    ):
        with pytest.raises(ValidationError):
            valid_data(**changes)


@pytest.mark.asyncio
async def test_user_repository_queries_and_flush_without_commit():
    session = AsyncMock(spec=AsyncSession)
    repository = UserRepository(session)
    session.scalar.return_value = None
    assert await repository.get_by_id(uuid4()) is None
    assert await repository.get_by_email("  IVAN@EXAMPLE.COM  ") is None
    query = session.scalar.call_args.args[0]
    assert "ivan@example.com" in str(query.compile(compile_kwargs={"literal_binds": True}))

    user = await repository.create(
        full_name="Ivan", email="ivan@example.com", password_hash="hash", role="client",
    )
    assert user.email == "ivan@example.com"
    session.add.assert_called_once_with(user)
    session.flush.assert_awaited_once()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_uow_commit_rollback_close_and_fresh_sessions():
    sessions = []

    def factory():
        session = FakeSession()
        sessions.append(session)
        return session

    async with SqlAlchemyUnitOfWork(factory) as uow:
        assert uow.users.session is uow.session
        await uow.commit()
    assert sessions[0].committed and sessions[0].closed
    assert not sessions[0].rolled_back

    async with SqlAlchemyUnitOfWork(factory):
        pass
    assert sessions[1].rolled_back and sessions[1].closed
    assert sessions[0] is not sessions[1]

    with pytest.raises(RuntimeError):
        async with SqlAlchemyUnitOfWork(factory):
            raise RuntimeError("operation failed")
    assert sessions[2].rolled_back and sessions[2].closed

    async with SqlAlchemyUnitOfWork(factory) as uow:
        await uow.rollback()
    assert sessions[3].rolled_back and sessions[3].closed


@pytest.mark.asyncio
async def test_user_service_registers_client_and_rejects_duplicate():
    users = FakeUsers()
    uows = []

    def factory():
        uow = FakeUow(users)
        uows.append(uow)
        return uow

    service = UserService(factory)
    user = await service.register_client(valid_data())
    assert user.full_name == "Ivan Ivanov"
    assert user.email == "ivan@example.com"
    assert user.role == "client"
    assert verify_password("ExamplePassword123!", user.password_hash)
    assert uows[0].committed and uows[0].closed
    assert await service.get_user(user.id) is user

    with pytest.raises(UserAlreadyExistsError):
        await service.register_client(valid_data())
    assert uows[-1].rolled_back and uows[-1].closed
    assert len(users.created) == 1

    with pytest.raises(UserNotFoundError):
        await service.get_user(uuid4())


@pytest.mark.asyncio
async def test_user_service_translates_only_email_unique_conflict():
    class DatabaseError(Exception):
        sqlstate = "23505"
        constraint_name = "users_email_key"

    users = FakeUsers()
    users.create_error = IntegrityError("INSERT", {}, DatabaseError())
    uows = []

    def factory():
        uow = FakeUow(users)
        uows.append(uow)
        return uow

    with pytest.raises(UserAlreadyExistsError):
        await UserService(factory).register_client(valid_data())
    assert uows[-1].rolled_back and uows[-1].closed

    DatabaseError.constraint_name = "other_constraint"
    with pytest.raises(IntegrityError):
        await UserService(factory).register_client(valid_data())
    assert uows[-1].rolled_back and uows[-1].closed


def test_registration_api_response_validation_and_conflict():
    users = FakeUsers()
    service = UserService(lambda: FakeUow(users))
    app.dependency_overrides[get_user_service] = lambda: service
    try:
        with TestClient(app) as client:
            payload = {
                "full_name": "  Ivan Ivanov  ",
                "email": "  IVAN@EXAMPLE.COM  ",
                "password": "ExamplePassword123!",
            }
            response = client.post("/api/v1/auth/register", json=payload)
            assert response.status_code == 201
            body = response.json()
            assert body["role"] == "client"
            assert body["email"] == "ivan@example.com"
            assert set(body) == set(UserRead.model_fields)
            assert "password" not in body and "password_hash" not in body
            assert client.post("/api/v1/auth/register", json=payload).status_code == 409
            for invalid in (
                {**payload, "email": "invalid"},
                {**payload, "full_name": "   "},
                {**payload, "role": "admin"},
            ):
                assert client.post("/api/v1/auth/register", json=invalid).status_code == 422
            assert client.get("/health").json() == {"status": "ok"}
    finally:
        app.dependency_overrides.clear()
