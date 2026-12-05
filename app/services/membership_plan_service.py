from collections.abc import Callable
from decimal import Decimal
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.db.uow import UnitOfWork
from app.exceptions.membership_plan import (
    MembershipPlanAlreadyExistsError,
    MembershipPlanInactiveError,
    MembershipPlanNotFoundError,
)
from app.models import MembershipPlan
from app.schemas.membership_plan import (
    MembershipPlanCreateSchema,
    MembershipPlanListSchema,
    MembershipPlanReadSchema,
    MembershipPlanUpdateSchema,
    PlanPriceHistoryListSchema,
    PlanPriceHistoryReadSchema,
    PlanSortField,
    PlanSortOrder,
)


def _is_name_unique_violation(error: IntegrityError) -> bool:
    cause = error.orig
    while cause is not None:
        if (
            getattr(cause, "sqlstate", None) == "23505"
            and getattr(cause, "constraint_name", None) == "membership_plans_name_key"
        ):
            return True
        cause = cause.__cause__
    return False


def _existing_plan(plan: MembershipPlan | None, plan_id: int) -> MembershipPlan:
    if plan is None:
        raise MembershipPlanNotFoundError(plan_id)
    return plan


class MembershipPlanService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def create_plan(self, data: MembershipPlanCreateSchema) -> MembershipPlanReadSchema:
        try:
            async with self.uow_factory() as uow:
                plans = uow.membership_plans
                assert plans is not None
                if await plans.get_by_name(data.name) is not None:
                    raise MembershipPlanAlreadyExistsError(data.name)
                plan = await plans.create(**data.model_dump())
                result = MembershipPlanReadSchema.model_validate(plan)
                await uow.commit()
                return result
        except IntegrityError as error:
            if _is_name_unique_violation(error):
                raise MembershipPlanAlreadyExistsError(data.name) from error
            raise

    async def get_plan(
        self, plan_id: int, *, include_inactive: bool = False
    ) -> MembershipPlanReadSchema:
        async with self.uow_factory() as uow:
            plans = uow.membership_plans
            assert plans is not None
            plan = _existing_plan(await plans.get_by_id(plan_id), plan_id)
            if not plan.is_active and not include_inactive:
                raise MembershipPlanInactiveError(plan_id)
            return MembershipPlanReadSchema.model_validate(plan)

    async def get_plans(
        self,
        *,
        include_inactive: bool = False,
        is_active: bool | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_by: PlanSortField = "id",
        sort_order: PlanSortOrder = "asc",
    ) -> MembershipPlanListSchema:
        if not include_inactive and is_active is False:
            return MembershipPlanListSchema(items=[], total=0, limit=limit, offset=offset)
        active_filter = is_active if include_inactive else True
        async with self.uow_factory() as uow:
            plans = uow.membership_plans
            assert plans is not None
            items = await plans.get_all(
                is_active=active_filter, min_price=min_price, max_price=max_price,
                search=search, limit=limit, offset=offset, sort_by=sort_by, sort_order=sort_order,
            )
            total = await plans.count(
                is_active=active_filter, min_price=min_price, max_price=max_price, search=search,
            )
            return MembershipPlanListSchema(
                items=[MembershipPlanReadSchema.model_validate(plan) for plan in items],
                total=total,
                limit=limit,
                offset=offset,
            )

    async def update_plan(
        self, plan_id: int, data: MembershipPlanUpdateSchema, *, admin_id: UUID
    ) -> MembershipPlanReadSchema:
        changes = data.model_dump(exclude_unset=True)
        new_price = changes.pop("price", None)
        try:
            async with self.uow_factory() as uow:
                plans = uow.membership_plans
                assert plans is not None
                plan = _existing_plan(await plans.get_by_id_for_update(plan_id), plan_id)
                new_name = changes.get("name")
                if new_name is not None and new_name != plan.name:
                    if await plans.get_by_name(new_name) is not None:
                        raise MembershipPlanAlreadyExistsError(new_name)
                if changes:
                    await plans.update(plan, changes)
                if new_price is not None and new_price != plan.price:
                    await plans.change_price(plan, new_price, admin_id)
                result = MembershipPlanReadSchema.model_validate(plan)
                await uow.commit()
                return result
        except IntegrityError as error:
            if _is_name_unique_violation(error):
                raise MembershipPlanAlreadyExistsError(changes.get("name")) from error
            raise

    async def update_plan_status(
        self, plan_id: int, is_active: bool
    ) -> MembershipPlanReadSchema:
        async with self.uow_factory() as uow:
            plans = uow.membership_plans
            assert plans is not None
            plan = _existing_plan(await plans.get_by_id_for_update(plan_id), plan_id)
            await plans.update_status(plan, is_active)
            result = MembershipPlanReadSchema.model_validate(plan)
            await uow.commit()
            return result

    async def get_price_history(
        self, plan_id: int, *, limit: int = 20, offset: int = 0,
    ) -> PlanPriceHistoryListSchema:
        async with self.uow_factory() as uow:
            plans, history = uow.membership_plans, uow.plan_price_history
            assert plans is not None and history is not None
            _existing_plan(await plans.get_by_id(plan_id), plan_id)
            items = await history.get_by_plan_id(plan_id, limit=limit, offset=offset)
            total = await history.count_by_plan_id(plan_id)
            return PlanPriceHistoryListSchema(
                items=[PlanPriceHistoryReadSchema.model_validate(entry) for entry in items],
                total=total,
                limit=limit,
                offset=offset,
            )
