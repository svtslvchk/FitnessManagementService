"""Оптимизация аналитики абонементов и доступа к данным по интервалам дат."""
from alembic import op

revision = "cb8e4a126f06"
down_revision = "cb8e4a126f05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Сохраняем состав представления, права и канонические правила определения статуса.
    op.execute("""
        CREATE OR REPLACE VIEW public.c_analytics_memberships AS
        SELECT m.id, m.user_id, m.plan_id, m.starts_at, m.expires_at,
               CASE
                   WHEN m.status = 'cancelled' THEN 'cancelled'::text
                   WHEN statement_timestamp() < m.starts_at THEN m.status::text
                   WHEN m.expires_at <= statement_timestamp() THEN 'expired'::text
                   WHEN EXISTS (
                       SELECT 1 FROM public.membership_freezes f
                       WHERE f.membership_id = m.id
                         AND f.starts_at <= statement_timestamp()
                         AND statement_timestamp() < f.ends_at
                   ) THEN 'frozen'::text
                   WHEN m.visits_left = 0 THEN 'exhausted'::text
                   ELSE 'active'::text
               END AS status,
               (m.starts_at <= statement_timestamp() AND statement_timestamp() < m.expires_at) AS in_period
        FROM public.memberships m
    """)
    op.execute("""
        CREATE INDEX ix_c_analytics_membership_expires ON public.memberships (expires_at)
    """)
    op.execute("""
        CREATE INDEX ix_c_analytics_booking_booked ON public.class_bookings (booked_at)
    """)
    op.execute("""
        CREATE INDEX ix_c_analytics_booking_cancelled ON public.class_bookings (cancelled_at)
            WHERE status IN ('cancelled', 'cancelled_by_club')
    """)
    op.execute("""
        CREATE INDEX ix_c_analytics_visit_checked_in ON public.visits (checked_in_at)
    """)
    op.execute("""
        CREATE INDEX ix_c_analytics_usage_created ON public.membership_usage (created_at)
    """)


def downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE VIEW public.c_analytics_memberships AS
        SELECT m.id, m.user_id, m.plan_id, m.starts_at, m.expires_at,
               public.membership_effective_status(m, statement_timestamp()) AS status,
               public.membership_is_in_period(m, statement_timestamp()) AS in_period
        FROM public.memberships m
    """)
    op.execute("DROP INDEX public.ix_c_analytics_usage_created")
    op.execute("DROP INDEX public.ix_c_analytics_visit_checked_in")
    op.execute("DROP INDEX public.ix_c_analytics_booking_cancelled")
    op.execute("DROP INDEX public.ix_c_analytics_booking_booked")
    op.execute("DROP INDEX public.ix_c_analytics_membership_expires")
