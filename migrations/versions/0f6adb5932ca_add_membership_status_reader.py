from alembic import op


revision = "0f6adb5932ca"
down_revision = "8ea642d39a10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT SELECT ON public.memberships, public.membership_freezes, public.payments TO fitness_app"
    )
    op.execute("""
        CREATE FUNCTION public.membership_effective_status(
            item public.memberships, as_of timestamp with time zone
        ) RETURNS text
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, pg_temp
        AS $status$
            SELECT CASE
                WHEN (item).status = 'cancelled' THEN 'cancelled'
                WHEN (item).expires_at <= as_of THEN 'expired'
                WHEN EXISTS (
                    SELECT 1 FROM public.membership_freezes AS f
                    WHERE f.membership_id = (item).id
                      AND f.starts_at <= as_of AND as_of < f.ends_at
                ) THEN 'frozen'
                WHEN (item).visits_left = 0 THEN 'exhausted'
                ELSE 'active'
            END
        $status$
    """)
    op.execute(
        "REVOKE EXECUTE ON FUNCTION public.membership_effective_status("
        "public.memberships, timestamp with time zone) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.membership_effective_status("
        "public.memberships, timestamp with time zone) TO fitness_app"
    )


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION public.membership_effective_status("
        "public.memberships, timestamp with time zone)"
    )
