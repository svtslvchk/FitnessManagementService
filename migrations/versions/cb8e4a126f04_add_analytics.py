"""Финансовая аналитика и аналитика абонементов для чтения с явным обновлением снимка."""
from alembic import op

revision = "cb8e4a126f04"
down_revision = "cb8e4a126f03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE VIEW public.c_analytics_financial_events AS
        SELECT p.id AS payment_id, p.membership_id, m.user_id, m.plan_id,
               p.created_at, (p.created_at AT TIME ZONE 'UTC')::date AS event_date,
               p.operation, p.amount,
               CASE WHEN p.operation = 'purchase' THEN p.amount ELSE -p.amount END AS net_amount
        FROM public.payments p JOIN public.memberships m ON m.id = p.membership_id
        WHERE p.status = 'succeeded'
    """)
    op.execute("""
        CREATE VIEW public.c_analytics_memberships AS
        SELECT m.id, m.user_id, m.plan_id, m.starts_at, m.expires_at,
               public.membership_effective_status(m, statement_timestamp()) AS status,
               public.membership_is_in_period(m, statement_timestamp()) AS in_period
        FROM public.memberships m
    """)
    op.execute("""
        CREATE VIEW public.c_analytics_purchases AS
        SELECT f.*, row_number() OVER (
            PARTITION BY user_id ORDER BY created_at, payment_id
        ) AS purchase_number
        FROM public.c_analytics_financial_events f WHERE operation = 'purchase'
    """)
    op.execute("""
        CREATE MATERIALIZED VIEW public.c_analytics_monthly_snapshot AS
        SELECT date_trunc('month', event_date::timestamp)::date AS month,
               count(*) FILTER (WHERE operation = 'purchase') AS purchases,
               coalesce(sum(amount) FILTER (WHERE operation = 'purchase'), 0) AS gross_revenue,
               coalesce(sum(amount) FILTER (WHERE operation = 'refund'), 0) AS refunds,
               sum(net_amount) AS net_revenue
        FROM public.c_analytics_financial_events
        GROUP BY 1
    """)
    op.execute("CREATE UNIQUE INDEX ux_c_analytics_monthly_snapshot_month ON public.c_analytics_monthly_snapshot(month)")
    op.execute("""
        CREATE TABLE public.c_analytics_snapshot_meta (
            singleton boolean PRIMARY KEY CHECK (singleton), refreshed_at timestamptz NOT NULL
        )
    """)
    op.execute("INSERT INTO public.c_analytics_snapshot_meta VALUES (true, clock_timestamp())")
    op.execute("""
        CREATE FUNCTION public.c_refresh_analytics_snapshot(p_admin uuid)
        RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp AS $f$
        DECLARE v_refreshed timestamptz;
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM public.users u
                           WHERE u.id = p_admin AND u.role = 'admin' AND u.is_active) THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'Active administrator required';
            END IF;
            -- Последовательное обновление снимков; время обновления и снимок фиксируются вместе.
            PERFORM 1 FROM public.c_analytics_snapshot_meta WHERE singleton FOR UPDATE;
            REFRESH MATERIALIZED VIEW public.c_analytics_monthly_snapshot;
            UPDATE public.c_analytics_snapshot_meta SET refreshed_at = clock_timestamp()
                WHERE singleton RETURNING refreshed_at INTO v_refreshed;
            RETURN v_refreshed;
        END;
        $f$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.c_refresh_analytics_snapshot(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.c_refresh_analytics_snapshot(uuid) TO fitness_app")
    for name in ("financial_events", "memberships", "purchases", "monthly_snapshot", "snapshot_meta"):
        op.execute(f"REVOKE ALL ON public.c_analytics_{name} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON public.c_analytics_{name} TO fitness_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.c_refresh_analytics_snapshot(uuid)")
    op.execute("DROP TABLE public.c_analytics_snapshot_meta")
    op.execute("DROP MATERIALIZED VIEW public.c_analytics_monthly_snapshot")
    for name in ("purchases", "memberships", "financial_events"):
        op.execute(f"DROP VIEW public.c_analytics_{name}")
