import asyncio
import secrets
from collections.abc import Callable

from app.core.jwt import create_access_token
from app.core.security import hash_password, verify_password
from app.db.uow import UnitOfWork
from app.exceptions.auth import InactiveUserError, InvalidCredentialsError
from app.models import User
from app.schemas.auth import LoginSchema, TokenSchema


_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


class AuthService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def authenticate_user(self, data: LoginSchema) -> User:
        async with self.uow_factory() as uow:
            assert uow.users is not None
            user = await uow.users.get_by_email(data.email.strip().lower())
            password_hash = user.password_hash if user is not None else _DUMMY_PASSWORD_HASH
            valid_password = await asyncio.to_thread(
                verify_password, data.password, password_hash
            )
            if user is None or not valid_password:
                raise InvalidCredentialsError()
            if not user.is_active:
                raise InactiveUserError()
            uow.detach(user)
            return user

    async def login(self, data: LoginSchema) -> TokenSchema:
        user = await self.authenticate_user(data)
        return TokenSchema(
            access_token=create_access_token(user.id),
            token_type="bearer",
        )
