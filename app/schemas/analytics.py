from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel


class FinanceTotals(BaseModel):
    purchases: int
    gross_revenue: Decimal
    refunds: Decimal
    net_revenue: Decimal
    average_purchase: Decimal | None


class FinanceComparison(BaseModel):
    date_from: date
    date_to: date
    previous_date_from: date
    previous_date_to: date
    current: FinanceTotals
    previous: FinanceTotals
    net_revenue_change: Decimal
    purchases_change: int
    net_revenue_change_percent: Decimal | None


class MonthlyFinance(FinanceTotals):
    month: date


class PlanFinance(FinanceTotals):
    plan_id: int
    plan_name: str
    popularity_rank: int


class SnapshotRefresh(BaseModel):
    refreshed_at: datetime


class MonthlySnapshot(SnapshotRefresh):
    items: list[MonthlyFinance]


class ClientSummary(BaseModel):
    total_clients: int
    active_accounts: int
    clients_with_live_membership: int
    registered_in_period: int


class RegistrationMonth(BaseModel):
    month: date
    registrations: int


class StatusCount(BaseModel):
    status: str
    count: int


class ExpiringMembership(BaseModel):
    membership_id: UUID
    user_id: UUID
    plan_id: int
    status: str
    expires_at: datetime


class ExpiringReport(BaseModel):
    as_of: datetime
    days: int
    total: int
    items: list[ExpiringMembership]
    limit: int
    offset: int


class PriceChange(BaseModel):
    id: int
    plan_id: int
    plan_name: str
    old_price: Decimal
    new_price: Decimal
    price_change: Decimal
    change_percent: Decimal
    changed_by: UUID | None
    changed_at: datetime


class PriceHistoryReport(BaseModel):
    total: int
    items: list[PriceChange]
    limit: int
    offset: int


class RepeatPurchases(BaseModel):
    purchases: int
    first_purchases: int
    repeat_purchases: int
    buyers: int
    repeat_buyers: int
    repeat_purchase_percent: Decimal | None
