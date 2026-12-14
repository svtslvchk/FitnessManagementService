from collections.abc import Callable

from fastapi import Depends

from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory
from app.services.analytics_service import AnalyticsService
from app.services.attendance_analytics import AttendanceAnalyticsService


def get_analytics_service(uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory)) -> AnalyticsService:
    return AnalyticsService(uow_factory)


def get_attendance_analytics_service(uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory)) -> AttendanceAnalyticsService:
    return AttendanceAnalyticsService(uow_factory)
