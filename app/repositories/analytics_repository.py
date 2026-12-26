from datetime import date
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.attendance_analytics import AttendanceAnalyticsQueries

# Полуоткрытый интервал рассчитывается в UTC независимо от часового пояса сеанса БД.
_FROM = "(CAST(CAST(:date_from AS date) AS timestamp) AT TIME ZONE 'UTC')"
_TO = "(CAST(CAST(:date_to AS date) AS timestamp) AT TIME ZONE 'UTC')"
_PLAN = "(CAST(:plan_id AS bigint) IS NULL OR plan_id = CAST(:plan_id AS bigint))"
_TOTALS = """
    count(*) FILTER (WHERE operation = 'purchase') AS purchases,
    coalesce(sum(amount) FILTER (WHERE operation = 'purchase'), 0) AS gross_revenue,
    coalesce(sum(amount) FILTER (WHERE operation = 'refund'), 0) AS refunds,
    coalesce(sum(net_amount), 0) AS net_revenue,
    round(avg(amount) FILTER (WHERE operation = 'purchase'), 2) AS average_purchase
"""
_MONTHS = """
    SELECT generate_series(
        date_trunc('month', CAST(CAST(:date_from AS date) AS timestamp)),
        date_trunc('month', CAST(CAST(:date_to AS date) - 1 AS timestamp)),
        interval '1 month'
    )::date AS month
"""



class AnalyticsRepository(AttendanceAnalyticsQueries):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _rows(self, sql: str, **params) -> list[dict]:
        result = await self.session.execute(text(sql), params)
        return [dict(row) for row in result.mappings()]

    async def _one(self, sql: str, **params) -> dict:
        result = await self.session.execute(text(sql), params)
        return dict(result.mappings().one())

    async def finance(self, date_from: date, date_to: date, plan_id: int | None) -> dict:
        # Один запрос обеспечивает одинаковый снимок MVCC для обоих периодов.
        return await self._one(f"""
            WITH periods AS (
                SELECT 'current' AS period, {_FROM} AS lo, {_TO} AS hi
                UNION ALL SELECT 'previous', {_FROM} - ({_TO} - {_FROM}), {_FROM}
            ), totals AS (
                SELECT periods.period, {_TOTALS}
                FROM periods LEFT JOIN public.c_analytics_financial_events f
                  ON f.created_at >= periods.lo AND f.created_at < periods.hi AND {_PLAN}
                GROUP BY periods.period
             ) SELECT c.purchases AS current_purchases, c.gross_revenue AS current_gross_revenue,
                c.refunds AS current_refunds, c.net_revenue AS current_net_revenue,
                c.average_purchase AS current_average_purchase,
                p.purchases AS previous_purchases, p.gross_revenue AS previous_gross_revenue,
                p.refunds AS previous_refunds, p.net_revenue AS previous_net_revenue,
                p.average_purchase AS previous_average_purchase
              FROM totals c CROSS JOIN totals p
              WHERE c.period = 'current' AND p.period = 'previous'
        """, date_from=date_from, date_to=date_to, plan_id=plan_id)

    async def monthly_finance(self, date_from: date, date_to: date, plan_id: int | None):
        return await self._rows(f"""
            WITH months AS ({_MONTHS}), totals AS (
                SELECT date_trunc('month', event_date::timestamp)::date AS month, {_TOTALS}
                FROM public.c_analytics_financial_events
                WHERE created_at >= {_FROM} AND created_at < {_TO} AND {_PLAN}
                GROUP BY 1
            ) SELECT months.month, coalesce(t.purchases, 0) AS purchases,
                coalesce(t.gross_revenue, 0) AS gross_revenue, coalesce(t.refunds, 0) AS refunds,
                coalesce(t.net_revenue, 0) AS net_revenue, t.average_purchase
            FROM months LEFT JOIN totals t USING (month) ORDER BY months.month
        """, date_from=date_from, date_to=date_to, plan_id=plan_id)

    async def plan_finance(self, date_from: date, date_to: date, plan_id: int | None):
        return await self._rows(f"""
            WITH totals AS (
                SELECT plan_id, {_TOTALS}
                FROM public.c_analytics_financial_events
                WHERE created_at >= {_FROM} AND created_at < {_TO}
                GROUP BY plan_id
            ), ranked AS (
                SELECT p.id AS plan_id, p.name AS plan_name, coalesce(t.purchases, 0) AS purchases,
                    coalesce(t.gross_revenue, 0) AS gross_revenue, coalesce(t.refunds, 0) AS refunds,
                    coalesce(t.net_revenue, 0) AS net_revenue, t.average_purchase,
                    dense_rank() OVER (ORDER BY coalesce(t.purchases, 0) DESC) AS popularity_rank
                FROM public.membership_plans p LEFT JOIN totals t ON p.id = t.plan_id
            ) SELECT r.* FROM ranked r
            WHERE (CAST(:plan_id AS bigint) IS NULL OR r.plan_id = CAST(:plan_id AS bigint))
            ORDER BY r.popularity_rank, r.plan_id
        """, date_from=date_from, date_to=date_to, plan_id=plan_id)

    async def monthly_snapshot(self, date_from: date, date_to: date):
        return await self._rows(f"""
            WITH months AS ({_MONTHS})
            SELECT months.month, coalesce(s.purchases, 0) AS purchases,
                coalesce(s.gross_revenue, 0) AS gross_revenue, coalesce(s.refunds, 0) AS refunds,
                coalesce(s.net_revenue, 0) AS net_revenue,
                round(s.gross_revenue / nullif(s.purchases, 0), 2) AS average_purchase,
                meta.refreshed_at
            FROM months LEFT JOIN public.c_analytics_monthly_snapshot s USING (month)
            CROSS JOIN public.c_analytics_snapshot_meta meta ORDER BY months.month
        """, date_from=date_from, date_to=date_to)

    async def refresh(self, admin_id: UUID):
        return await self.session.scalar(text("SELECT public.c_refresh_analytics_snapshot(:admin_id)"), {"admin_id": admin_id})

    async def clients(self, date_from: date, date_to: date):
        return await self._one(f"""
            SELECT count(*) AS total_clients,
                count(*) FILTER (WHERE u.is_active) AS active_accounts,
                count(*) FILTER (WHERE u.is_active AND EXISTS (
                    SELECT 1 FROM public.c_analytics_memberships m WHERE m.user_id = u.id
                    AND m.in_period AND m.status IN ('active', 'frozen')
                )) AS clients_with_live_membership,
                count(*) FILTER (WHERE u.created_at >= {_FROM} AND u.created_at < {_TO}) AS registered_in_period
            FROM public.users u WHERE u.role = 'client'
        """, date_from=date_from, date_to=date_to)

    async def registrations(self, date_from: date, date_to: date):
        return await self._rows(f"""
            WITH months AS ({_MONTHS}), totals AS (
                SELECT date_trunc('month', created_at AT TIME ZONE 'UTC')::date AS month,
                    count(*) AS registrations FROM public.users
                WHERE role = 'client' AND created_at >= {_FROM} AND created_at < {_TO} GROUP BY 1
            ) SELECT months.month, coalesce(t.registrations, 0) AS registrations
            FROM months LEFT JOIN totals t USING (month) ORDER BY months.month
        """, date_from=date_from, date_to=date_to)

    async def membership_statuses(self, plan_id: int | None):
        return await self._rows(f"""
            WITH statuses(status) AS (VALUES ('active'), ('frozen'), ('expired'), ('exhausted'), ('cancelled')),
            totals AS (SELECT status, count(*) AS count FROM public.c_analytics_memberships
                       WHERE {_PLAN} GROUP BY status)
            SELECT s.status, coalesce(t.count, 0) AS count FROM statuses s LEFT JOIN totals t USING (status)
            ORDER BY s.status
        """, plan_id=plan_id)

    async def expiring(self, days: int, plan_id: int | None, limit: int, offset: int):
        return await self._rows(f"""
            WITH selected AS MATERIALIZED (
                SELECT id AS membership_id, user_id, plan_id, status, expires_at
                FROM public.c_analytics_memberships WHERE in_period AND status IN ('active', 'frozen')
                  AND expires_at > statement_timestamp()
                  AND expires_at <= statement_timestamp() + CAST(:days AS integer) * interval '24 hours'
                  AND {_PLAN}
            ), meta AS (SELECT count(*) AS total, statement_timestamp() AS as_of FROM selected),
            page AS (SELECT * FROM selected ORDER BY expires_at, membership_id LIMIT :limit OFFSET :offset)
            SELECT meta.*, page.* FROM meta LEFT JOIN page ON true ORDER BY page.expires_at, page.membership_id
        """, days=days, plan_id=plan_id, limit=limit, offset=offset)

    async def price_history(self, date_from: date, date_to: date, plan_id: int | None, limit: int, offset: int):
        return await self._rows(f"""
            WITH selected AS MATERIALIZED (
                SELECT h.id, h.plan_id, p.name AS plan_name, h.old_price, h.new_price,
                    h.new_price - h.old_price AS price_change,
                    round(100 * (h.new_price - h.old_price) / h.old_price, 2) AS change_percent,
                    h.changed_by, h.changed_at
                FROM public.plan_price_history h JOIN public.membership_plans p ON p.id = h.plan_id
                WHERE h.changed_at >= {_FROM} AND h.changed_at < {_TO}
                    AND (CAST(:plan_id AS bigint) IS NULL OR h.plan_id = CAST(:plan_id AS bigint))
            ), meta AS (SELECT count(*) AS total FROM selected),
            page AS (SELECT * FROM selected ORDER BY changed_at DESC, id DESC LIMIT :limit OFFSET :offset)
            SELECT meta.*, page.* FROM meta LEFT JOIN page ON true ORDER BY page.changed_at DESC, page.id DESC
        """, date_from=date_from, date_to=date_to, plan_id=plan_id, limit=limit, offset=offset)

    async def repeats(self, date_from: date, date_to: date, plan_id: int | None):
        return await self._one(f"""
            SELECT count(*) AS purchases, count(*) FILTER (WHERE purchase_number = 1) AS first_purchases,
                count(*) FILTER (WHERE purchase_number > 1) AS repeat_purchases,
                count(DISTINCT user_id) AS buyers,
                count(DISTINCT user_id) FILTER (WHERE purchase_number > 1) AS repeat_buyers,
                round(100.0 * count(*) FILTER (WHERE purchase_number > 1) / nullif(count(*), 0), 2)
                    AS repeat_purchase_percent
            FROM public.c_analytics_purchases
            WHERE created_at >= {_FROM} AND created_at < {_TO} AND {_PLAN}
        """, date_from=date_from, date_to=date_to, plan_id=plan_id)
