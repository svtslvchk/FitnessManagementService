"""Resolve booking service through the team's shared UoW factory."""

from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.class_booking_service import ClassBookingService


def get_class_booking_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> ClassBookingService:
    return ClassBookingService(uow_factory)
