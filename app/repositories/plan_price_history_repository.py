from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import PlanPriceHistory


class PlanPriceHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_plan_id(
        self, plan_id: int, limit: int = 20, offset: int = 0
    ) -> list[PlanPriceHistory]:
        result = await self.session.scalars(
            select(PlanPriceHistory).options(raiseload("*"))
            .where(PlanPriceHistory.plan_id == plan_id)
            .order_by(PlanPriceHistory.changed_at.desc(), PlanPriceHistory.id.desc())
            .limit(limit).offset(offset)
        )
        return list(result.all())

    async def count_by_plan_id(self, plan_id: int) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(PlanPriceHistory)
            .where(PlanPriceHistory.plan_id == plan_id)
        )
        return result.scalar_one()
