from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.payment_service import PaymentService


def get_payment_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> PaymentService:
    return PaymentService(uow_factory)
