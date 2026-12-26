"""Измерение времени выполнения аналитических запросов от роли fitness_app на отдельной демонстрационной или тестовой БД."""
import argparse
import asyncio
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.repositories.analytics_repository import AnalyticsRepository


class ExplainRepository(AnalyticsRepository):
    async def _rows(self, sql, **params):
        result = await self.session.execute(text('EXPLAIN (ANALYZE, BUFFERS, SETTINGS) ' + sql), params)
        for line in result.scalars():
            print(line)
        return []

    async def _one(self, sql, **params):
        await self._rows(sql, **params)
        return {}


def cases(repo, start, end):
    filters = dict(trainer_id=None, room_id=None, class_type_id=None)
    return [
        ('finance/summary', repo.finance, (start, end, None), {}),
        ('finance/monthly', repo.monthly_finance, (start, end, None), {}),
        ('finance/by-plan', repo.plan_finance, (start, end, None), {}),
        ('finance/monthly-snapshot', repo.monthly_snapshot, (start, end), {}),
        ('clients/summary', repo.clients, (start, end), {}),
        ('clients/registrations', repo.registrations, (start, end), {}),
        ('memberships/statuses', repo.membership_statuses, (None,), {}),
        ('memberships/expiring', repo.expiring, (7, None, 20, 0), {}),
        ('plans/price-history', repo.price_history, (start, end, None, 20, 0), {}),
        ('memberships/repeat-purchases', repo.repeats, (start, end, None), {}),
        ('attendance/summary', repo.attendance_summary, (start, end), filters),
        ('attendance/timeline', repo.attendance_timeline, (start, end, 'week'), filters),
        ('attendance/by-client', repo.attendance_clients, (start, end, None, 20, 0), filters),
        ('attendance/popular-slots', repo.attendance_slots, (start, end), filters),
        ('attendance/by-class-type', repo.session_groups, (start, end, 'class_type'), filters),
        ('trainers/summary', repo.session_groups, (start, end, 'trainer'), filters),
        ('rooms/summary', repo.session_groups, (start, end, 'room'), filters),
        ('schedule/slots', repo.schedule_slots, (start, end), filters),
        ('schedule/session-fill', repo.session_fill, (start, end, 20, 0), filters),
        ('bookings/summary', repo.booking_summary, (start, end), filters),
        ('bookings/timeline', repo.booking_timeline, (start, end, 'week'), filters),
        ('bookings/outcomes-timeline', repo.booking_outcomes, (start, end, 'week'), filters),
        ('usage/summary', repo.usage_summary, (start, end), filters),
    ]


async def run(start, end, only, repeat):
    if settings.db_user != 'fitness_app' or not settings.db_name.endswith(('_demo', '_test')):
        raise SystemExit('Use fitness_app on an isolated *_demo or *_test database')
    engine = create_async_engine(settings.database_url, hide_parameters=True)
    try:
        factory = async_sessionmaker(engine)
        async with factory() as session:
            async with session.begin():
                await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
                await session.execute(text("SET LOCAL statement_timeout = '60s'"))
                db, role, version = (await session.execute(text("SELECT current_database(),current_user,current_setting('server_version')"))).one()
                if role != 'fitness_app' or not db.endswith(('_demo', '_test')):
                    raise RuntimeError('Unexpected database or role')
                print(f'Database: {db}; role: {role}; PostgreSQL: {version}; UTC range: {start} .. {end} (exclusive)')
                repo = ExplainRepository(session)
                selected = [c for c in cases(repo, start, end) if not only or c[0] in only]
                if only and set(only) != {c[0] for c in selected}:
                    raise SystemExit('Unknown --only route')
                for name, method, args, kwargs in selected:
                    for i in range(repeat):
                        print(f'\n=== {name} run {i+1}/{repeat} ===', flush=True)
                        await method(*args, **kwargs)
                print('\nEXPLAIN complete (read-only; refresh not executed).')
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date-from', type=date.fromisoformat, required=True)
    parser.add_argument('--date-to', type=date.fromisoformat, required=True)
    parser.add_argument('--only', action='append', help='Repeat for specific route(s), e.g. attendance/timeline')
    parser.add_argument('--repeat', type=int, choices=range(1, 6), default=1)
    args = parser.parse_args()
    if not 0 < (args.date_to - args.date_from).days <= 3660:
        parser.error('Date range must be positive and at most 3660 days')
    if args.date_from.day != 1 or args.date_to.day != 1:
        parser.error('Use first days of months to include the monthly snapshot')
    if args.date_from.year < 1900 or args.date_to.year > 9998:
        parser.error('Dates must be between 1900 and 9998')
    asyncio.run(run(args.date_from, args.date_to, args.only, args.repeat))


if __name__ == '__main__':
    main()
