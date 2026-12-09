from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.analytics_service import AnalyticsService


class FakeUow:
    def __init__(self, repo):
        self.analytics = repo
        self.commit = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


@pytest.mark.parametrize("before,after,expected", [
    ("0", "25", None), ("100", "125", Decimal("25.00")),
    ("-100", "-50", Decimal("50.00")), ("3", "4", Decimal("33.33")),
])
async def test_finance_comparison_preserves_decimal_precision(before, after, expected):
    row = {}
    for prefix, total in (("previous", before), ("current", after)):
        row.update({f"{prefix}_purchases": 1, f"{prefix}_gross_revenue": Decimal("123.45"),
                    f"{prefix}_refunds": Decimal("123.45") - Decimal(total),
                    f"{prefix}_net_revenue": Decimal(total), f"{prefix}_average_purchase": Decimal("123.45")})
    repo = SimpleNamespace(finance=AsyncMock(return_value=row))
    uow = FakeUow(repo)
    report = await AnalyticsService(lambda: uow).finance(date(2026, 2, 1), date(2026, 3, 1), 1)
    assert report.previous_date_from == date(2026, 1, 4)
    assert report.previous_date_to == date(2026, 2, 1)
    assert report.net_revenue_change_percent == expected
    assert report.net_revenue_change == Decimal(after) - Decimal(before)
    repo.finance.assert_awaited_once_with(date(2026, 2, 1), date(2026, 3, 1), 1)
    uow.commit.assert_not_awaited()


async def test_empty_pagination_preserves_total():
    from datetime import UTC, datetime
    now = datetime.now(UTC)
    repo = SimpleNamespace(expiring=AsyncMock(return_value=[{"total": 3, "as_of": now, "membership_id": None}]))
    uow = FakeUow(repo)
    result = await AnalyticsService(lambda: uow).expiring(7, None, 1, 9)
    assert result.total == 3 and result.items == [] and result.offset == 9


async def test_refresh_is_committed():
    from datetime import UTC, datetime
    from uuid import uuid4
    now, admin = datetime.now(UTC), uuid4()
    repo = SimpleNamespace(refresh=AsyncMock(return_value=now))
    uow = FakeUow(repo)
    result = await AnalyticsService(lambda: uow).refresh(admin)
    assert result.refreshed_at == now
    repo.refresh.assert_awaited_once_with(admin)
    uow.commit.assert_awaited_once()
