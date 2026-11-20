from collections.abc import Callable

from fastapi import Depends

from app.db.session import session_factory
from app.db.uow import SqlAlchemyUnitOfWork
from app.services.user_service import UserService


def get_uow_factory() -> Callable[[], SqlAlchemyUnitOfWork]:
    return lambda: SqlAlchemyUnitOfWork(session_factory)


def get_user_service(
    uow_factory: Callable[[], SqlAlchemyUnitOfWork] = Depends(get_uow_factory),
) -> UserService:
    return UserService(uow_factory)
