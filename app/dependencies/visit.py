"""Provide B's attendance orchestration over the shared UnitOfWork."""

from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.visit_service import VisitService


def get_visit_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> VisitService:
    return VisitService(uow_factory)
