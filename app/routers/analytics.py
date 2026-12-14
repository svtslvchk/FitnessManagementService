from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app.dependencies.analytics import get_analytics_service
from app.dependencies.auth import require_roles
from app.models import User
from app.schemas.analytics import (
    ClientSummary, ExpiringReport, FinanceComparison, MonthlyFinance, MonthlySnapshot,
    PlanFinance, PriceHistoryReport, RegistrationMonth, RepeatPurchases, SnapshotRefresh, StatusCount,
)
from app.services.analytics_service import AnalyticsService
from app.dependencies.analytics import get_attendance_analytics_service
from app.services.attendance_analytics import AttendanceAnalyticsService
from app.schemas.attendance_analytics import (
    AttendancePoint, ClientAttendance, AttendanceSlot, GroupMetrics, ScheduleSlot,
    SessionFill, BookingTotals, BookingPoint, UsageTotals, SessionMetrics, BookingOutcomePoint,
)

require_admin = require_roles("admin")
router = APIRouter(prefix="/analytics", tags=["analytics"], dependencies=[Depends(require_admin)])
Service = Annotated[AnalyticsService, Depends(get_analytics_service)]
Admin = Annotated[User, Depends(require_admin)]
Plan = Annotated[int | None, Query(ge=1, le=9_223_372_036_854_775_807)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=2_147_483_647)]


def date_range(date_from: Annotated[date, Query(description="Inclusive UTC date")],
               date_to: Annotated[date, Query(description="Exclusive UTC date")]) -> tuple[date, date]:
    if date_from < date(1900, 1, 1) or date_to > date(9998, 12, 31):
        raise HTTPException(422, "Dates must be between 1900-01-01 and 9998-12-31")
    if not 0 < (date_to - date_from).days <= 3660:
        raise HTTPException(422, "Date range must be positive and at most 3660 days")
    return date_from, date_to


Period = Annotated[tuple[date, date], Depends(date_range)]


@router.get("/finance/summary", response_model=FinanceComparison)
async def finance(period: Period, service: Service, plan_id: Plan = None):
    return await service.finance(*period, plan_id)


@router.get("/finance/monthly", response_model=list[MonthlyFinance])
async def monthly_finance(period: Period, service: Service, plan_id: Plan = None):
    return await service.monthly_finance(*period, plan_id)


@router.get("/finance/by-plan", response_model=list[PlanFinance])
async def by_plan(period: Period, service: Service, plan_id: Plan = None):
    return await service.plan_finance(*period, plan_id)


@router.get("/finance/monthly-snapshot", response_model=MonthlySnapshot)
async def monthly_snapshot(period: Period, service: Service):
    if any(d.day != 1 for d in period):
        raise HTTPException(422, "Snapshot requires whole calendar months")
    return await service.monthly_snapshot(*period)


@router.post("/refresh", response_model=SnapshotRefresh)
async def refresh(service: Service, admin: Admin):
    return await service.refresh(admin.id)


@router.get("/clients/summary", response_model=ClientSummary)
async def clients(period: Period, service: Service):
    return await service.clients(*period)


@router.get("/clients/registrations", response_model=list[RegistrationMonth])
async def registrations(period: Period, service: Service):
    return await service.registrations(*period)


@router.get("/memberships/statuses", response_model=list[StatusCount])
async def membership_statuses(service: Service, plan_id: Plan = None):
    return await service.membership_statuses(plan_id)


@router.get("/memberships/expiring", response_model=ExpiringReport)
async def expiring(service: Service, days: Annotated[int, Query(ge=1, le=365)] = 7,
                   plan_id: Plan = None, limit: Limit = 20, offset: Offset = 0):
    return await service.expiring(days, plan_id, limit, offset)


@router.get("/plans/price-history", response_model=PriceHistoryReport)
async def price_history(period: Period, service: Service, plan_id: Plan = None,
                        limit: Limit = 20, offset: Offset = 0):
    return await service.price_history(*period, plan_id, limit, offset)


@router.get("/memberships/repeat-purchases", response_model=RepeatPurchases)
async def repeats(period: Period, service: Service, plan_id: Plan = None):
    return await service.repeats(*period, plan_id)


# Stage 2 routes inherit the same administrator-only router dependency.
AttendanceService = Annotated[AttendanceAnalyticsService, Depends(get_attendance_analytics_service)]
Grain = Literal['day', 'week', 'month']
DimensionId = Annotated[int | None, Query(ge=1, le=9_223_372_036_854_775_807)]


def attendance_filters(trainer_id: UUID | None = None, room_id: DimensionId = None,
                       class_type_id: DimensionId = None) -> dict:
    return dict(trainer_id=trainer_id, room_id=room_id, class_type_id=class_type_id)


Filters = Annotated[dict, Depends(attendance_filters)]


@router.get('/attendance/timeline', response_model=list[AttendancePoint])
async def attendance_timeline(period: Period, service: AttendanceService, filters: Filters, grain: Grain = 'day'):
    return await service.timeline(*period,grain,filters)


@router.get('/attendance/by-client', response_model=list[ClientAttendance])
async def attendance_by_client(period: Period, service: AttendanceService, filters: Filters,
                               user_id: UUID | None = None, limit: Limit = 20, offset: Offset = 0):
    return await service.clients(*period,user_id,limit,offset,filters)


@router.get('/attendance/popular-slots', response_model=list[AttendanceSlot])
async def attendance_popular_slots(period: Period, service: AttendanceService, filters: Filters):
    return await service.slots(*period,filters)


@router.get('/attendance/by-class-type', response_model=list[GroupMetrics])
async def attendance_by_class_type(period: Period, service: AttendanceService, filters: Filters):
    return await service.groups(*period,'class_type',filters)


@router.get('/trainers/summary', response_model=list[GroupMetrics])
async def trainer_analytics(period: Period, service: AttendanceService, filters: Filters):
    return await service.groups(*period,'trainer',filters)


@router.get('/rooms/summary', response_model=list[GroupMetrics])
async def room_analytics(period: Period, service: AttendanceService, filters: Filters):
    return await service.groups(*period,'room',filters)


@router.get('/schedule/slots', response_model=list[ScheduleSlot])
async def schedule_slots(period: Period, service: AttendanceService, filters: Filters):
    return await service.schedule_slots(*period,filters)


@router.get('/schedule/session-fill', response_model=list[SessionFill])
async def session_fill(period: Period, service: AttendanceService, filters: Filters, limit: Limit = 20, offset: Offset = 0):
    return await service.fill(*period,limit,offset,filters)


@router.get('/bookings/summary', response_model=BookingTotals)
async def booking_summary(period: Period, service: AttendanceService, filters: Filters):
    return await service.bookings(*period,filters)


@router.get('/bookings/timeline', response_model=list[BookingPoint])
async def booking_timeline(period: Period, service: AttendanceService, filters: Filters, grain: Grain = 'day'):
    return await service.booking_timeline(*period,grain,filters)


@router.get('/usage/summary', response_model=UsageTotals)
async def usage_summary(period: Period, service: AttendanceService, filters: Filters):
    return await service.usage(*period,filters)


@router.get('/attendance/summary', response_model=SessionMetrics)
async def attendance_summary(period: Period, service: AttendanceService, filters: Filters):
    return await service.attendance_summary(*period,filters)


@router.get('/bookings/outcomes-timeline', response_model=list[BookingOutcomePoint])
async def booking_outcomes(period: Period, service: AttendanceService, filters: Filters, grain: Grain = 'day'):
    return await service.booking_outcomes(*period,grain,filters)
