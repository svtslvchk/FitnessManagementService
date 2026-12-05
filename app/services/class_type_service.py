"""Use cases and business rules for class types."""

from collections.abc import Callable

from sqlalchemy.exc import IntegrityError

from app.db.uow import UnitOfWork
from app.exceptions.class_type import ClassTypeAlreadyExistsError, ClassTypeNotFoundError
from app.models import ClassType
from app.schemas.class_type import (
    ClassTypeCreateSchema, ClassTypeListSchema, ClassTypeReadSchema,
    ClassTypeSortField, ClassTypeSortOrder, ClassTypeUpdateSchema,
)


def _is_class_type_name_unique_violation(error: IntegrityError) -> bool:
    current: BaseException | None = error.orig
    while current is not None:
        if (
            getattr(current, "sqlstate", None) == "23505"
            and getattr(current, "constraint_name", None) == "class_types_name_key"
        ):
            return True
        current = current.__cause__
    return False


def _existing_class_type(class_type: ClassType | None, class_type_id: int) -> ClassType:
    if class_type is None:
        raise ClassTypeNotFoundError(class_type_id)
    return class_type


class ClassTypeService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def create_class_type(self, data: ClassTypeCreateSchema) -> ClassTypeReadSchema:
        try:
            async with self.uow_factory() as uow:
                repo = uow.class_types
                assert repo is not None
                if await repo.get_by_name(data.name) is not None:
                    raise ClassTypeAlreadyExistsError(data.name)
                class_type = await repo.create(**data.model_dump())
                result = ClassTypeReadSchema.model_validate(class_type)
                await uow.commit()
                return result
        except IntegrityError as error:
            if _is_class_type_name_unique_violation(error):
                raise ClassTypeAlreadyExistsError(data.name) from error
            raise

    async def get_class_type(
        self, class_type_id: int, *, include_inactive: bool = False,
    ) -> ClassTypeReadSchema:
        async with self.uow_factory() as uow:
            repo = uow.class_types
            assert repo is not None
            class_type = _existing_class_type(await repo.get_by_id(class_type_id), class_type_id)
            if not class_type.is_active and not include_inactive:
                raise ClassTypeNotFoundError(class_type_id)
            return ClassTypeReadSchema.model_validate(class_type)

    async def list_class_types(
        self, *, include_inactive: bool = False, is_active: bool | None = None,
        search: str | None = None, limit: int = 20, offset: int = 0,
        sort_by: ClassTypeSortField = "id", sort_order: ClassTypeSortOrder = "asc",
    ) -> ClassTypeListSchema:
        if not include_inactive and is_active is False:
            return ClassTypeListSchema(items=[], total=0, limit=limit, offset=offset)
        active_filter = is_active if include_inactive else True
        async with self.uow_factory() as uow:
            repo = uow.class_types
            assert repo is not None
            items = await repo.get_all(
                is_active=active_filter, search=search, limit=limit, offset=offset,
                sort_by=sort_by, sort_order=sort_order,
            )
            total = await repo.count(is_active=active_filter, search=search)
            return ClassTypeListSchema(
                items=[ClassTypeReadSchema.model_validate(item) for item in items],
                total=total, limit=limit, offset=offset,
            )

    async def update_class_type(
        self, class_type_id: int, data: ClassTypeUpdateSchema,
    ) -> ClassTypeReadSchema:
        changes = data.model_dump(exclude_unset=True)
        try:
            async with self.uow_factory() as uow:
                repo = uow.class_types
                assert repo is not None
                class_type = _existing_class_type(
                    await repo.get_by_id_for_update(class_type_id), class_type_id,
                )
                name = changes.get("name")
                if name is not None and name != class_type.name:
                    duplicate = await repo.get_by_name(name)
                    if duplicate is not None and duplicate.id != class_type.id:
                        raise ClassTypeAlreadyExistsError(name)
                if changes:
                    await repo.update(class_type, changes)
                result = ClassTypeReadSchema.model_validate(class_type)
                await uow.commit()
                return result
        except IntegrityError as error:
            if _is_class_type_name_unique_violation(error):
                raise ClassTypeAlreadyExistsError(changes.get("name")) from error
            raise

    async def set_class_type_status(
        self, class_type_id: int, *, is_active: bool,
    ) -> ClassTypeReadSchema:
        async with self.uow_factory() as uow:
            repo = uow.class_types
            assert repo is not None
            class_type = _existing_class_type(
                await repo.get_by_id_for_update(class_type_id), class_type_id,
            )
            if class_type.is_active != is_active:
                await repo.set_status(class_type, is_active)
            result = ClassTypeReadSchema.model_validate(class_type)
            await uow.commit()
            return result
