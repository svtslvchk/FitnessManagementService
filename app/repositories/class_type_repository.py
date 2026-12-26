"""Доступ к таблице class_types через SQLAlchemy без фиксации транзакций в репозитории."""

from collections.abc import Mapping

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import ClassType
from app.schemas.class_type import ClassTypeSortField, ClassTypeSortOrder

_SORT_COLUMNS = {
    "id": ClassType.id,
    "name": ClassType.name,
    "default_duration_minutes": ClassType.default_duration_minutes,
}
_EDITABLE_FIELDS = {"name", "default_duration_minutes", "description"}


def _filters(*, is_active: bool | None, search: str | None) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if is_active is not None:
        conditions.append(ClassType.is_active == is_active)
    if search and (term := search.strip()):
        conditions.append(ClassType.name.icontains(term, autoescape=True))
    return conditions


class ClassTypeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, class_type_id: int) -> ClassType | None:
        return await self.session.scalar(
            select(ClassType).options(raiseload("*")).where(ClassType.id == class_type_id)
        )

    async def get_by_id_for_update(self, class_type_id: int) -> ClassType | None:
        return await self.session.scalar(
            select(ClassType).options(raiseload("*")).where(ClassType.id == class_type_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_by_name(self, name: str) -> ClassType | None:
        return await self.session.scalar(
            select(ClassType).options(raiseload("*")).where(ClassType.name == name)
        )

    async def get_all(
        self, *, is_active: bool | None, search: str | None, limit: int, offset: int,
        sort_by: ClassTypeSortField, sort_order: ClassTypeSortOrder,
    ) -> list[ClassType]:
        column = _SORT_COLUMNS[sort_by]
        order = column.asc() if sort_order == "asc" else column.desc()
        ordering = (order,) if sort_by == "id" else (order, ClassType.id.asc())
        result = await self.session.scalars(
            select(ClassType).options(raiseload("*"))
            .where(*_filters(is_active=is_active, search=search))
            .order_by(*ordering).limit(limit).offset(offset)
        )
        return list(result.all())

    async def count(self, *, is_active: bool | None, search: str | None) -> int:
        return (await self.session.execute(
            select(func.count()).select_from(ClassType)
            .where(*_filters(is_active=is_active, search=search))
        )).scalar_one()

    async def create(
        self, *, name: str, default_duration_minutes: int, description: str | None,
    ) -> ClassType:
        class_type = ClassType(
            name=name,
            default_duration_minutes=default_duration_minutes,
            description=description,
        )
        self.session.add(class_type)
        await self.session.flush()
        return class_type

    async def update(self, class_type: ClassType, changes: Mapping[str, object]) -> None:
        if changes.keys() - _EDITABLE_FIELDS:
            raise ValueError("Only editable class type attributes may be updated")
        for field, value in changes.items():
            setattr(class_type, field, value)
        await self.session.flush()

    async def set_status(self, class_type: ClassType, is_active: bool) -> None:
        class_type.is_active = is_active
        await self.session.flush()
