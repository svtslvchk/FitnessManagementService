from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.analytics_service import AnalyticsService


def get_analytics_service(uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory)) -> AnalyticsService:
    return AnalyticsService(uow_factory)
