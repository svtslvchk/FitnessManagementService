"""Работа со связями тренеров и видов занятий без фиксации транзакций в репозитории."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import ClassType, TrainerSpecialization


class TrainerSpecializationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_pair(
        self, trainer_id: UUID, class_type_id: int, *, for_update: bool = False,
    ) -> TrainerSpecialization | None:
        query = (
            select(TrainerSpecialization)
            .options(raiseload("*"))
            .where(
                TrainerSpecialization.trainer_id == trainer_id,
                TrainerSpecialization.class_type_id == class_type_id,
            )
        )
        if for_update:
            query = query.with_for_update().execution_options(populate_existing=True)
        return await self.session.scalar(query)

    async def create(
        self, *, trainer_id: UUID, class_type_id: int,
    ) -> TrainerSpecialization:
        item = TrainerSpecialization(trainer_id=trainer_id, class_type_id=class_type_id)
        self.session.add(item)
        await self.session.flush()
        return item

    async def delete(self, item: TrainerSpecialization) -> None:
        await self.session.delete(item)
        await self.session.flush()

    async def get_all_for_trainer(
        self, trainer_id: UUID, *, active_only: bool, search: str | None,
        limit: int, offset: int,
    ) -> list[tuple[TrainerSpecialization, ClassType]]:
        query = (
            select(TrainerSpecialization, ClassType)
            .join(ClassType, TrainerSpecialization.class_type_id == ClassType.id)
            .where(TrainerSpecialization.trainer_id == trainer_id)
            .order_by(TrainerSpecialization.class_type_id.asc())
            .limit(limit).offset(offset)
        )
        if active_only:
            query = query.where(ClassType.is_active.is_(True))
        if search and (term := search.strip()):
            query = query.where(ClassType.name.icontains(term, autoescape=True))
        result = await self.session.execute(query)
        return list(result.all())

    async def count_for_trainer(
        self, trainer_id: UUID, *, active_only: bool, search: str | None,
    ) -> int:
        query = (
            select(func.count())
            .select_from(TrainerSpecialization)
            .join(ClassType, TrainerSpecialization.class_type_id == ClassType.id)
            .where(TrainerSpecialization.trainer_id == trainer_id)
        )
        if active_only:
            query = query.where(ClassType.is_active.is_(True))
        if search and (term := search.strip()):
            query = query.where(ClassType.name.icontains(term, autoescape=True))
        return (await self.session.execute(query)).scalar_one()
