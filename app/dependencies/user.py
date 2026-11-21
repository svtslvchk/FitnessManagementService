from collections.abc import Callable

from fastapi import Depends

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.services.user import UserService


def get_uow_factory() -> Callable[[], UnitOfWork]:
    return lambda: UnitOfWork(session_factory)


def get_user_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> UserService:
    return UserService(uow_factory)
