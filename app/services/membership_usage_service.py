from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.uow import UnitOfWork
from app.exceptions.membership import (
    MembershipAccessDeniedError,
    MembershipLifecycleRetryError,
    MembershipNotFoundError,
)
from app.exceptions.membership_usage import (
    InsufficientVisitsError,
    MembershipReactivationConflictError,
    MembershipUsageBookingNotFoundError,
    MembershipUsageConflictError,
    MembershipUsageIntegrityError,
    MembershipUsageNotFoundError,
    MembershipVisitBalanceIntegrityError,
    MembershipVisitCreditNotAllowedError,
    VisitCompensationNotAllowedError,
    VisitWriteOffNotAllowedError,
)
from app.models import ClassBooking, ClassSession, Membership, User
from app.repositories.membership_usage_repository import MembershipUsageRepository
from app.schemas.membership_usage import (
    DebitReason,
    MembershipUsageListSchema,
    MembershipUsageReadSchema,
    MembershipVisitBalanceSchema,
)


_COMPENSATION_ERRORS = {
    "FM111": MembershipNotFoundError,
    "FM112": MembershipAccessDeniedError,
    "FM121": MembershipUsageNotFoundError,
    "FM122": VisitCompensationNotAllowedError,
    "FM123": MembershipUsageIntegrityError,
    "FM124": MembershipVisitCreditNotAllowedError,
    "40P01": MembershipLifecycleRetryError,
    "40001": MembershipLifecycleRetryError,
}


class MembershipUsageService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    @property
    def _usage(self) -> MembershipUsageRepository:
        if self.uow.membership_usage is None:
            raise RuntimeError("Unit of Work is not active")
        return self.uow.membership_usage

    async def get_balance(
        self, membership_id: UUID, *, actor: User | None = None,
    ) -> MembershipVisitBalanceSchema:
        if actor is not None:
            await self._require_membership(membership_id, actor)
        balance = await self._usage.get_balance(membership_id)
        if balance is None:
            raise MembershipNotFoundError(membership_id)
        visits_left, reserved_visits = balance
        available_visits = visits_left - reserved_visits
        if available_visits < 0:
            raise MembershipVisitBalanceIntegrityError(membership_id, visits_left, reserved_visits)
        return MembershipVisitBalanceSchema(
            visits_left=visits_left,
            reserved_visits=reserved_visits,
            available_visits=available_visits,
        )

    async def get_available_visits(self, membership_id: UUID) -> int:
        return (await self.get_balance(membership_id)).available_visits

    async def get_usage_history(
        self, membership_id: UUID, *, limit: int = 20, offset: int = 0, actor: User | None = None,
    ) -> list[MembershipUsageReadSchema]:
        usage = self._usage
        if not 1 <= limit <= 100 or not 0 <= offset <= 2_147_483_647:
            raise ValueError("Invalid history pagination")
        await self._require_membership(membership_id, actor)
        rows = await usage.get_by_membership_id(membership_id, limit=limit, offset=offset)
        return [MembershipUsageReadSchema.model_validate(row) for row in rows]

    async def get_usage_history_page(
        self, membership_id: UUID, *, actor: User, limit: int = 20, offset: int = 0,
    ) -> MembershipUsageListSchema:
        items = await self.get_usage_history(membership_id, actor=actor, limit=limit, offset=offset)
        return MembershipUsageListSchema(
            items=items, total=await self._usage.count_by_membership_id(membership_id),
            limit=limit, offset=offset,
        )

    async def _require_membership(self, membership_id: UUID, actor: User | None) -> None:
        memberships = self.uow.memberships
        assert memberships is not None
        membership = await memberships.get_by_id(membership_id)
        if membership is None:
            raise MembershipNotFoundError(membership_id)
        if actor is not None and actor.role != "admin" and (
            actor.role != "client" or membership.user_id != actor.id
        ):
            raise MembershipAccessDeniedError(membership_id)

    async def write_off_visit(self, booking_id: UUID) -> MembershipUsageReadSchema:
        usage = self._usage
        memberships = self.uow.memberships
        assert memberships is not None
        booking, membership, class_session = await self._lock_booking(booking_id)
        if booking.status not in ("attended", "no_show"):
            raise VisitWriteOffNotAllowedError(booking_id)
        checked_in_at = await usage.get_checked_in_at(booking_id)
        reason: DebitReason
        if booking.status == "attended":
            if checked_in_at is None:
                raise VisitWriteOffNotAllowedError(booking_id)
            reason = "check_in"
        else:
            if checked_in_at is not None:
                raise VisitWriteOffNotAllowedError(booking_id)
            reason = "no_show"

        existing = await usage.get_debit_by_booking_id(booking_id)
        if existing is not None:
            if existing.reason != reason or existing.membership_id != membership.id:
                raise VisitWriteOffNotAllowedError(booking_id)
            return MembershipUsageReadSchema.model_validate(existing)

        now = datetime.now(UTC)
        if class_session.status == "cancelled":
            raise VisitWriteOffNotAllowedError(booking_id)
        if checked_in_at is not None:
            if not class_session.starts_at - timedelta(minutes=15) <= checked_in_at <= class_session.ends_at:
                raise VisitWriteOffNotAllowedError(booking_id)
        elif now <= class_session.ends_at:
            raise VisitWriteOffNotAllowedError(booking_id)
        if not await memberships.covers_visit_at(membership.id, starts_at=class_session.starts_at):
            raise VisitWriteOffNotAllowedError(booking_id)
        if membership.visits_left <= 0:
            raise InsufficientVisitsError(membership.id)
        remaining_visits = membership.visits_left - 1
        if remaining_visits < await usage.count_booked(membership.id):
            raise InsufficientVisitsError(membership.id)

        membership.visits_left = remaining_visits
        debit = await usage.create_debit(
            membership_id=membership.id, booking_id=booking_id, reason=reason,
        )
        await memberships.synchronize_status(membership, as_of=now)
        return MembershipUsageReadSchema.model_validate(debit)

    async def compensate_visit(self, usage_id: UUID, actor_id: UUID) -> MembershipUsageReadSchema:
        try:
            credit = await self._usage.compensate_visit(usage_id, actor_id)
        except DBAPIError as error:
            cause = error.orig
            while cause is not None:
                sqlstate = getattr(cause, "sqlstate", None)
                if error_type := _COMPENSATION_ERRORS.get(sqlstate):
                    raise error_type(usage_id) from error
                if (
                    sqlstate == "23505"
                    and getattr(cause, "constraint_name", None) == "ux_memberships_one_live_per_user"
                ):
                    raise MembershipReactivationConflictError(usage_id) from error
                cause = cause.__cause__
            if isinstance(error, IntegrityError):
                raise MembershipUsageIntegrityError(usage_id) from error
            raise
        return MembershipUsageReadSchema.model_validate(credit)

    async def _lock_booking(self, booking_id: UUID) -> tuple[ClassBooking, Membership, ClassSession]:
        usage = self._usage
        users, memberships = self.uow.users, self.uow.memberships
        assert users is not None and memberships is not None
        refs = await usage.get_booking_references(booking_id)
        if refs is None:
            raise MembershipUsageBookingNotFoundError(booking_id)
        owner_id, session_id, membership_id = refs

        if await users.get_by_id_for_update(owner_id) is None:
            raise MembershipUsageConflictError(booking_id)
        class_session = await usage.get_class_session_for_update(session_id)
        if class_session is None:
            raise MembershipUsageConflictError(booking_id)
        membership = await memberships.get_by_id_for_update(membership_id)
        if membership is None:
            raise MembershipNotFoundError(membership_id)
        booking = await usage.get_booking_for_update(booking_id)
        if booking is None:
            raise MembershipUsageBookingNotFoundError(booking_id)
        if (
            (booking.user_id, booking.session_id, booking.membership_id) != refs
            or membership.user_id != owner_id
        ):
            raise MembershipUsageConflictError(booking_id)
        return booking, membership, class_session
