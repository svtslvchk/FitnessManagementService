from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import Membership, Payment
from app.schemas.payment import PaymentOperation, PaymentStatus


def _filters(
    user_id: UUID,
    operation: PaymentOperation | None,
    status: PaymentStatus | None,
    created_from: datetime | None,
    created_to: datetime | None,
) -> list[ColumnElement[bool]]:
    conditions = [Membership.user_id == user_id]
    if operation is not None:
        conditions.append(Payment.operation == operation)
    if status is not None:
        conditions.append(Payment.status == status)
    if created_from is not None:
        conditions.append(Payment.created_at >= created_from)
    if created_to is not None:
        conditions.append(Payment.created_at <= created_to)
    return conditions


class PaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, payment_id: UUID) -> Payment | None:
        return await self.session.scalar(
            select(Payment).options(raiseload("*")).where(Payment.id == payment_id)
        )

    async def get_by_membership_id(self, membership_id: UUID) -> list[Payment]:
        result = await self.session.scalars(
            select(Payment).options(raiseload("*")).where(Payment.membership_id == membership_id)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
        )
        return list(result.all())

    async def get_successful_purchase(self, membership_id: UUID) -> Payment | None:
        return await self.session.scalar(
            select(Payment).options(raiseload("*")).where(
                Payment.membership_id == membership_id,
                Payment.operation == "purchase",
                Payment.status == "succeeded",
            )
        )

    async def get_successful_refund(self, membership_id: UUID) -> Payment | None:
        return await self.session.scalar(
            select(Payment).options(raiseload("*")).where(
                Payment.membership_id == membership_id,
                Payment.operation == "refund",
                Payment.status == "succeeded",
            )
        )

    async def refund_membership(self, admin_id: UUID, membership_id: UUID) -> UUID:
        result = await self.session.execute(
            select(func.public.refund_membership(admin_id, membership_id))
        )
        return result.scalar_one()

    async def get_by_user_id(
        self,
        user_id: UUID,
        limit: int,
        offset: int,
        *,
        operation: PaymentOperation | None = None,
        status: PaymentStatus | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
    ) -> list[Payment]:
        result = await self.session.scalars(
            select(Payment).options(raiseload("*"))
            .join(Membership, Membership.id == Payment.membership_id)
            .where(*_filters(user_id, operation, status, created_from, created_to))
            .order_by(Payment.created_at.desc(), Payment.id.desc()).limit(limit).offset(offset)
        )
        return list(result.all())

    async def count_by_user_id(
        self,
        user_id: UUID,
        *,
        operation: PaymentOperation | None = None,
        status: PaymentStatus | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
    ) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(Payment)
            .join(Membership, Membership.id == Payment.membership_id)
            .where(*_filters(user_id, operation, status, created_from, created_to))
        )
        return result.scalar_one()
