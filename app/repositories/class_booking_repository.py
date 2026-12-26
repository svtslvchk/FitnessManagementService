"""Работа с бронированиями. Сервисы устанавливают блокировки в едином порядке."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import ClassBooking, ClassSession
from app.schemas.class_booking import BookingStatus


class ClassBookingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def lock_membership(self, user_id: UUID, membership_id: UUID | None = None) -> UUID | None:
        """Блокировка строки абонемента через функцию БД с ограниченными правами, без выдачи UPDATE.

        Функция выполняется от владельца схемы, устанавливает FOR UPDATE в той же транзакции вызывающего кода и возвращает только UUID.
        """
        return await self.session.scalar(
            text(
                "SELECT public.lock_membership_for_booking("
                "CAST(:user_id AS uuid), CAST(:membership_id AS uuid))"
            ),
            {"user_id": user_id, "membership_id": membership_id},
        )

    async def get_by_id(self, booking_id: UUID) -> ClassBooking | None:
        return await self.session.scalar(
            select(ClassBooking).options(raiseload("*"))
            .where(ClassBooking.id == booking_id)
        )

    async def get_by_id_for_update(self, booking_id: UUID) -> ClassBooking | None:
        return await self.session.scalar(
            select(ClassBooking).options(raiseload("*"))
            .where(ClassBooking.id == booking_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_active_for_user_session(self, user_id: UUID, session_id: UUID) -> ClassBooking | None:
        return await self.session.scalar(
            select(ClassBooking).options(raiseload("*"))
            .where(
                ClassBooking.user_id == user_id,
                ClassBooking.session_id == session_id,
                ClassBooking.status.in_(("booked", "attended", "no_show")),
            )
        )

    async def count_booked_for_session(self, session_id: UUID) -> int:
        return (await self.session.execute(
            select(func.count()).select_from(ClassBooking)
            .where(ClassBooking.session_id == session_id, ClassBooking.status == "booked")
        )).scalar_one()

    async def has_overlapping_booking(
        self, user_id: UUID, *, starts_at: datetime, ends_at: datetime,
    ) -> bool:
        result = await self.session.scalar(
            select(ClassBooking.id).join(ClassSession, ClassSession.id == ClassBooking.session_id)
            .where(
                ClassBooking.user_id == user_id,
                ClassBooking.status == "booked",
                ClassSession.starts_at < ends_at,
                ClassSession.ends_at > starts_at,
            ).limit(1)
        )
        return result is not None

    async def get_booked_for_session(self, session_id: UUID) -> list[ClassBooking]:
        result = await self.session.scalars(
            select(ClassBooking).options(raiseload("*"))
            .where(ClassBooking.session_id == session_id, ClassBooking.status == "booked")
            .order_by(ClassBooking.user_id, ClassBooking.membership_id, ClassBooking.id)
            .execution_options(populate_existing=True)
        )
        return list(result.all())

    @staticmethod
    def _conditions(
        *, user_id: UUID | None, session_id: UUID | None, status: BookingStatus | None,
    ) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if user_id is not None:
            conditions.append(ClassBooking.user_id == user_id)
        if session_id is not None:
            conditions.append(ClassBooking.session_id == session_id)
        if status is not None:
            conditions.append(ClassBooking.status == status)
        return conditions

    async def get_all(
        self, *, user_id: UUID | None = None, session_id: UUID | None = None,
        status: BookingStatus | None = None, limit: int = 20, offset: int = 0,
    ) -> list[ClassBooking]:
        result = await self.session.scalars(
            select(ClassBooking).options(raiseload("*"))
            .where(*self._conditions(user_id=user_id, session_id=session_id, status=status))
            .order_by(ClassBooking.booked_at.desc(), ClassBooking.id.desc())
            .limit(limit).offset(offset)
        )
        return list(result.all())

    async def count(
        self, *, user_id: UUID | None = None, session_id: UUID | None = None,
        status: BookingStatus | None = None,
    ) -> int:
        return (await self.session.execute(
            select(func.count()).select_from(ClassBooking)
            .where(*self._conditions(user_id=user_id, session_id=session_id, status=status))
        )).scalar_one()

    async def create(
        self, *, session_id: UUID, user_id: UUID, membership_id: UUID,
    ) -> ClassBooking:
        row = ClassBooking(
            session_id=session_id, user_id=user_id,
            membership_id=membership_id, status="booked",
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def cancel(self, row: ClassBooking, *, status: Literal["cancelled", "cancelled_by_club"], at: datetime) -> None:
        row.status = status
        row.cancelled_at = at
        await self.session.flush()
