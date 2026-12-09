from collections.abc import Callable
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from app.db.uow import UnitOfWork
from app.schemas.analytics import (
    ClientSummary, ExpiringReport, FinanceComparison, FinanceTotals, MonthlyFinance,
    MonthlySnapshot, PlanFinance, PriceHistoryReport, RegistrationMonth, RepeatPurchases,
    SnapshotRefresh, StatusCount,
)


class AnalyticsService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def finance(self, date_from: date, date_to: date, plan_id: int | None):
        async with self.uow_factory() as uow:
            row = await uow.analytics.finance(date_from, date_to, plan_id)
        current, previous = (FinanceTotals(**{
            key: row[f"{prefix}_{key}"] for key in FinanceTotals.model_fields
        }) for prefix in ("current", "previous"))
        delta = current.net_revenue - previous.net_revenue
        # When the base is zero, a relative change has no defined value.
        percent = ((delta * 100 / abs(previous.net_revenue)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                   if previous.net_revenue else None)
        return FinanceComparison(
            date_from=date_from, date_to=date_to,
            previous_date_from=date_from - (date_to - date_from), previous_date_to=date_from,
            current=current, previous=previous, net_revenue_change=delta,
            purchases_change=current.purchases - previous.purchases, net_revenue_change_percent=percent,
        )

    async def monthly_finance(self, date_from: date, date_to: date, plan_id: int | None):
        async with self.uow_factory() as uow:
            return [MonthlyFinance(**row) for row in await uow.analytics.monthly_finance(date_from, date_to, plan_id)]

    async def plan_finance(self, date_from: date, date_to: date, plan_id: int | None):
        async with self.uow_factory() as uow:
            return [PlanFinance(**row) for row in await uow.analytics.plan_finance(date_from, date_to, plan_id)]

    async def monthly_snapshot(self, date_from: date, date_to: date):
        async with self.uow_factory() as uow:
            rows = await uow.analytics.monthly_snapshot(date_from, date_to)
            return MonthlySnapshot(refreshed_at=rows[0]["refreshed_at"], items=[MonthlyFinance(**r) for r in rows])

    async def refresh(self, admin_id: UUID):
        async with self.uow_factory() as uow:
            refreshed_at = await uow.analytics.refresh(admin_id)
            await uow.commit()
            return SnapshotRefresh(refreshed_at=refreshed_at)

    async def clients(self, date_from: date, date_to: date):
        async with self.uow_factory() as uow:
            return ClientSummary(**await uow.analytics.clients(date_from, date_to))

    async def registrations(self, date_from: date, date_to: date):
        async with self.uow_factory() as uow:
            return [RegistrationMonth(**row) for row in await uow.analytics.registrations(date_from, date_to)]

    async def membership_statuses(self, plan_id: int | None):
        async with self.uow_factory() as uow:
            return [StatusCount(**row) for row in await uow.analytics.membership_statuses(plan_id)]

    async def expiring(self, days: int, plan_id: int | None, limit: int, offset: int):
        async with self.uow_factory() as uow:
            rows = await uow.analytics.expiring(days, plan_id, limit, offset)
            return ExpiringReport(as_of=rows[0]["as_of"], days=days, total=rows[0]["total"],
                                  items=[r for r in rows if r["membership_id"] is not None], limit=limit, offset=offset)

    async def price_history(self, date_from: date, date_to: date, plan_id: int | None, limit: int, offset: int):
        async with self.uow_factory() as uow:
            rows = await uow.analytics.price_history(date_from, date_to, plan_id, limit, offset)
            return PriceHistoryReport(total=rows[0]["total"], items=[r for r in rows if r["id"] is not None],
                                      limit=limit, offset=offset)

    async def repeats(self, date_from: date, date_to: date, plan_id: int | None):
        async with self.uow_factory() as uow:
            return RepeatPurchases(**await uow.analytics.repeats(date_from, date_to, plan_id))
