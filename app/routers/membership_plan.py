from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.membership_plan import get_membership_plan_service
from app.exceptions.membership_plan import (
    MembershipPlanAlreadyExistsError,
    MembershipPlanInactiveError,
    MembershipPlanNotFoundError,
    PlanPriceHistoryUnavailableError,
)
from app.models import User
from app.schemas.membership_plan import (
    MembershipPlanCreateSchema,
    MembershipPlanListSchema,
    MembershipPlanReadSchema,
    MembershipPlanStatusSchema,
    MembershipPlanUpdateSchema,
    PlanPriceHistoryListSchema,
    PlanSortField,
    PlanSortOrder,
    PriceBound,
)
from app.services.membership_plan_service import MembershipPlanService


router = APIRouter(prefix="/membership-plans", tags=["membership-plans"])
require_admin = require_roles("admin")
PlanId = Annotated[int, Path(ge=1, le=9_223_372_036_854_775_807)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]
PlanService = Annotated[MembershipPlanService, Depends(get_membership_plan_service)]


@router.get("", response_model=MembershipPlanListSchema)
async def get_plans(
    service: PlanService,
    user: Annotated[User, Depends(get_current_user)],
    is_active: bool | None = None,
    min_price: PriceBound | None = None,
    max_price: PriceBound | None = None,
    search: Annotated[str | None, Query(pattern=r"^[^\x00]*$")] = None,
    limit: PageLimit = 20,
    offset: PageOffset = 0,
    sort_by: PlanSortField = "id",
    sort_order: PlanSortOrder = "asc",
) -> MembershipPlanListSchema:
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, "min_price exceeds max_price")
    return await service.get_plans(
        include_inactive=user.role == "admin", is_active=is_active,
        min_price=min_price, max_price=max_price, search=search,
        limit=limit, offset=offset, sort_by=sort_by, sort_order=sort_order,
    )


@router.get("/{plan_id}", response_model=MembershipPlanReadSchema)
async def get_plan(
    plan_id: PlanId, service: PlanService, user: Annotated[User, Depends(get_current_user)],
) -> MembershipPlanReadSchema:
    try:
        return await service.get_plan(plan_id, include_inactive=user.role == "admin")
    except (MembershipPlanNotFoundError, MembershipPlanInactiveError) as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership plan not found") from error


@router.post(
    "", response_model=MembershipPlanReadSchema,
    status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)],
)
async def create_plan(data: MembershipPlanCreateSchema, service: PlanService) -> MembershipPlanReadSchema:
    try:
        return await service.create_plan(data)
    except MembershipPlanAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Plan name is already in use") from error


@router.patch("/{plan_id}", response_model=MembershipPlanReadSchema)
async def update_plan(
    plan_id: PlanId,
    data: MembershipPlanUpdateSchema,
    service: PlanService,
    admin: Annotated[User, Depends(require_admin)],
) -> MembershipPlanReadSchema:
    try:
        return await service.update_plan(plan_id, data, admin_id=admin.id)
    except MembershipPlanNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership plan not found") from error
    except MembershipPlanAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Plan name is already in use") from error
    except PlanPriceHistoryUnavailableError as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Price history mechanism is unavailable"
        ) from error


@router.patch(
    "/{plan_id}/status", response_model=MembershipPlanReadSchema,
    dependencies=[Depends(require_admin)],
)
async def update_plan_status(
    plan_id: PlanId, data: MembershipPlanStatusSchema, service: PlanService,
) -> MembershipPlanReadSchema:
    try:
        return await service.update_plan_status(plan_id, data.is_active)
    except MembershipPlanNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership plan not found") from error


@router.get(
    "/{plan_id}/price-history", response_model=PlanPriceHistoryListSchema,
    dependencies=[Depends(require_admin)],
)
async def get_price_history(
    plan_id: PlanId, service: PlanService, limit: PageLimit = 20, offset: PageOffset = 0,
) -> PlanPriceHistoryListSchema:
    try:
        return await service.get_price_history(plan_id, limit=limit, offset=offset)
    except MembershipPlanNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership plan not found") from error
