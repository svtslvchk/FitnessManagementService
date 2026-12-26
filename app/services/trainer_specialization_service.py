"""Назначение специализаций без изменения пользователей и истории расписания."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.db.uow import UnitOfWork
from app.exceptions.class_type import ClassTypeNotFoundError
from app.exceptions.trainer import InactiveTrainerAccountError, TrainerNotFoundError
from app.exceptions.trainer_specialization import (
    InactiveClassTypeError,
    TrainerSpecializationAlreadyExistsError,
    TrainerSpecializationInUseError,
    TrainerSpecializationNotFoundError,
)
from app.models import ClassType, TrainerSpecialization
from app.schemas.trainer_specialization import (
    TrainerSpecializationCreateSchema,
    TrainerSpecializationListSchema,
    TrainerSpecializationReadSchema,
)


def _constraint_is(error: IntegrityError, sqlstate: str, constraint: str) -> bool:
    # Исключения asyncpg могут быть вложены в исключения адаптера SQLAlchemy.
    pending: list[object] = [error.orig]
    seen: set[int] = set()
    while pending:
        obj = pending.pop()
        if obj is None or id(obj) in seen:
            continue
        seen.add(id(obj))
        if (
            getattr(obj, "sqlstate", None) == sqlstate
            and getattr(obj, "constraint_name", None) == constraint
        ):
            return True
        pending.extend((getattr(obj, "__cause__", None), getattr(obj, "orig", None)))
    return False


def _read(
    item: TrainerSpecialization, class_type: ClassType,
) -> TrainerSpecializationReadSchema:
    return TrainerSpecializationReadSchema(
        trainer_id=item.trainer_id,
        class_type_id=item.class_type_id,
        class_type_name=class_type.name,
        class_type_is_active=class_type.is_active,
    )


class TrainerSpecializationService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def add_specialization(
        self, trainer_id: UUID, data: TrainerSpecializationCreateSchema,
    ) -> TrainerSpecializationReadSchema:
        try:
            async with self.uow_factory() as uow:
                assert (
                    uow.users is not None and uow.trainers is not None
                    and uow.class_types is not None
                    and uow.trainer_specializations is not None
                )
                # Порядок блокировок: пользователь → тренер → вид занятия → специализация.
                user = await uow.users.get_by_id_for_update(trainer_id)
                if user is None:
                    raise TrainerNotFoundError(trainer_id)
                trainer = await uow.trainers.get_by_id_for_update(trainer_id)
                if trainer is None or user.role != "trainer":
                    raise TrainerNotFoundError(trainer_id)
                if not user.is_active:
                    raise InactiveTrainerAccountError(trainer_id)
                class_type = await uow.class_types.get_by_id_for_update(data.class_type_id)
                if class_type is None:
                    raise ClassTypeNotFoundError(data.class_type_id)
                if not class_type.is_active:
                    raise InactiveClassTypeError(data.class_type_id)
                repo = uow.trainer_specializations
                if await repo.get_by_pair(trainer_id, data.class_type_id) is not None:
                    raise TrainerSpecializationAlreadyExistsError((trainer_id, data.class_type_id))
                item = await repo.create(
                    trainer_id=trainer_id, class_type_id=data.class_type_id,
                )
                result = _read(item, class_type)
                await uow.commit()
                return result
        except IntegrityError as error:
            if _constraint_is(error, "23505", "trainer_specializations_pkey"):
                raise TrainerSpecializationAlreadyExistsError((trainer_id, data.class_type_id)) from error
            raise

    async def list_specializations(
        self, trainer_id: UUID, *, include_inactive: bool = False,
        search: str | None = None, limit: int = 20, offset: int = 0,
    ) -> TrainerSpecializationListSchema:
        async with self.uow_factory() as uow:
            assert uow.trainers is not None and uow.trainer_specializations is not None
            trainer = await uow.trainers.get_by_id(trainer_id)
            if trainer is None:
                raise TrainerNotFoundError(trainer_id)
            if not include_inactive and (
                not trainer.is_available or not trainer.user.is_active
            ):
                raise TrainerNotFoundError(trainer_id)
            repo = uow.trainer_specializations
            items = await repo.get_all_for_trainer(
                trainer_id, active_only=not include_inactive,
                search=search, limit=limit, offset=offset,
            )
            total = await repo.count_for_trainer(
                trainer_id, active_only=not include_inactive, search=search,
            )
            return TrainerSpecializationListSchema(
                items=[_read(link, class_type) for link, class_type in items],
                total=total, limit=limit, offset=offset,
            )

    async def remove_specialization(
        self, trainer_id: UUID, class_type_id: int,
    ) -> None:
        try:
            async with self.uow_factory() as uow:
                assert (
                    uow.users is not None and uow.trainers is not None
                    and uow.trainer_specializations is not None
                )
                # Сначала блокируем пользователя, как и при работе с профилями тренеров.
                user = await uow.users.get_by_id_for_update(trainer_id)
                if user is None:
                    raise TrainerNotFoundError(trainer_id)
                if await uow.trainers.get_by_id_for_update(trainer_id) is None:
                    raise TrainerNotFoundError(trainer_id)
                repo = uow.trainer_specializations
                # Строки пользователя и тренера уже заблокированы; не используем FOR UPDATE
                # для связи, так как у fitness_app есть DELETE, но нет UPDATE.
                link = await repo.get_by_pair(trainer_id, class_type_id)
                if link is None:
                    raise TrainerSpecializationNotFoundError((trainer_id, class_type_id))
                await repo.delete(link)
                await uow.commit()
        except IntegrityError as error:
            # Внешний ключ PostgreSQL с RESTRICT защищает все связанные занятия, включая историю.
            if _constraint_is(error, "23503", "fk_session_trainer_specialization"):
                raise TrainerSpecializationInUseError((trainer_id, class_type_id)) from error
            raise
