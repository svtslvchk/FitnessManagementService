"""Подключение сервиса управления тренерами через зависимости FastAPI."""

from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.trainer_service import TrainerService


def get_trainer_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> TrainerService:
    return TrainerService(uow_factory)
