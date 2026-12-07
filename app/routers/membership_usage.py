from collections.abc import Callable
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.db.uow import UnitOfWork
from app.dependencies.auth import require_roles
from app.dependencies.user import get_uow_factory
from app.exceptions.membership import (
    MembershipAccessDeniedError,
    MembershipLifecycleRetryError,
    MembershipNotFoundError,
)
from app.exceptions.membership_usage import (
    MembershipReactivationConflictError,
    MembershipUsageIntegrityError,
    MembershipUsageNotFoundError,
    VisitCompensationNotAllowedError,
)
from app.models import User
from app.schemas.membership_usage import (
    MembershipUsageCompensationSchema,
    MembershipUsageListSchema,
    MembershipUsageReadSchema,
    MembershipVisitBalanceSchema,
)
from app.services.membership_usage_service import MembershipUsageService


router = APIRouter()
MembershipReader = Annotated[User, Depends(require_roles("client", "admin"))]
Admin = Annotated[User, Depends(require_roles("admin"))]
UowFactory = Annotated[Callable[[], UnitOfWork], Depends(get_uow_factory)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]
_READ_ERRORS = {
    401: {"description": "Authentication required"},
    403: {"description": "Insufficient permissions or membership access denied"},
    404: {"description": "Membership not found"},
    500: {"description": "Membership usage data integrity violation"},
}
_COMPENSATION_ERRORS = {
    **_READ_ERRORS,
    404: {"description": "Membership or visit usage not found"},
    409: {"description": "Compensation conflicts with current state"},
    503: {"description": "Concurrent operation interrupted the transaction"},
}


@contextmanager
def _usage_http_errors():
    try:
        yield
    except MembershipNotFoundError as error:
        raise HTTPException(404, "Membership not found") from error
    except MembershipUsageNotFoundError as error:
        raise HTTPException(404, "Membership usage not found") from error
    except MembershipAccessDeniedError as error:
        raise HTTPException(403, "Membership access denied") from error
    except (VisitCompensationNotAllowedError, MembershipReactivationConflictError) as error:
        raise HTTPException(409, error.detail) from error
    except MembershipUsageIntegrityError as error:
        raise HTTPException(500, "Membership usage data integrity violation") from error
    except MembershipLifecycleRetryError as error:
        raise HTTPException(503, "Transaction was interrupted, try again") from error


@router.get("/memberships/{membership_id}/balance", tags=["memberships"], responses=_READ_ERRORS)
async def get_membership_balance(
    membership_id: UUID, actor: MembershipReader, uow_factory: UowFactory,
) -> MembershipVisitBalanceSchema:
    with _usage_http_errors():
        async with uow_factory() as uow:
            return await MembershipUsageService(uow).get_balance(membership_id, actor=actor)


@router.get("/memberships/{membership_id}/usage", tags=["memberships"], responses=_READ_ERRORS)
async def get_membership_usage(
    membership_id: UUID, actor: MembershipReader, uow_factory: UowFactory,
    limit: PageLimit = 20, offset: PageOffset = 0,
) -> MembershipUsageListSchema:
    with _usage_http_errors():
        async with uow_factory() as uow:
            return await MembershipUsageService(uow).get_usage_history_page(
                membership_id, actor=actor, limit=limit, offset=offset,
            )


@router.post(
    "/membership-usage/{usage_id}/compensate", tags=["membership-usage"],
    responses=_COMPENSATION_ERRORS,
)
async def compensate_membership_visit(
    usage_id: UUID, actor: Admin, uow_factory: UowFactory,
    data: Annotated[MembershipUsageCompensationSchema | None, Body()] = None,
) -> MembershipUsageReadSchema:
    with _usage_http_errors():
        async with uow_factory() as uow:
            credit = await MembershipUsageService(uow).compensate_visit(usage_id, actor.id)
            await uow.commit()
            return credit
