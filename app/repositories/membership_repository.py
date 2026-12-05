from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, ColumnElement, String, func, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, raiseload

from app.exceptions.membership import MembershipPurchaseUnavailableError
from app.models import Membership
from app.schemas.membership import MembershipStatus
from app.schemas.payment import PaymentMethod


_LIVE_STATUSES = ("active", "frozen")
MembershipWithStatus = tuple[Membership, MembershipStatus]


def booked_visits_count(membership_id: UUID | InstrumentedAttribute[UUID]) -> ColumnElement[int]:
    return func.public.count_membership_bookings(membership_id, type_=BigInteger)


def _effective_status(as_of: datetime) -> ColumnElement[str]:
    return func.public.membership_effective_status(
        Membership.__table__.table_valued(), as_of, type_=String
    )


def _is_in_period(as_of: datetime) -> ColumnElement[bool]:
    return func.public.membership_is_in_period(
        Membership.__table__.table_valued(), as_of, type_=Boolean
    )


def _filters(
    *,
    as_of: datetime,
    user_id: UUID | None,
    plan_id: int | None,
    status: MembershipStatus | None,
    starts_from: datetime | None,
    starts_to: datetime | None,
    expires_from: datetime | None,
    expires_to: datetime | None,
) -> list[ColumnElement[bool]]:
    conditions = []
    if user_id is not None:
        conditions.append(Membership.user_id == user_id)
    if plan_id is not None:
        conditions.append(Membership.plan_id == plan_id)
    if status is not None:
        conditions.append(_effective_status(as_of) == status)
    if starts_from is not None:
        conditions.append(Membership.starts_at >= starts_from)
    if starts_to is not None:
        conditions.append(Membership.starts_at <= starts_to)
    if expires_from is not None:
        conditions.append(Membership.expires_at >= expires_from)
    if expires_to is not None:
        conditions.append(Membership.expires_at <= expires_to)
    return conditions


class MembershipRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, membership_id: UUID) -> Membership | None:
        return await self.session.scalar(
            select(Membership).options(raiseload("*")).where(Membership.id == membership_id)
        )

    async def get_by_id_for_update(self, membership_id: UUID) -> Membership | None:
        return await self.session.scalar(
            select(Membership).options(raiseload("*")).where(Membership.id == membership_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_by_id_with_status(
        self, membership_id: UUID, *, as_of: datetime
    ) -> MembershipWithStatus | None:
        result = await self.session.execute(
            select(Membership, _effective_status(as_of)).options(raiseload("*"))
            .where(Membership.id == membership_id)
        )
        return cast(MembershipWithStatus | None, result.tuples().one_or_none())

    async def get_effective_status(self, membership_id: UUID, *, as_of: datetime) -> MembershipStatus | None:
        result = await self.session.scalar(
            select(_effective_status(as_of)).select_from(Membership)
            .where(Membership.id == membership_id)
        )
        return cast(MembershipStatus | None, result)

    async def is_usable_at(self, membership_id: UUID, *, as_of: datetime) -> bool:
        usable = func.public.membership_is_usable_at(
            Membership.__table__.table_valued(), as_of, type_=Boolean
        )
        return bool(await self.session.scalar(
            select(usable).select_from(Membership).where(Membership.id == membership_id)
        ))

    async def covers_visit_at(self, membership_id: UUID, *, starts_at: datetime) -> bool:
        # A previous class can still be settled after expiry. Its balance is checked separately.
        return bool(await self.session.scalar(
            select(_is_in_period(starts_at) & _effective_status(starts_at).in_(("active", "exhausted")))
            .select_from(Membership).where(Membership.id == membership_id)
        ))

    async def get_live_by_user_id(
        self, user_id: UUID, *, as_of: datetime
    ) -> MembershipWithStatus | None:
        status = _effective_status(as_of)
        result = await self.session.execute(
            select(Membership, status).options(raiseload("*"))
            .where(
                Membership.user_id == user_id,
                Membership.status.in_(_LIVE_STATUSES),
                _is_in_period(as_of),
                status.in_(_LIVE_STATUSES),
            )
        )
        return cast(MembershipWithStatus | None, result.tuples().one_or_none())

    async def get_live_by_user_id_for_update(self, user_id: UUID) -> Membership | None:
        return await self.session.scalar(
            select(Membership).options(raiseload("*"))
            .where(Membership.user_id == user_id, Membership.status.in_(_LIVE_STATUSES))
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_by_user_id(
        self, user_id: UUID, limit: int, offset: int, *, as_of: datetime,
        status: MembershipStatus | None = None,
    ) -> list[MembershipWithStatus]:
        return await self.get_all(
            as_of=as_of, user_id=user_id, status=status, limit=limit, offset=offset
        )

    async def count_by_user_id(
        self, user_id: UUID, *, as_of: datetime, status: MembershipStatus | None = None,
    ) -> int:
        return await self.count(as_of=as_of, user_id=user_id, status=status)

    async def get_all(
        self,
        *,
        as_of: datetime,
        user_id: UUID | None = None,
        plan_id: int | None = None,
        status: MembershipStatus | None = None,
        starts_from: datetime | None = None,
        starts_to: datetime | None = None,
        expires_from: datetime | None = None,
        expires_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[MembershipWithStatus]:
        conditions = _filters(
            as_of=as_of, user_id=user_id, plan_id=plan_id, status=status,
            starts_from=starts_from, starts_to=starts_to, expires_from=expires_from,
            expires_to=expires_to,
        )
        result = await self.session.execute(
            select(Membership, _effective_status(as_of)).options(raiseload("*"))
            .where(*conditions).order_by(Membership.created_at.desc(), Membership.id.desc())
            .limit(limit).offset(offset)
        )
        return cast(list[MembershipWithStatus], list(result.tuples()))

    async def count(
        self,
        *,
        as_of: datetime,
        user_id: UUID | None = None,
        plan_id: int | None = None,
        status: MembershipStatus | None = None,
        starts_from: datetime | None = None,
        starts_to: datetime | None = None,
        expires_from: datetime | None = None,
        expires_to: datetime | None = None,
    ) -> int:
        conditions = _filters(
            as_of=as_of, user_id=user_id, plan_id=plan_id, status=status,
            starts_from=starts_from, starts_to=starts_to, expires_from=expires_from,
            expires_to=expires_to,
        )
        result = await self.session.execute(
            select(func.count()).select_from(Membership).where(*conditions)
        )
        return result.scalar_one()

    async def create(self, membership: Membership) -> Membership:
        self.session.add(membership)
        await self.session.flush()
        return membership

    async def update_status(self, membership: Membership, status: MembershipStatus) -> Membership:
        membership.status = status
        await self.session.flush()
        return membership

    async def synchronize_status(self, membership: Membership, *, as_of: datetime) -> Membership:
        await self.session.flush()
        status = await self.get_effective_status(membership.id, as_of=as_of)
        if status is not None and status != membership.status:
            await self.update_status(membership, status)
        return membership

    async def get_status_sync_candidates(
        self, *, as_of: datetime, limit: int, after: tuple[UUID, UUID] | None = None,
    ) -> list[tuple[UUID, UUID]]:
        query = select(Membership.user_id, Membership.id).where(
            Membership.status.in_(_LIVE_STATUSES),
            _effective_status(as_of) != Membership.status,
        )
        if after is not None:
            query = query.where(tuple_(Membership.user_id, Membership.id) > tuple_(*after))
        result = await self.session.execute(
            query.order_by(Membership.user_id, Membership.id).limit(limit)
        )
        return [(user_id, membership_id) for user_id, membership_id in result]

    async def count_booked(self, membership_id: UUID) -> int:
        result = await self.session.execute(
            select(booked_visits_count(membership_id))
        )
        return result.scalar_one()

    async def has_booked_in_period(
        self, membership_id: UUID, starts_at: datetime, ends_at: datetime
    ) -> bool:
        result = await self.session.execute(
            select(func.public.membership_has_bookings_during(membership_id, starts_at, ends_at))
        )
        return result.scalar_one()

    async def has_visit_debit(self, membership_id: UUID) -> bool:
        result = await self.session.execute(
            select(func.public.membership_has_visit_debit(membership_id))
        )
        return result.scalar_one()

    async def purchase(
        self, user_id: UUID, plan_id: int, payment_method: PaymentMethod
    ) -> tuple[UUID, UUID]:
        can_purchase = await self.session.scalar(text(
            "SELECT pg_catalog.has_function_privilege("
            "pg_catalog.to_regprocedure('public.purchase_membership(uuid,bigint,text)'), "
            "'EXECUTE')"
        ))
        if not can_purchase:
            raise MembershipPurchaseUnavailableError()
        result = await self.session.execute(
            text(
                "SELECT membership_id, payment_id FROM public.purchase_membership("
                "CAST(:user_id AS uuid), CAST(:plan_id AS bigint), CAST(:payment_method AS text))"
            ),
            {"user_id": user_id, "plan_id": plan_id, "payment_method": payment_method},
        )
        membership_id, payment_id = result.one()
        return membership_id, payment_id
