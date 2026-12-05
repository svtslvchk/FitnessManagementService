from alembic import op


revision = "2c734910fa62"
down_revision = "a18f361dac92"
branch_labels = None
depends_on = None


_PERIOD = "public.membership_is_in_period(public.memberships, timestamptz)"
_USABLE = "public.membership_is_usable_at(public.memberships, timestamptz)"


def _replace_status_function(*, preserve_future: bool) -> None:
    future_case = "WHEN as_of < (item).starts_at THEN (item).status" if preserve_future else ""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.membership_effective_status(
            item public.memberships, as_of timestamptz
        ) RETURNS text
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, pg_temp
        AS $status$
            SELECT CASE
                WHEN (item).status = 'cancelled' THEN 'cancelled'
                {future_case}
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


def upgrade() -> None:
    _replace_status_function(preserve_future=True)
    op.execute("""
        CREATE FUNCTION public.membership_is_in_period(item public.memberships, as_of timestamptz)
        RETURNS boolean
        LANGUAGE sql IMMUTABLE STRICT
        SET search_path = pg_catalog, pg_temp
        AS $period$
            SELECT (item).starts_at <= as_of AND as_of < (item).expires_at
        $period$
    """)
    op.execute("""
        CREATE FUNCTION public.membership_is_usable_at(item public.memberships, as_of timestamptz)
        RETURNS boolean
        LANGUAGE sql STABLE STRICT
        SET search_path = pg_catalog, pg_temp
        AS $usable$
            SELECT public.membership_is_in_period(item, as_of)
                AND (item).status IN ('active', 'frozen')
                AND public.membership_effective_status(item, as_of) = 'active'
        $usable$
    """)
    for signature in (_PERIOD, _USABLE):
        op.execute(f"REVOKE EXECUTE ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO fitness_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_USABLE}")
    op.execute(f"DROP FUNCTION {_PERIOD}")
    _replace_status_function(preserve_future=False)
