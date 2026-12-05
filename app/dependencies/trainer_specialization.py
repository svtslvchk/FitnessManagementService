"""Dependency injection for the trainer specializations service."""

from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.trainer_specialization_service import TrainerSpecializationService


def get_trainer_specialization_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> TrainerSpecializationService:
    return TrainerSpecializationService(uow_factory)
