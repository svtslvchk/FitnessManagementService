from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.db.uow import UnitOfWork
from app.exceptions.membership import MembershipAccessDeniedError, MembershipNotFoundError
from app.exceptions.membership_usage import (
    InsufficientVisitsError,
    MembershipReactivationConflictError,
    MembershipUsageBookingNotFoundError,
    MembershipUsageConflictError,
    MembershipUsageNotFoundError,
    MembershipVisitBalanceIntegrityError,
    VisitAlreadyCompensatedError,
    VisitCompensationNotAllowedError,
    VisitWriteOffNotAllowedError,
)
from app.models import ClassBooking, ClassSession, Membership
from app.repositories.membership_usage_repository import MembershipUsageRepository
from app.schemas.membership_usage import DebitReason, MembershipUsageReadSchema, MembershipVisitBalanceSchema


class MembershipUsageService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    @property
    def _usage(self) -> MembershipUsageRepository:
        if self.uow.membership_usage is None:
            raise RuntimeError("Unit of Work is not active")
        return self.uow.membership_usage

    async def get_balance(self, membership_id: UUID) -> MembershipVisitBalanceSchema:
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
        self, membership_id: UUID, *, limit: int = 20, offset: int = 0,
    ) -> list[MembershipUsageReadSchema]:
        usage = self._usage
        memberships = self.uow.memberships
        assert memberships is not None
        if not 1 <= limit <= 100 or not 0 <= offset <= 2_147_483_647:
            raise ValueError("Invalid history pagination")
        if await memberships.get_by_id(membership_id) is None:
            raise MembershipNotFoundError(membership_id)
        rows = await usage.get_by_membership_id(membership_id, limit=limit, offset=offset)
        return [MembershipUsageReadSchema.model_validate(row) for row in rows]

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
        usage = self._usage
        memberships = self.uow.memberships
        assert memberships is not None
        original = await usage.get_by_id(usage_id)
        if original is None:
            raise MembershipUsageNotFoundError(usage_id)
        if original.delta != -1:
            raise VisitCompensationNotAllowedError(usage_id)

        booking, membership, _ = await self._lock_booking(original.booking_id, admin_id=actor_id)
        debit = await usage.get_by_id_for_update(usage_id)
        if debit is None:
            raise MembershipUsageNotFoundError(usage_id)
        if debit.delta != -1 or debit.booking_id != booking.id or debit.membership_id != membership.id:
            raise VisitCompensationNotAllowedError(usage_id)
        if await usage.get_compensation_by_debit_id(usage_id) is not None:
            raise VisitAlreadyCompensatedError(usage_id)
        if membership.visits_left >= membership.purchased_visit_limit:
            raise VisitCompensationNotAllowedError(usage_id)

        membership_id = membership.id
        credit = await usage.create_compensation(debit)
        membership.visits_left += 1
        try:
            await memberships.synchronize_status(membership, as_of=datetime.now(UTC))
        except IntegrityError as error:
            cause = error.orig
            while cause is not None:
                if (
                    getattr(cause, "sqlstate", None) == "23505"
                    and getattr(cause, "constraint_name", None) == "ux_memberships_one_live_per_user"
                ):
                    raise MembershipReactivationConflictError(membership_id) from error
                cause = cause.__cause__
            raise
        return MembershipUsageReadSchema.model_validate(credit)

    async def _lock_booking(
        self, booking_id: UUID, *, admin_id: UUID | None = None,
    ) -> tuple[ClassBooking, Membership, ClassSession]:
        usage = self._usage
        users, memberships = self.uow.users, self.uow.memberships
        assert users is not None and memberships is not None
        refs = await usage.get_booking_references(booking_id)
        if refs is None:
            raise MembershipUsageBookingNotFoundError(booking_id)
        owner_id, session_id, membership_id = refs

        user_ids = {owner_id} if admin_id is None else {owner_id, admin_id}
        for user_id in sorted(user_ids):
            user = await users.get_by_id_for_update(user_id)
            if user_id == admin_id and (user is None or user.role != "admin" or not user.is_active):
                raise MembershipAccessDeniedError(user_id)
            if user is None:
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
