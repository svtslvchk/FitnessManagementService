import asyncio
from collections.abc import Callable
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.db.uow import UnitOfWork
from app.exceptions.user import UserAlreadyExistsError, UserNotFoundError
from app.models import User
from app.schemas.user import UserCreateSchema


def _is_email_unique_violation(error: IntegrityError) -> bool:
    pending = [error.orig]
    seen: set[int] = set()
    while pending:
        cause = pending.pop()
        if cause is None or id(cause) in seen:
            continue
        seen.add(id(cause))
        if (
            getattr(cause, "sqlstate", None) == "23505"
            and getattr(cause, "constraint_name", None) == "users_email_key"
        ):
            return True
        pending.extend(
            (getattr(cause, "__cause__", None), getattr(cause, "orig", None))
        )
    return False


class UserService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def register_client(self, data: UserCreateSchema) -> User:
        email = data.email.strip().lower()
        try:
            async with self.uow_factory() as uow:
                assert uow.users is not None
                if await uow.users.get_by_email(email) is not None:
                    raise UserAlreadyExistsError(email)
                user = await uow.users.create(
                    full_name=data.full_name,
                    email=email,
                    password_hash=await asyncio.to_thread(
                        hash_password, data.password),
                    role="client",
                )
                await uow.commit()
                return user
        except IntegrityError as error:
            if _is_email_unique_violation(error):
                raise UserAlreadyExistsError(email) from error
            raise

    async def get_user(self, user_id: UUID) -> User:
        async with self.uow_factory() as uow:
            assert uow.users is not None
            user = await uow.users.get_by_id(user_id)
            if user is None:
                raise UserNotFoundError(user_id)
            uow.detach(user)
            return user
