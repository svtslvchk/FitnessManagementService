from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import MembershipFreeze


class MembershipFreezeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, freeze_id: UUID) -> MembershipFreeze | None:
        return await self.session.scalar(
            select(MembershipFreeze).options(raiseload("*")).where(MembershipFreeze.id == freeze_id)
        )

    async def get_by_membership_id(
        self, membership_id: UUID, limit: int = 20, offset: int = 0
    ) -> list[MembershipFreeze]:
        result = await self.session.scalars(
            select(MembershipFreeze).options(raiseload("*"))
            .where(MembershipFreeze.membership_id == membership_id)
            .order_by(MembershipFreeze.starts_at.desc(), MembershipFreeze.id.desc())
            .limit(limit).offset(offset)
        )
        return list(result.all())

    async def count_by_membership_id(self, membership_id: UUID) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(MembershipFreeze)
            .where(MembershipFreeze.membership_id == membership_id)
        )
        return result.scalar_one()

    async def get_current_freeze(self, membership_id: UUID, at: datetime) -> MembershipFreeze | None:
        return await self.session.scalar(
            select(MembershipFreeze).options(raiseload("*")).where(
                MembershipFreeze.membership_id == membership_id,
                MembershipFreeze.starts_at <= at, at < MembershipFreeze.ends_at,
            )
        )

    async def get_total_frozen_days(self, membership_id: UUID) -> int:
        result = await self.session.execute(
            select(func.coalesce(func.sum(MembershipFreeze.days_count), 0))
            .where(MembershipFreeze.membership_id == membership_id)
        )
        return result.scalar_one()

    async def create(self, freeze: MembershipFreeze) -> MembershipFreeze:
        self.session.add(freeze)
        await self.session.flush()
        return freeze

    async def freeze_membership(self, client_id: UUID, membership_id: UUID, days_count: int) -> UUID:
        result = await self.session.execute(
            select(func.public.freeze_membership(client_id, membership_id, days_count))
        )
        return result.scalar_one()
