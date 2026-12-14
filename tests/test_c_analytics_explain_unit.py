from datetime import date

import pytest

from app.commands.analytics_explain import cases, ExplainRepository
from app.routers.analytics import router


class CaptureRepo(ExplainRepository):
    def __init__(self):
        self.statements = []

    async def _rows(self, sql, **params):
        self.statements.append((sql, params))
        return []


@pytest.mark.asyncio
async def test_explain_cases_cover_all_read_routes_and_use_selects():
    repo = CaptureRepo()
    commands = cases(repo, date(2026, 1, 1), date(2026, 7, 1))
    expected = {r.path.removeprefix('/analytics/') for r in router.routes if 'GET' in r.methods}
    assert len(commands) == len(expected) == 23
    assert {name for name, *_ in commands} == expected
    for name, method, args, kwargs in commands:
        await method(*args, **kwargs)
    assert len(repo.statements) == 23
    for sql, params in repo.statements:
        assert sql.strip().upper().startswith(('SELECT', 'WITH'))
        assert 'REFRESH MATERIALIZED VIEW' not in sql.upper()
        assert ';' not in sql
