from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.membership_plan_service import MembershipPlanService


def get_membership_plan_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> MembershipPlanService:
    return MembershipPlanService(uow_factory)
