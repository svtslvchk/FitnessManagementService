from contextlib import contextmanager
from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import AwareDatetime

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.membership import get_membership_service
from app.exceptions.membership import (
    ActiveMembershipAlreadyExistsError,
    MembershipAccessDeniedError,
    MembershipLifecycleConflictError,
    MembershipLifecycleRetryError,
    MembershipNotFoundError,
    MembershipPurchaseUnavailableError,
)
from app.exceptions.membership_plan import MembershipPlanInactiveError, MembershipPlanNotFoundError
from app.models import User
from app.schemas.membership import (
    MembershipListSchema,
    MembershipPurchaseResultSchema,
    MembershipPurchaseSchema,
    MembershipReadSchema,
    MembershipRefundResultSchema,
    MembershipRefundSchema,
    MembershipStatus,
)
from app.schemas.membership_freeze import (
    MembershipFreezeCreateSchema,
    MembershipFreezeListSchema,
    MembershipFreezeResultSchema,
)
from app.services.membership_service import MembershipService


router = APIRouter(prefix="/memberships", tags=["memberships"])
require_client = require_roles("client")
require_admin = require_roles("admin")
Client = Annotated[User, Depends(require_client)]
Admin = Annotated[User, Depends(require_admin)]
CurrentUser = Annotated[User, Depends(get_current_user)]
Service = Annotated[MembershipService, Depends(get_membership_service)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]
_MEMBERSHIP_READ_ERRORS = {
    401: {"description": "Authentication required"},
    403: {"description": "Membership access denied"},
    404: {"description": "Membership not found"},
}
_MEMBERSHIP_WRITE_ERRORS = {
    **_MEMBERSHIP_READ_ERRORS,
    409: {"description": "Operation conflicts with current state"},
    503: {"description": "Concurrent operation interrupted the transaction"},
}


@contextmanager
def _lifecycle_http_errors():
    try:
        yield
    except MembershipNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership not found") from error
    except MembershipAccessDeniedError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Membership access denied") from error
    except MembershipLifecycleConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, error.detail) from error
    except MembershipLifecycleRetryError as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Transaction was interrupted, try again"
        ) from error


@router.post(
    "/purchase", response_model=MembershipPurchaseResultSchema,
    status_code=status.HTTP_201_CREATED,
)
async def purchase_membership(
    data: MembershipPurchaseSchema, user: Client, service: Service,
) -> MembershipPurchaseResultSchema:
    try:
        return await service.purchase_membership(user.id, data)
    except MembershipAccessDeniedError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only active clients can purchase") from error
    except MembershipPlanNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership plan not found") from error
    except MembershipPlanInactiveError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Membership plan is inactive") from error
    except ActiveMembershipAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "A live membership already exists") from error
    except MembershipPurchaseUnavailableError as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Membership purchase mechanism is unavailable"
        ) from error


@router.get("/me", response_model=MembershipListSchema)
async def get_user_memberships(
    user: Client, service: Service, status: MembershipStatus | None = None,
    limit: PageLimit = 20, offset: PageOffset = 0,
) -> MembershipListSchema:
    return await service.get_user_memberships(user.id, status=status, limit=limit, offset=offset)


@router.get("/me/active", response_model=MembershipReadSchema)
async def get_active_membership(user: Client, service: Service) -> MembershipReadSchema:
    try:
        return await service.get_active_membership(user.id)
    except MembershipNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No live membership") from error


@router.get("", response_model=MembershipListSchema, dependencies=[Depends(require_admin)])
async def get_memberships(
    service: Service, user_id: UUID | None = None,
    plan_id: Annotated[int | None, Query(ge=1, le=9_223_372_036_854_775_807)] = None,
    status: MembershipStatus | None = None,
    starts_from: AwareDatetime | None = None, starts_to: AwareDatetime | None = None,
    expires_from: AwareDatetime | None = None, expires_to: AwareDatetime | None = None,
    limit: PageLimit = 20, offset: PageOffset = 0,
) -> MembershipListSchema:
    for label, lower, upper in (
        ("starts", starts_from, starts_to), ("expires", expires_from, expires_to)
    ):
        if lower is not None and upper is not None and lower > upper:
            raise HTTPException(
                HTTPStatus.UNPROCESSABLE_ENTITY, f"{label}_from exceeds {label}_to"
            )
    return await service.get_memberships(
        user_id=user_id, plan_id=plan_id, status=status, starts_from=starts_from,
        starts_to=starts_to, expires_from=expires_from, expires_to=expires_to,
        limit=limit, offset=offset,
    )


@router.get("/{membership_id}", response_model=MembershipReadSchema)
async def get_membership(
    membership_id: UUID, user: CurrentUser, service: Service,
) -> MembershipReadSchema:
    try:
        return await service.get_membership(
            membership_id, user_id=user.id, is_admin=user.role == "admin"
        )
    except MembershipNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membership not found") from error
    except MembershipAccessDeniedError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Membership access denied") from error


@router.post(
    "/{membership_id}/freeze", response_model=MembershipFreezeResultSchema,
    status_code=status.HTTP_201_CREATED, responses=_MEMBERSHIP_WRITE_ERRORS,
)
async def freeze_membership(
    membership_id: UUID, data: MembershipFreezeCreateSchema, user: Client, service: Service,
) -> MembershipFreezeResultSchema:
    with _lifecycle_http_errors():
        return await service.freeze_membership(user.id, membership_id, data)


@router.get(
    "/{membership_id}/freezes", response_model=MembershipFreezeListSchema,
    responses=_MEMBERSHIP_READ_ERRORS,
)
async def get_membership_freezes(
    membership_id: UUID, user: CurrentUser, service: Service,
    limit: PageLimit = 20, offset: PageOffset = 0,
) -> MembershipFreezeListSchema:
    with _lifecycle_http_errors():
        return await service.get_membership_freezes(
            membership_id, user_id=user.id, is_admin=user.role == "admin",
            limit=limit, offset=offset,
        )


@router.post(
    "/{membership_id}/refund", response_model=MembershipRefundResultSchema,
    responses=_MEMBERSHIP_WRITE_ERRORS,
)
async def refund_membership(
    membership_id: UUID, admin: Admin, service: Service,
    data: Annotated[MembershipRefundSchema | None, Body()] = None,
) -> MembershipRefundResultSchema:
    with _lifecycle_http_errors():
        return await service.refund_membership(admin.id, membership_id)
