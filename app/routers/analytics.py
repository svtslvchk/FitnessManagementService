from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from app.dependencies.analytics import get_analytics_service
from app.dependencies.auth import require_roles
from app.models import User
from app.schemas.analytics import (
    ClientSummary, ExpiringReport, FinanceComparison, MonthlyFinance, MonthlySnapshot,
    PlanFinance, PriceHistoryReport, RegistrationMonth, RepeatPurchases, SnapshotRefresh, StatusCount,
)
from app.services.analytics_service import AnalyticsService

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
