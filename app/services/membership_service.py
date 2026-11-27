from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.exc import DBAPIError

from app.db.uow import UnitOfWork
from app.exceptions.membership import (
    ActiveMembershipAlreadyExistsError,
    MembershipAccessDeniedError,
    MembershipNotFoundError,
)
from app.exceptions.membership_plan import MembershipPlanInactiveError, MembershipPlanNotFoundError
from app.repositories.membership_repository import MembershipWithStatus
from app.schemas.membership import (
    MembershipListSchema,
    MembershipPurchaseResultSchema,
    MembershipPurchaseSchema,
    MembershipReadSchema,
    MembershipStatus,
)
from app.schemas.payment import PaymentReadSchema


_PURCHASE_ERRORS = {
    "FM101": MembershipAccessDeniedError,
    "FM102": MembershipPlanNotFoundError,
    "FM103": MembershipPlanInactiveError,
    "FM104": ActiveMembershipAlreadyExistsError,
}


def _purchase_error(error: DBAPIError) -> Exception | None:
    cause = error.orig
    while cause is not None:
        sqlstate = getattr(cause, "sqlstate", None)
        if error_type := _PURCHASE_ERRORS.get(sqlstate):
            return error_type()
        if (
            sqlstate == "23505"
            and getattr(cause, "constraint_name", None) == "ux_memberships_one_live_per_user"
        ):
            return ActiveMembershipAlreadyExistsError()
        cause = cause.__cause__
    return None


def _membership_read(row: MembershipWithStatus) -> MembershipReadSchema:
    membership, effective_status = row
    return MembershipReadSchema.model_validate(membership).model_copy(
        update={"status": effective_status}
    )


class MembershipService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def purchase_membership(
        self, user_id: UUID, data: MembershipPurchaseSchema
    ) -> MembershipPurchaseResultSchema:
        try:
            async with self.uow_factory() as uow:
                memberships, payments = uow.memberships, uow.payments
                assert memberships is not None and payments is not None
                membership_id, payment_id = await memberships.purchase(
                    user_id, data.plan_id, data.payment_method
                )
                membership = await memberships.get_by_id(membership_id)
                payment = await payments.get_by_id(payment_id)
                if (
                    membership is None or membership.user_id != user_id
                    or membership.plan_id != data.plan_id or payment is None
                    or payment.membership_id != membership.id
                    or payment.operation != "purchase" or payment.status != "succeeded"
                    or payment.amount != membership.purchased_price
                    or payment.method != data.payment_method
                ):
                    raise RuntimeError("Unexpected result from purchase_membership")
                result = MembershipPurchaseResultSchema(
                    membership=MembershipReadSchema.model_validate(membership),
                    payment=PaymentReadSchema.model_validate(payment),
                )
                await uow.commit()
                return result
        except DBAPIError as error:
            translated = _purchase_error(error)
            if translated is not None:
                raise translated from error
            raise

    async def get_active_membership(self, user_id: UUID) -> MembershipReadSchema:
        async with self.uow_factory() as uow:
            memberships = uow.memberships
            assert memberships is not None
            row = await memberships.get_live_by_user_id(user_id, as_of=datetime.now(UTC))
            if row is None:
                raise MembershipNotFoundError(user_id)
            return _membership_read(row)

    async def get_user_memberships(
        self, user_id: UUID, *, status: MembershipStatus | None = None,
        limit: int = 20, offset: int = 0,
    ) -> MembershipListSchema:
        async with self.uow_factory() as uow:
            memberships = uow.memberships
            assert memberships is not None
            as_of = datetime.now(UTC)
            rows = await memberships.get_by_user_id(
                user_id, limit, offset, as_of=as_of, status=status
            )
            total = await memberships.count_by_user_id(user_id, as_of=as_of, status=status)
            return MembershipListSchema(
                items=[_membership_read(row) for row in rows], total=total,
                limit=limit, offset=offset,
            )

    async def get_membership(
        self, membership_id: UUID, *, user_id: UUID, is_admin: bool = False,
    ) -> MembershipReadSchema:
        async with self.uow_factory() as uow:
            memberships = uow.memberships
            assert memberships is not None
            row = await memberships.get_by_id_with_status(membership_id, as_of=datetime.now(UTC))
            if row is None:
                raise MembershipNotFoundError(membership_id)
            if row[0].user_id != user_id and not is_admin:
                raise MembershipAccessDeniedError(membership_id)
            return _membership_read(row)

    async def get_memberships(
        self, *, user_id: UUID | None = None, plan_id: int | None = None,
        status: MembershipStatus | None = None,
        starts_from: datetime | None = None, starts_to: datetime | None = None,
        expires_from: datetime | None = None, expires_to: datetime | None = None,
        limit: int = 20, offset: int = 0,
    ) -> MembershipListSchema:
        async with self.uow_factory() as uow:
            memberships = uow.memberships
            assert memberships is not None
            criteria = {
                "as_of": datetime.now(UTC), "user_id": user_id, "plan_id": plan_id,
                "status": status, "starts_from": starts_from, "starts_to": starts_to,
                "expires_from": expires_from, "expires_to": expires_to,
            }
            rows = await memberships.get_all(**criteria, limit=limit, offset=offset)
            total = await memberships.count(**criteria)
            return MembershipListSchema(
                items=[_membership_read(row) for row in rows], total=total,
                limit=limit, offset=offset,
            )
