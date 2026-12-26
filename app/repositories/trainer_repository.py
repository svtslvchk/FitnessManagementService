"""Доступ к профилям тренеров через SQLAlchemy без фиксации транзакций в репозитории."""

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload, selectinload

from app.models import Trainer, User
from app.schemas.trainer import TrainerSortField, TrainerSortOrder

_SORT_COLUMNS = {
    "full_name": User.full_name,
    "experience_years": Trainer.experience_years,
    "user_id": Trainer.user_id,
}
_EDITABLE_FIELDS = {"bio", "experience_years"}


def _filters(
    *, is_available: bool | None, account_is_active: bool | None, search: str | None,
) -> list[ColumnElement[bool]]:
    result: list[ColumnElement[bool]] = []
    if is_available is not None:
        result.append(Trainer.is_available == is_available)
    if account_is_active is not None:
        result.append(User.is_active == account_is_active)
    if search and (term := search.strip()):
        result.append(User.full_name.icontains(term, autoescape=True))
    return result


class TrainerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: UUID) -> Trainer | None:
        return await self.session.scalar(
            select(Trainer)
            .options(selectinload(Trainer.user), raiseload("*"))
            .where(Trainer.user_id == user_id)
        )

    async def get_by_id_for_update(self, user_id: UUID) -> Trainer | None:
        # Сервис сначала блокирует пользователя, затем строку тренера.
        return await self.session.scalar(
            select(Trainer).options(raiseload("*"))
            .where(Trainer.user_id == user_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def get_all(
        self, *, is_available: bool | None, account_is_active: bool | None,
        search: str | None, limit: int, offset: int,
        sort_by: TrainerSortField, sort_order: TrainerSortOrder,
    ) -> list[Trainer]:
        column = _SORT_COLUMNS[sort_by]
        order = column.asc() if sort_order == "asc" else column.desc()
        ordering = (order,) if sort_by == "user_id" else (order, Trainer.user_id.asc())
        rows = await self.session.scalars(
            select(Trainer).join(User, Trainer.user_id == User.id)
            .options(selectinload(Trainer.user), raiseload("*"))
            .where(*_filters(
                is_available=is_available, account_is_active=account_is_active,
                search=search,
            ))
            .order_by(*ordering).limit(limit).offset(offset)
        )
        return list(rows.all())

    async def count(
        self, *, is_available: bool | None, account_is_active: bool | None,
        search: str | None,
    ) -> int:
        return (await self.session.execute(
            select(func.count()).select_from(Trainer)
            .join(User, Trainer.user_id == User.id)
            .where(*_filters(
                is_available=is_available, account_is_active=account_is_active,
                search=search,
            ))
        )).scalar_one()

    async def create(
        self, *, user_id: UUID, bio: str | None, experience_years: int,
    ) -> Trainer:
        trainer = Trainer(
            user_id=user_id, bio=bio, experience_years=experience_years,
        )
        self.session.add(trainer)
        await self.session.flush()
        return trainer

    async def update(self, trainer: Trainer, changes: Mapping[str, object]) -> None:
        if changes.keys() - _EDITABLE_FIELDS:
            raise ValueError("Only editable trainer profile fields may be updated")
        for field, value in changes.items():
            setattr(trainer, field, value)
        await self.session.flush()

    async def set_availability(self, trainer: Trainer, is_available: bool) -> None:
        trainer.is_available = is_available
        await self.session.flush()
