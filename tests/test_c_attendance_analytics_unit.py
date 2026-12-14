from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
import pytest
from app.repositories.attendance_analytics import _buckets
from app.services.attendance_analytics import AttendanceAnalyticsService


class FakeUow:
    def __init__(self,repo):
        self.analytics=repo
        self.commit=AsyncMock()
    async def __aenter__(self): return self
    async def __aexit__(self,*args): return None


async def test_usage_read_uses_uow_without_commit():
    repo=SimpleNamespace(usage_summary=AsyncMock(return_value=dict(check_in_debits=3,no_show_debits=1,debits=4,compensations=1,net_visits_used=3)))
    uow=FakeUow(repo)
    start,end=date(2026,1,1),date(2026,2,1)
    filters=dict(trainer_id=uuid4(),room_id=None,class_type_id=None)
    result=await AttendanceAnalyticsService(lambda:uow).usage(start,end,filters)
    assert result.net_visits_used==3
    repo.usage_summary.assert_awaited_once_with(start,end,**filters)
    uow.commit.assert_not_awaited()


@pytest.mark.parametrize('grain',['day','week','month'])
def test_grain_allowlist(grain):
    assert f"interval '1 {grain}'" in _buckets(grain)


def test_reject_unknown_grain():
    with pytest.raises(ValueError): _buckets('invalid')
