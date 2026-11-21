import asyncio
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core.security import hash_password, verify_password
from app.db.session import engine, session_factory
from app.db.uow import SqlAlchemyUnitOfWork
from app.exceptions.user import UserAlreadyExistsError
from app.main import app
from app.models import User
from app.schemas.user import UserCreate
from app.services.user_service import UserService


pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="Dedicated test PostgreSQL is not configured",
)


def unique_email() -> str:
    return f"test-{uuid4().hex}@example.com"


@pytest.mark.asyncio
async def test_test_database_role_and_registration_privileges():
    async with engine.connect() as connection:
        user, can_select, can_insert = (
            await connection.execute(
                text(
                    "SELECT current_user, "
                    "has_table_privilege(current_user, 'public.users', 'SELECT'), "
                    "has_table_privilege(current_user, 'public.users', 'INSERT')"
                )
            )
        ).one()
    assert user == "fitness_app"
    assert can_select and can_insert


@pytest.mark.asyncio
async def test_repository_and_uow_commit_rollback_and_new_session():
    email = unique_email()
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        first_session = uow.session
        user = await uow.users.create(
            full_name="Committed User",
            email=email,
            password_hash=hash_password("ExamplePassword123!"),
            role="client",
        )
        user_id = user.id
        assert user_id is not None
        await uow.commit()

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert uow.session is not first_session
        assert (await uow.users.get_by_id(user_id)).email == email
        assert (await uow.users.get_by_email(email.upper())).id == user_id
        assert await uow.users.get_by_id(uuid4()) is None

    uncommitted_email = unique_email()
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.users.create(
            full_name="Uncommitted User", email=uncommitted_email,
            password_hash="hash", role="client",
        )
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.users.get_by_email(uncommitted_email) is None

    exception_email = unique_email()
    with pytest.raises(RuntimeError):
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            await uow.users.create(
                full_name="Exception User", email=exception_email,
                password_hash="hash", role="client",
            )
            raise RuntimeError("abort")
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.users.get_by_email(exception_email) is None


@pytest.mark.asyncio
async def test_service_registration_duplicate_and_concurrent_requests():
    service = UserService(lambda: SqlAlchemyUnitOfWork(session_factory))
    email = unique_email()
    data = UserCreate(
        full_name="  Test Client  ", email=email.upper(), password="ExamplePassword123!",
    )
    user = await service.register_client(data)
    assert user.full_name == "Test Client"
    assert user.email == email
    assert user.role == "client"
    assert verify_password(data.password, user.password_hash)

    with pytest.raises(UserAlreadyExistsError):
        await service.register_client(data)

    race_email = unique_email()
    race_data = UserCreate(
        full_name="Race Client", email=race_email, password="ExamplePassword123!",
    )
    outcomes = await asyncio.gather(
        service.register_client(race_data),
        service.register_client(race_data),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, User) for outcome in outcomes) == 1
    assert sum(isinstance(outcome, UserAlreadyExistsError) for outcome in outcomes) == 1
    async with session_factory() as session:
        users = (await session.scalars(select(User).where(User.email == race_email))).all()
    assert len(users) == 1


def test_registration_api_against_test_database():
    email = unique_email()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Test Client",
                "email": email.upper(),
                "password": "ExamplePassword123!",
            },
        )
        assert response.status_code == 201
        assert response.json()["email"] == email
        assert response.json()["role"] == "client"
        assert "password_hash" not in response.json()
        assert client.get("/health/db").json() == {
            "status": "ok", "database_user": "fitness_app",
        }
