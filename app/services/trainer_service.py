"""Бизнес-операции с профилями тренеров. Учётные записи создаёт модуль пользователей."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.db.uow import UnitOfWork
from app.exceptions.trainer import (
    InactiveTrainerAccountError,
    InvalidTrainerAccountError,
    TrainerAlreadyExistsError,
    TrainerNotFoundError,
)
from app.exceptions.user import UserNotFoundError
from app.models import Trainer, User
from app.schemas.trainer import (
    TrainerCreateSchema, TrainerListSchema, TrainerReadSchema,
    TrainerSortField, TrainerSortOrder, TrainerUpdateSchema,
)


def _trainer_row(trainer: Trainer | None, user_id: UUID) -> Trainer:
    if trainer is None:
        raise TrainerNotFoundError(user_id)
    return trainer


def _read(trainer: Trainer, user: User) -> TrainerReadSchema:
    return TrainerReadSchema(
        user_id=trainer.user_id,
        full_name=user.full_name,
        bio=trainer.bio,
        experience_years=trainer.experience_years,
        is_available=trainer.is_available,
        account_is_active=user.is_active,
    )


def _unique_trainer_violation(error: IntegrityError) -> bool:
    pending: list[object] = [error.orig]
    seen: set[int] = set()
    while pending:
        cause = pending.pop()
        if cause is None or id(cause) in seen:
            continue
        seen.add(id(cause))
        if (
            getattr(cause, "sqlstate", None) == "23505"
            and getattr(cause, "constraint_name", None) == "trainers_pkey"
        ):
            return True
        pending.extend((getattr(cause, "__cause__", None), getattr(cause, "orig", None)))
    return False


class TrainerService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def create_trainer(self, data: TrainerCreateSchema) -> TrainerReadSchema:
        try:
            async with self.uow_factory() as uow:
                assert uow.users is not None and uow.trainers is not None
                # Пользователь блокируется первым в общем порядке блокировок.
                user = await uow.users.get_by_id_for_update(data.user_id)
                if user is None:
                    raise UserNotFoundError(data.user_id)
                if user.role != "trainer":
                    raise InvalidTrainerAccountError(data.user_id)
                if not user.is_active:
                    raise InactiveTrainerAccountError(data.user_id)
                if await uow.trainers.get_by_id_for_update(data.user_id) is not None:
                    raise TrainerAlreadyExistsError(data.user_id)
                trainer = await uow.trainers.create(**data.model_dump())
                result = _read(trainer, user)
                await uow.commit()
                return result
        except IntegrityError as error:
            if _unique_trainer_violation(error):
                raise TrainerAlreadyExistsError(data.user_id) from error
            raise

    async def get_trainer(
        self, user_id: UUID, *, include_unavailable: bool = False,
    ) -> TrainerReadSchema:
        async with self.uow_factory() as uow:
            assert uow.trainers is not None
            trainer = _trainer_row(await uow.trainers.get_by_id(user_id), user_id)
            user = trainer.user
            if not include_unavailable and (not trainer.is_available or not user.is_active):
                raise TrainerNotFoundError(user_id)
            return _read(trainer, user)

    async def list_trainers(
        self, *, include_unavailable: bool = False,
        is_available: bool | None = None, search: str | None = None,
        limit: int = 20, offset: int = 0,
        sort_by: TrainerSortField = "full_name", sort_order: TrainerSortOrder = "asc",
    ) -> TrainerListSchema:
        if not include_unavailable and is_available is False:
            return TrainerListSchema(items=[], total=0, limit=limit, offset=offset)
        available_filter = is_available if include_unavailable else True
        account_filter = None if include_unavailable else True
        async with self.uow_factory() as uow:
            assert uow.trainers is not None
            trainers = await uow.trainers.get_all(
                is_available=available_filter, account_is_active=account_filter,
                search=search, limit=limit, offset=offset,
                sort_by=sort_by, sort_order=sort_order,
            )
            total = await uow.trainers.count(
                is_available=available_filter, account_is_active=account_filter,
                search=search,
            )
            return TrainerListSchema(
                items=[_read(trainer, trainer.user) for trainer in trainers],
                total=total, limit=limit, offset=offset,
            )

    async def update_trainer(
        self, user_id: UUID, data: TrainerUpdateSchema,
    ) -> TrainerReadSchema:
        changes = data.model_dump(exclude_unset=True)
        async with self.uow_factory() as uow:
            assert uow.users is not None and uow.trainers is not None
            user = await uow.users.get_by_id_for_update(user_id)
            if user is None:
                raise TrainerNotFoundError(user_id)
            trainer = _trainer_row(await uow.trainers.get_by_id_for_update(user_id), user_id)
            if changes:
                await uow.trainers.update(trainer, changes)
            result = _read(trainer, user)
            await uow.commit()
            return result

    async def set_trainer_availability(
        self, user_id: UUID, *, is_available: bool,
    ) -> TrainerReadSchema:
        async with self.uow_factory() as uow:
            assert uow.users is not None and uow.trainers is not None
            user = await uow.users.get_by_id_for_update(user_id)
            if user is None:
                raise TrainerNotFoundError(user_id)
            trainer = _trainer_row(await uow.trainers.get_by_id_for_update(user_id), user_id)
            if is_available and not user.is_active:
                raise InactiveTrainerAccountError(user_id)
            if trainer.is_available != is_available:
                await uow.trainers.set_availability(trainer, is_available)
            result = _read(trainer, user)
            await uow.commit()
            return result
