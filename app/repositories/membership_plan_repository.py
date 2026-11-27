from collections.abc import Mapping
from decimal import Decimal
from uuid import UUID

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.exceptions.membership_plan import PlanPriceHistoryUnavailableError
from app.models import MembershipPlan
from app.schemas.membership_plan import PlanSortField, PlanSortOrder


_SORT_COLUMNS = {
    "id": MembershipPlan.id,
    "name": MembershipPlan.name,
    "price": MembershipPlan.price,
    "duration_days": MembershipPlan.duration_days,
    "visit_limit": MembershipPlan.visit_limit,
}
_EDITABLE_FIELDS = {"name", "description", "duration_days", "visit_limit", "freeze_days_limit"}


def _plan_filters(
    *,
    is_active: bool | None,
    min_price: Decimal | None,
    max_price: Decimal | None,
    search: str | None,
) -> list[ColumnElement[bool]]:
    conditions = []
    if is_active is not None:
        conditions.append(MembershipPlan.is_active == is_active)
    if min_price is not None:
        conditions.append(MembershipPlan.price >= min_price)
    if max_price is not None:
        conditions.append(MembershipPlan.price <= max_price)
    if search and (term := search.strip()):
        conditions.append(MembershipPlan.name.icontains(term, autoescape=True))
    return conditions


class MembershipPlanRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, plan_id: int) -> MembershipPlan | None:
        return await self.session.scalar(
            select(MembershipPlan).options(raiseload("*")).where(MembershipPlan.id == plan_id)
        )

    async def get_by_id_for_update(self, plan_id: int) -> MembershipPlan | None:
        query = (
            select(MembershipPlan).options(raiseload("*")).where(MembershipPlan.id == plan_id)
            .with_for_update().execution_options(populate_existing=True)
        )
        return await self.session.scalar(query)

    async def get_by_name(self, name: str) -> MembershipPlan | None:
        return await self.session.scalar(
            select(MembershipPlan).options(raiseload("*")).where(MembershipPlan.name == name)
        )

    async def get_all(
        self,
        *,
        is_active: bool | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_by: PlanSortField = "id",
        sort_order: PlanSortOrder = "asc",
    ) -> list[MembershipPlan]:
        column = _SORT_COLUMNS[sort_by]
        order = column.asc() if sort_order == "asc" else column.desc()
        ordering = (order,) if sort_by == "id" else (order, MembershipPlan.id.asc())
        filters = _plan_filters(
            is_active=is_active, min_price=min_price, max_price=max_price, search=search
        )
        result = await self.session.scalars(
            select(MembershipPlan).options(raiseload("*"))
            .where(*filters).order_by(*ordering).limit(limit).offset(offset)
        )
        return list(result.all())

    async def count(
        self,
        *,
        is_active: bool | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        search: str | None = None,
    ) -> int:
        filters = _plan_filters(
            is_active=is_active, min_price=min_price, max_price=max_price, search=search
        )
        result = await self.session.execute(
            select(func.count()).select_from(MembershipPlan).where(*filters)
        )
        return result.scalar_one()

    async def create(
        self,
        *,
        name: str,
        description: str | None,
        duration_days: int,
        visit_limit: int,
        freeze_days_limit: int,
        price: Decimal,
    ) -> MembershipPlan:
        plan = MembershipPlan(
            name=name,
            description=description,
            duration_days=duration_days,
            visit_limit=visit_limit,
            freeze_days_limit=freeze_days_limit,
            price=price,
        )
        self.session.add(plan)
        await self.session.flush()
        return plan

    async def update(self, plan: MembershipPlan, changes: Mapping[str, object]) -> None:
        if changes.keys() - _EDITABLE_FIELDS:
            raise ValueError("Only editable plan attributes may be updated")
        for field, value in changes.items():
            setattr(plan, field, value)
        await self.session.flush()

    async def update_status(self, plan: MembershipPlan, is_active: bool) -> None:
        plan.is_active = is_active
        await self.session.flush()

    async def change_price(self, plan: MembershipPlan, price: Decimal, admin_id: UUID) -> None:
        can_change_price = await self.session.scalar(text(
            "SELECT pg_catalog.has_function_privilege("
            "pg_catalog.to_regprocedure('public.change_membership_plan_price(bigint,numeric,uuid)'), "
            "'EXECUTE')"
        ))
        if not can_change_price:
            raise PlanPriceHistoryUnavailableError()
        await self.session.execute(
            text(
                "SELECT public.change_membership_plan_price("
                "CAST(:plan_id AS bigint), CAST(:price AS numeric), CAST(:admin_id AS uuid))"
            ),
            {"plan_id": plan.id, "price": price, "admin_id": admin_id},
        )
        await self.session.refresh(plan, attribute_names=["price"])
