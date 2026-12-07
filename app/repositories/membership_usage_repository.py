from uuid import UUID

from sqlalchemy import exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.exceptions.membership_usage import MembershipUsageIntegrityError
from app.models import ClassBooking, ClassSession, Membership, MembershipUsage, Visit
from app.repositories.membership_repository import booked_visits_count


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

    async def count_by_membership_id(self, membership_id: UUID) -> int:
        return (await self.session.execute(
            select(func.count(MembershipUsage.id)).where(MembershipUsage.membership_id == membership_id)
        )).scalar_one()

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

    async def write_off_visit(self, booking_id: UUID) -> MembershipUsage:
        await self.session.flush()
        debit_id = (await self.session.execute(text(
            "SELECT public.debit_membership_visit(:booking_id)"
        ), {"booking_id": booking_id})).scalar_one()
        return await self._read_posted_usage(debit_id)

    async def register_check_in(self, booking_id: UUID, actor_id: UUID) -> MembershipUsage:
        await self.session.flush()
        debit_id = (await self.session.execute(text(
            "SELECT public.register_membership_check_in(:booking_id, :actor_id)"
        ), {"booking_id": booking_id, "actor_id": actor_id})).scalar_one()
        booking = self.session.identity_map.get(self.session.identity_key(ClassBooking, booking_id))
        if booking is not None:
            await self.session.refresh(booking, attribute_names=["status"])
        return await self._read_posted_usage(debit_id)

    async def compensate_visit(self, usage_id: UUID, actor_id: UUID) -> MembershipUsage:
        await self.session.flush()
        credit_id = (await self.session.execute(text(
            "SELECT public.compensate_membership_visit(:usage_id, :actor_id)"
        ), {"usage_id": usage_id, "actor_id": actor_id})).scalar_one()
        return await self._read_posted_usage(credit_id)

    async def _read_posted_usage(self, usage_id: UUID) -> MembershipUsage:
        usage = await self.get_by_id(usage_id)
        if usage is None:
            raise MembershipUsageIntegrityError(usage_id)
        membership = self.session.identity_map.get(self.session.identity_key(Membership, usage.membership_id))
        if membership is not None:
            await self.session.refresh(membership, attribute_names=["visits_left", "status"])
        return usage
