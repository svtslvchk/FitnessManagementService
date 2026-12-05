from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from app.db.uow import UnitOfWork
from app.exceptions.payment import PaymentAccessDeniedError, PaymentNotFoundError
from app.schemas.payment import PaymentListSchema, PaymentOperation, PaymentReadSchema, PaymentStatus


class PaymentService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def get_user_payments(
        self, user_id: UUID, *, operation: PaymentOperation | None = None,
        status: PaymentStatus | None = None,
        created_from: datetime | None = None, created_to: datetime | None = None,
        limit: int = 20, offset: int = 0,
    ) -> PaymentListSchema:
        async with self.uow_factory() as uow:
            payments = uow.payments
            assert payments is not None
            filters = {
                "operation": operation, "status": status,
                "created_from": created_from, "created_to": created_to,
            }
            items = await payments.get_by_user_id(user_id, limit, offset, **filters)
            total = await payments.count_by_user_id(user_id, **filters)
            return PaymentListSchema(
                items=[PaymentReadSchema.model_validate(item) for item in items],
                total=total, limit=limit, offset=offset,
            )

    async def get_payment(
        self, payment_id: UUID, *, user_id: UUID, is_admin: bool = False,
    ) -> PaymentReadSchema:
        async with self.uow_factory() as uow:
            payments, memberships = uow.payments, uow.memberships
            assert payments is not None and memberships is not None
            payment = await payments.get_by_id(payment_id)
            if payment is None:
                raise PaymentNotFoundError(payment_id)
            if not is_admin:
                membership = await memberships.get_by_id(payment.membership_id)
                if membership is None or membership.user_id != user_id:
                    raise PaymentAccessDeniedError(payment_id)
            return PaymentReadSchema.model_validate(payment)
