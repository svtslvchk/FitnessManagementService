"""SQLAlchemy persistence for class sessions; no commits here."""

from collections.abc import Mapping
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import ClassBooking, ClassSession
from app.schemas.class_session import SessionSortOrder, SessionStatus

_EDITABLE_FIELDS = {"class_type_id", "trainer_id", "room_id", "starts_at", "ends_at", "capacity"}


def _conditions(
    *, status: SessionStatus | None, trainer_id: UUID | None,
    room_id: int | None, class_type_id: int | None,
    starts_from: datetime | None, starts_before: datetime | None,
) -> list[ColumnElement[bool]]:
    result: list[ColumnElement[bool]] = []
    if status is not None:
        result.append(ClassSession.status == status)
    if trainer_id is not None:
        result.append(ClassSession.trainer_id == trainer_id)
    if room_id is not None:
        result.append(ClassSession.room_id == room_id)
    if class_type_id is not None:
        result.append(ClassSession.class_type_id == class_type_id)
    if starts_from is not None:
        result.append(ClassSession.starts_at >= starts_from)
    if starts_before is not None:
        result.append(ClassSession.starts_at < starts_before)
    return result


class ClassSessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, session_id: UUID) -> ClassSession | None:
        return await self.session.scalar(
            select(ClassSession).options(raiseload("*"))
            .where(ClassSession.id == session_id)
        )

    async def get_by_id_for_update(self, session_id: UUID) -> ClassSession | None:
        return await self.session.scalar(
            select(ClassSession).options(raiseload("*"))
            .where(ClassSession.id == session_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_all(
        self, *, status: SessionStatus | None, trainer_id: UUID | None,
        room_id: int | None, class_type_id: int | None,
        starts_from: datetime | None, starts_before: datetime | None,
        limit: int, offset: int, sort_order: SessionSortOrder,
    ) -> list[ClassSession]:
        order = (ClassSession.starts_at.asc() if sort_order == "asc"
                 else ClassSession.starts_at.desc())
        result = await self.session.scalars(
            select(ClassSession).options(raiseload("*"))
            .where(*_conditions(
                status=status, trainer_id=trainer_id, room_id=room_id,
                class_type_id=class_type_id,
                starts_from=starts_from, starts_before=starts_before,
            ))
            .order_by(order, ClassSession.id.asc()).limit(limit).offset(offset)
        )
        return list(result.all())

    async def count(
        self, *, status: SessionStatus | None, trainer_id: UUID | None,
        room_id: int | None, class_type_id: int | None,
        starts_from: datetime | None, starts_before: datetime | None,
    ) -> int:
        return (await self.session.execute(
            select(func.count()).select_from(ClassSession)
            .where(*_conditions(
                status=status, trainer_id=trainer_id, room_id=room_id,
                class_type_id=class_type_id,
                starts_from=starts_from, starts_before=starts_before,
            ))
        )).scalar_one()

    async def create(
        self, *, class_type_id: int, trainer_id: UUID, room_id: int,
        starts_at: datetime, ends_at: datetime, capacity: int,
    ) -> ClassSession:
        item = ClassSession(
            class_type_id=class_type_id, trainer_id=trainer_id, room_id=room_id,
            starts_at=starts_at, ends_at=ends_at, capacity=capacity, status="scheduled",
        )
        self.session.add(item)
        await self.session.flush()
        return item

    async def update(self, item: ClassSession, changes: Mapping[str, object]) -> None:
        if changes.keys() - _EDITABLE_FIELDS:
            raise ValueError("Only schedule fields are editable")
        for field, value in changes.items():
            setattr(item, field, value)
        await self.session.flush()

    async def cancel(self, item: ClassSession) -> None:
        item.status = "cancelled"
        await self.session.flush()

    async def has_any_bookings(self, session_id: UUID) -> bool:
        # Any historical booking blocks editing until the coordinated booking
        # cancellation / attendance logic is implemented by the next modules.
        found = await self.session.scalar(
            select(ClassBooking.id).where(ClassBooking.session_id == session_id).limit(1)
        )
        return found is not None
