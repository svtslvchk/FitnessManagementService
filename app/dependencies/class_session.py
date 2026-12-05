"""Resolve the session scheduling service through the existing UoW factory."""

from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.class_session_service import ClassSessionService


def get_class_session_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> ClassSessionService:
    return ClassSessionService(uow_factory)
