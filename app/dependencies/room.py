"""Подключение сервиса залов через зависимости FastAPI."""

from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.room_service import RoomService


def get_room_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> RoomService:
    return RoomService(uow_factory)
