from contextlib import contextmanager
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
from app.models import User
from app.repositories.membership_usage_repository import MembershipUsageRepository
from app.schemas.membership_usage import (
    MembershipUsageListSchema,
    MembershipUsageReadSchema,
    MembershipVisitBalanceSchema,
)


_USAGE_SQL_ERRORS = {
    "FM111": MembershipNotFoundError,
    "FM112": MembershipAccessDeniedError,
    "FM121": MembershipUsageNotFoundError,
    "FM122": VisitCompensationNotAllowedError,
    "FM123": MembershipUsageIntegrityError,
    "FM124": MembershipVisitCreditNotAllowedError,
    "FM125": MembershipUsageBookingNotFoundError,
    "FM126": MembershipUsageConflictError,
    "FM127": VisitWriteOffNotAllowedError,
    "FM128": InsufficientVisitsError,
    "40P01": MembershipLifecycleRetryError,
    "40001": MembershipLifecycleRetryError,
}


@contextmanager
def _translate_usage_errors(record_id: UUID):
    try:
        yield
    except DBAPIError as error:
        cause = error.orig
        while cause is not None:
            sqlstate = getattr(cause, "sqlstate", None)
            if error_type := _USAGE_SQL_ERRORS.get(sqlstate):
                raise error_type(record_id) from error
            if (
                sqlstate == "23505"
                and getattr(cause, "constraint_name", None) == "ux_memberships_one_live_per_user"
            ):
                raise MembershipReactivationConflictError(record_id) from error
            cause = cause.__cause__
        if isinstance(error, IntegrityError):
            raise MembershipUsageIntegrityError(record_id) from error
        raise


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
        with _translate_usage_errors(booking_id):
            debit = await self._usage.write_off_visit(booking_id)
        return MembershipUsageReadSchema.model_validate(debit)

    async def register_check_in(self, booking_id: UUID, actor_id: UUID) -> MembershipUsageReadSchema:
        with _translate_usage_errors(booking_id):
            debit = await self._usage.register_check_in(booking_id, actor_id)
        return MembershipUsageReadSchema.model_validate(debit)

    async def compensate_visit(self, usage_id: UUID, actor_id: UUID) -> MembershipUsageReadSchema:
        with _translate_usage_errors(usage_id):
            credit = await self._usage.compensate_visit(usage_id, actor_id)
        return MembershipUsageReadSchema.model_validate(credit)
