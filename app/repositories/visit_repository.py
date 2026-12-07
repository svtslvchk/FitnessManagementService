"""Read attendance records created atomically by A's SQL check-in function.

The application role deliberately has no INSERT/UPDATE grants on visits.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import Visit


class VisitRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_booking_id(self, booking_id: UUID) -> Visit | None:
        return await self.session.scalar(
            select(Visit).options(raiseload("*")).where(Visit.booking_id == booking_id)
        )
