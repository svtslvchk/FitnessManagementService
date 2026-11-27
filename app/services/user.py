import asyncio
from collections.abc import Callable
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.db.uow import UnitOfWork
from app.exceptions.auth import InactiveUserError
from app.exceptions.user import SelfDeactivationError, UserAlreadyExistsError, UserNotFoundError
from app.models import User
from app.schemas.user import (
    TrainerAccountCreateSchema,
    UserCreateSchema,
    UserListSchema,
    UserReadSchema,
    UserRole,
    UserSortField,
    UserSortOrder,
    UserUpdateSchema,
)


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
        return await self._create_account(data, role="client")

    async def create_trainer_account(self, data: TrainerAccountCreateSchema) -> User:
        return await self._create_account(data, role="trainer")

    async def _create_account(self, data: UserCreateSchema, *, role: UserRole) -> User:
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
                    role=role,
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

    async def get_users(
        self,
        *,
        role: UserRole | None = None,
        is_active: bool | None = None,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_by: UserSortField = "created_at",
        sort_order: UserSortOrder = "desc",
    ) -> UserListSchema:
        async with self.uow_factory() as uow:
            assert uow.users is not None
            users = await uow.users.get_all(
                role=role, is_active=is_active, search=search, limit=limit,
                offset=offset, sort_by=sort_by, sort_order=sort_order,
            )
            total = await uow.users.count(role=role, is_active=is_active, search=search)
            return UserListSchema(
                items=[UserReadSchema.model_validate(user) for user in users],
                total=total,
                limit=limit,
                offset=offset,
            )

    async def update_current_user(self, user_id: UUID, data: UserUpdateSchema) -> User:
        async with self.uow_factory() as uow:
            assert uow.users is not None
            user = await uow.users.get_by_id_for_update(user_id)
            if user is None:
                raise UserNotFoundError(user_id)
            if not user.is_active:
                raise InactiveUserError()
            await uow.users.update(user, full_name=data.full_name)
            await uow.commit()
            return user

    async def update_user_status(
        self, admin_id: UUID, user_id: UUID, is_active: bool
    ) -> User:
        async with self.uow_factory() as uow:
            assert uow.users is not None
            user = await uow.users.get_by_id_for_update(user_id)
            if user is None:
                raise UserNotFoundError(user_id)
            if admin_id == user_id and not is_active:
                raise SelfDeactivationError(user_id)
            await uow.users.update(user, is_active=is_active)
            await uow.commit()
            return user
