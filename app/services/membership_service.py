from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.exc import DBAPIError

from app.db.uow import UnitOfWork
from app.exceptions.membership import (
    ActiveMembershipAlreadyExistsError,
    MembershipAccessDeniedError,
    MembershipAlreadyRefundedError,
    MembershipFreezeBookingConflictError,
    MembershipFreezeLimitExceededError,
    MembershipFreezePeriodError,
    MembershipLifecycleRetryError,
    MembershipNotActiveError,
    MembershipNotFoundError,
    MembershipRefundNotAllowedError,
)
from app.exceptions.membership_plan import MembershipPlanInactiveError, MembershipPlanNotFoundError
from app.repositories.membership_repository import MembershipWithStatus
from app.schemas.membership import (
    MembershipListSchema,
    MembershipPurchaseResultSchema,
    MembershipPurchaseSchema,
    MembershipReadSchema,
    MembershipRefundResultSchema,
    MembershipStatus,
)
from app.schemas.membership_freeze import (
    MembershipFreezeCreateSchema,
    MembershipFreezeListSchema,
    MembershipFreezeReadSchema,
    MembershipFreezeResultSchema,
)
from app.schemas.payment import PaymentReadSchema


_PURCHASE_ERRORS = {
    "FM101": MembershipAccessDeniedError,
    "FM102": MembershipPlanNotFoundError,
    "FM103": MembershipPlanInactiveError,
    "FM104": ActiveMembershipAlreadyExistsError,
}
_LIFECYCLE_ERRORS = {
    "FM111": MembershipNotFoundError,
    "FM112": MembershipAccessDeniedError,
    "FM113": MembershipNotActiveError,
    "FM114": MembershipFreezeLimitExceededError,
    "FM115": MembershipFreezeBookingConflictError,
    "FM116": MembershipRefundNotAllowedError,
    "FM117": MembershipAlreadyRefundedError,
    "FM118": MembershipFreezePeriodError,
    "40P01": MembershipLifecycleRetryError,
    "40001": MembershipLifecycleRetryError,
}
_LIFECYCLE_CONSTRAINTS = {
    ("23505", "ux_successful_refund_per_membership"): MembershipAlreadyRefundedError,
    ("23P01", "ex_freeze_overlap"): MembershipNotActiveError,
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


def _lifecycle_error(error: DBAPIError) -> Exception | None:
    cause = error.orig
    while cause is not None:
        sqlstate = getattr(cause, "sqlstate", None)
        key = (sqlstate, getattr(cause, "constraint_name", None))
        error_type = _LIFECYCLE_ERRORS.get(sqlstate) or _LIFECYCLE_CONSTRAINTS.get(key)
        if error_type is not None:
            return error_type()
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

    async def freeze_membership(
        self, client_id: UUID, membership_id: UUID, data: MembershipFreezeCreateSchema
    ) -> MembershipFreezeResultSchema:
        try:
            async with self.uow_factory() as uow:
                memberships, freezes = uow.memberships, uow.membership_freezes
                assert memberships is not None and freezes is not None
                freeze_id = await freezes.freeze_membership(client_id, membership_id, data.days_count)
                membership = await memberships.get_by_id(membership_id)
                item = await freezes.get_by_id(freeze_id)
                if (
                    membership is None or membership.user_id != client_id
                    or membership.status != "frozen" or item is None
                    or item.membership_id != membership.id or item.days_count != data.days_count
                ):
                    raise RuntimeError("Unexpected result from freeze_membership")
                result = MembershipFreezeResultSchema(
                    membership=MembershipReadSchema.model_validate(membership),
                    freeze=MembershipFreezeReadSchema.model_validate(item),
                )
                await uow.commit()
                return result
        except DBAPIError as error:
            translated = _lifecycle_error(error)
            if translated is not None:
                raise translated from error
            raise

    async def get_membership_freezes(
        self, membership_id: UUID, *, user_id: UUID, is_admin: bool = False,
        limit: int = 20, offset: int = 0,
    ) -> MembershipFreezeListSchema:
        async with self.uow_factory() as uow:
            memberships, freezes = uow.memberships, uow.membership_freezes
            assert memberships is not None and freezes is not None
            membership = await memberships.get_by_id(membership_id)
            if membership is None:
                raise MembershipNotFoundError(membership_id)
            if membership.user_id != user_id and not is_admin:
                raise MembershipAccessDeniedError(membership_id)
            items = await freezes.get_by_membership_id(membership_id, limit=limit, offset=offset)
            return MembershipFreezeListSchema(
                items=[MembershipFreezeReadSchema.model_validate(item) for item in items],
                total=await freezes.count_by_membership_id(membership_id),
                limit=limit,
                offset=offset,
            )

    async def refund_membership(
        self, admin_id: UUID, membership_id: UUID
    ) -> MembershipRefundResultSchema:
        try:
            async with self.uow_factory() as uow:
                memberships, payments = uow.memberships, uow.payments
                assert memberships is not None and payments is not None
                payment_id = await payments.refund_membership(admin_id, membership_id)
                membership = await memberships.get_by_id(membership_id)
                refund = await payments.get_by_id(payment_id)
                purchase = await payments.get_successful_purchase(membership_id)
                if (
                    membership is None or membership.status != "cancelled" or refund is None
                    or refund.membership_id != membership_id or refund.operation != "refund"
                    or refund.status != "succeeded" or refund.amount != membership.purchased_price
                    or purchase is None or refund.method != purchase.method
                ):
                    raise RuntimeError("Unexpected result from refund_membership")
                result = MembershipRefundResultSchema(
                    membership=MembershipReadSchema.model_validate(membership),
                    payment=PaymentReadSchema.model_validate(refund),
                )
                await uow.commit()
                return result
        except DBAPIError as error:
            translated = _lifecycle_error(error)
            if translated is not None:
                raise translated from error
            raise

    async def synchronize_statuses(self, *, batch_size: int = 100) -> int:
        if not 1 <= batch_size <= 1000:
            raise ValueError("Batch size must be between 1 and 1000")
        as_of = datetime.now(UTC)
        after = None
        changed = 0
        while True:
            async with self.uow_factory() as uow:
                assert uow.memberships is not None
                candidates = await uow.memberships.get_status_sync_candidates(
                    as_of=as_of, limit=batch_size, after=after
                )
            if not candidates:
                return changed
            for user_id, membership_id in candidates:
                changed += await self._synchronize_status(user_id, membership_id)
            after = candidates[-1]

    async def _synchronize_status(self, user_id: UUID, membership_id: UUID) -> bool:
        async with self.uow_factory() as uow:
            users, memberships = uow.users, uow.memberships
            assert users is not None and memberships is not None
            if await users.get_by_id_for_update(user_id) is None:
                return False
            membership = await memberships.get_by_id_for_update(membership_id)
            if (
                membership is None or membership.user_id != user_id
                or membership.status not in ("active", "frozen")
            ):
                return False
            previous = membership.status
            await memberships.synchronize_status(membership, as_of=datetime.now(UTC))
            if membership.status == previous:
                return False
            await uow.commit()
            return True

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
