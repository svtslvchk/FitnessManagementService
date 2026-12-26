"""Подключение сервиса видов занятий через зависимости FastAPI."""

from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.class_type_service import ClassTypeService


def get_class_type_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> ClassTypeService:
    return ClassTypeService(uow_factory)
