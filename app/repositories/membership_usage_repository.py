from datetime import datetime
from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.exceptions.membership_usage import VisitCompensationNotAllowedError
from app.models import ClassBooking, ClassSession, Membership, MembershipUsage, Visit
from app.repositories.membership_repository import booked_visits_count
from app.schemas.membership_usage import DebitReason


class MembershipUsageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, usage_id: UUID) -> MembershipUsage | None:
        return await self.session.scalar(
            select(MembershipUsage).options(raiseload("*")).where(MembershipUsage.id == usage_id)
        )

    async def get_by_id_for_update(self, usage_id: UUID) -> MembershipUsage | None:
        return await self.session.scalar(
            select(MembershipUsage).options(raiseload("*")).where(MembershipUsage.id == usage_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_debit_by_booking_id(self, booking_id: UUID) -> MembershipUsage | None:
        return await self.session.scalar(
            select(MembershipUsage).options(raiseload("*")).where(
                MembershipUsage.booking_id == booking_id, MembershipUsage.delta == -1,
            )
        )

    async def get_compensation_by_debit_id(self, usage_id: UUID) -> MembershipUsage | None:
        return await self.session.scalar(
            select(MembershipUsage).options(raiseload("*")).where(
                MembershipUsage.compensates_usage_id == usage_id,
                MembershipUsage.delta == 1,
            )
        )

    async def get_by_membership_id(
        self, membership_id: UUID, *, limit: int = 20, offset: int = 0,
    ) -> list[MembershipUsage]:
        result = await self.session.scalars(
            select(MembershipUsage).options(raiseload("*"))
            .where(MembershipUsage.membership_id == membership_id)
            .order_by(MembershipUsage.created_at.desc(), MembershipUsage.id.desc())
            .limit(limit).offset(offset)
        )
        return list(result.all())

    async def count_booked(self, membership_id: UUID) -> int:
        result = await self.session.execute(select(booked_visits_count(membership_id)))
        return result.scalar_one()

    async def get_balance(self, membership_id: UUID) -> tuple[int, int] | None:
        result = await self.session.execute(
            select(Membership.visits_left, booked_visits_count(Membership.id))
            .where(Membership.id == membership_id)
        )
        row = result.one_or_none()
        return (row[0], row[1]) if row is not None else None

    async def get_booking_references(self, booking_id: UUID) -> tuple[UUID, UUID, UUID] | None:
        result = await self.session.execute(
            select(ClassBooking.user_id, ClassBooking.session_id, ClassBooking.membership_id)
            .where(ClassBooking.id == booking_id)
        )
        row = result.one_or_none()
        return (row[0], row[1], row[2]) if row is not None else None

    async def lock_class_session(self, session_id: UUID) -> bool:
        return await self.get_class_session_for_update(session_id) is not None

    async def get_class_session_for_update(self, session_id: UUID) -> ClassSession | None:
        return await self.session.scalar(
            select(ClassSession).options(raiseload("*")).where(ClassSession.id == session_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_booking_for_update(self, booking_id: UUID) -> ClassBooking | None:
        return await self.session.scalar(
            select(ClassBooking).options(raiseload("*")).where(ClassBooking.id == booking_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def has_visit(self, booking_id: UUID) -> bool:
        return bool(await self.session.scalar(
            select(exists().where(Visit.booking_id == booking_id))
        ))

    async def get_checked_in_at(self, booking_id: UUID) -> datetime | None:
        return await self.session.scalar(select(Visit.checked_in_at).where(Visit.booking_id == booking_id))

    async def create_debit(
        self, *, membership_id: UUID, booking_id: UUID, reason: DebitReason,
    ) -> MembershipUsage:
        usage = MembershipUsage(
            membership_id=membership_id, booking_id=booking_id, delta=-1, reason=reason,
        )
        self.session.add(usage)
        await self.session.flush()
        return usage

    async def create_compensation(self, debit: MembershipUsage) -> MembershipUsage:
        if debit.delta != -1:
            raise VisitCompensationNotAllowedError(debit.id)
        usage = MembershipUsage(
            membership_id=debit.membership_id, booking_id=debit.booking_id, delta=1,
            reason="admin_correction", compensates_usage_id=debit.id,
        )
        self.session.add(usage)
        await self.session.flush()
        return usage
