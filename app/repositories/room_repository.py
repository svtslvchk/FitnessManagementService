"""Доступ к таблице rooms через SQLAlchemy без фиксации транзакций в репозитории."""

from collections.abc import Mapping

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import ClassSession, Room
from app.schemas.room import RoomSortField, RoomSortOrder

_SORT_COLUMNS = {
    "id": Room.id,
    "name": Room.name,
    "capacity": Room.capacity,
}
_EDITABLE_FIELDS = {"name", "capacity", "description"}


def _filters(*, is_active: bool | None, search: str | None) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if is_active is not None:
        conditions.append(Room.is_active == is_active)
    if search and (term := search.strip()):
        conditions.append(Room.name.icontains(term, autoescape=True))
    return conditions


class RoomRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, room_id: int) -> Room | None:
        return await self.session.scalar(
            select(Room).options(raiseload("*")).where(Room.id == room_id)
        )

    async def get_by_id_for_update(self, room_id: int) -> Room | None:
        return await self.session.scalar(
            select(Room).options(raiseload("*")).where(Room.id == room_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_by_name(self, name: str) -> Room | None:
        return await self.session.scalar(
            select(Room).options(raiseload("*")).where(Room.name == name)
        )

    async def get_all(
        self,
        *,
        is_active: bool | None,
        search: str | None,
        limit: int,
        offset: int,
        sort_by: RoomSortField,
        sort_order: RoomSortOrder,
    ) -> list[Room]:
        column = _SORT_COLUMNS[sort_by]
        order = column.asc() if sort_order == "asc" else column.desc()
        ordering = (order,) if sort_by == "id" else (order, Room.id.asc())
        result = await self.session.scalars(
            select(Room).options(raiseload("*"))
            .where(*_filters(is_active=is_active, search=search))
            .order_by(*ordering).limit(limit).offset(offset)
        )
        return list(result.all())

    async def count(self, *, is_active: bool | None, search: str | None) -> int:
        return (await self.session.execute(
            select(func.count()).select_from(Room)
            .where(*_filters(is_active=is_active, search=search))
        )).scalar_one()

    async def create(self, *, name: str, capacity: int, description: str | None) -> Room:
        room = Room(name=name, capacity=capacity, description=description)
        self.session.add(room)
        await self.session.flush()
        return room

    async def update(self, room: Room, changes: Mapping[str, object]) -> None:
        if changes.keys() - _EDITABLE_FIELDS:
            raise ValueError("Only editable room attributes may be updated")
        for field, value in changes.items():
            setattr(room, field, value)
        await self.session.flush()

    async def set_status(self, room: Room, is_active: bool) -> None:
        room.is_active = is_active
        await self.session.flush()

    async def max_future_session_capacity(self, room_id: int) -> int | None:
        """Максимальная вместимость будущих занятий в зале без учёта отменённых занятий."""
        return await self.session.scalar(
            select(func.max(ClassSession.capacity)).where(
                ClassSession.room_id == room_id,
                ClassSession.starts_at > func.now(),
                ClassSession.status != "cancelled",
            )
        )
