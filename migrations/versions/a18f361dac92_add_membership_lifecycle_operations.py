from alembic import op


revision = "a18f361dac92"
down_revision = "0f6adb5932ca"
branch_labels = None
depends_on = None


_OPERATIONS = (
    "public.freeze_membership(uuid, uuid, integer)",
    "public.refund_membership(uuid, uuid)",
)
_READERS = (
    "public.count_membership_bookings(uuid)",
    "public.membership_has_bookings_during(uuid, timestamptz, timestamptz)",
    "public.membership_has_visit_debit(uuid)",
)


def upgrade() -> None:
    op.execute("GRANT SELECT (membership_id, session_id, status) ON public.class_bookings TO fitness_app")
    op.execute("GRANT SELECT (id, starts_at) ON public.class_sessions TO fitness_app")
    op.execute("GRANT SELECT (membership_id, delta) ON public.membership_usage TO fitness_app")
    op.execute("""
        CREATE FUNCTION public.count_membership_bookings(p_membership uuid)
        RETURNS bigint LANGUAGE sql STABLE
        SET search_path = pg_catalog, pg_temp
        AS $f$
            SELECT count(*) FROM public.class_bookings b
            WHERE b.membership_id = p_membership AND b.status = 'booked'
        $f$
    """)
    op.execute("""
        CREATE FUNCTION public.membership_has_bookings_during(
            p_membership uuid, p_start timestamptz, p_end timestamptz
        ) RETURNS boolean LANGUAGE sql STABLE
        SET search_path = pg_catalog, pg_temp
        AS $f$
            SELECT EXISTS (
                SELECT 1 FROM public.class_bookings b
                JOIN public.class_sessions s ON s.id = b.session_id
                WHERE b.membership_id = p_membership AND b.status = 'booked'
                  AND s.starts_at >= p_start AND s.starts_at < p_end
            )
        $f$
    """)
    op.execute("""
        CREATE FUNCTION public.membership_has_visit_debit(p_membership uuid)
        RETURNS boolean LANGUAGE sql STABLE
        SET search_path = pg_catalog, pg_temp
        AS $f$
            SELECT EXISTS (
                SELECT 1 FROM public.membership_usage u
                WHERE u.membership_id = p_membership AND u.delta = -1
            )
        $f$
    """)
    op.execute("""
        CREATE FUNCTION public.freeze_membership(p_client uuid, p_membership uuid, p_days integer)
        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE
            v_owner uuid;
            v_membership public.memberships%ROWTYPE;
            v_at timestamptz;
            v_end timestamptz;
            v_freeze_id uuid;
            v_used_days bigint;
        BEGIN
            IF p_days IS NULL OR p_days < 1 THEN
                RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'Expected positive freeze days';
            END IF;
            SELECT m.user_id INTO v_owner FROM public.memberships m WHERE m.id = p_membership;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM111', MESSAGE = 'Membership not found';
            END IF;
            IF v_owner IS DISTINCT FROM p_client THEN
                RAISE EXCEPTION USING ERRCODE = 'FM112', MESSAGE = 'Membership access denied';
            END IF;
            PERFORM 1 FROM public.users u
                WHERE u.id = v_owner AND u.role = 'client' AND u.is_active FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM112', MESSAGE = 'Active client required';
            END IF;
            SELECT m.* INTO v_membership FROM public.memberships m
                WHERE m.id = p_membership FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM111', MESSAGE = 'Membership not found';
            END IF;
            IF v_membership.user_id <> v_owner THEN
                RAISE EXCEPTION USING ERRCODE = 'FM112', MESSAGE = 'Membership access denied';
            END IF;
            v_at := clock_timestamp();
            IF v_membership.status NOT IN ('active', 'frozen') OR v_membership.starts_at > v_at
               OR public.membership_effective_status(v_membership, v_at) <> 'active' THEN
                RAISE EXCEPTION USING ERRCODE = 'FM113', MESSAGE = 'Membership is not active';
            END IF;
            SELECT coalesce(sum(f.days_count), 0) INTO v_used_days
                FROM public.membership_freezes f WHERE f.membership_id = p_membership;
            IF v_used_days + p_days > v_membership.purchased_freeze_days_limit THEN
                RAISE EXCEPTION USING ERRCODE = 'FM114', MESSAGE = 'Freeze limit exceeded';
            END IF;
            IF p_days > extract(epoch FROM (
                TIMESTAMPTZ '9999-12-31 23:59:59.999999+00' - v_membership.expires_at
            )) / 86400 THEN
                RAISE EXCEPTION USING ERRCODE = 'FM118', MESSAGE = 'Freeze period is out of range';
            END IF;
            v_end := v_at + p_days * INTERVAL '24 hours';
            IF public.membership_has_bookings_during(p_membership, v_at, v_end) THEN
                RAISE EXCEPTION USING ERRCODE = 'FM115', MESSAGE = 'Booked class during freeze';
            END IF;
            INSERT INTO public.membership_freezes (membership_id, starts_at, ends_at, days_count)
                VALUES (p_membership, v_at, v_end, p_days) RETURNING id INTO v_freeze_id;
            UPDATE public.memberships
                SET status = 'frozen', expires_at = v_membership.expires_at + p_days * INTERVAL '24 hours'
                WHERE id = p_membership;
            RETURN v_freeze_id;
        END;
        $f$
    """)
    op.execute("""
        CREATE FUNCTION public.refund_membership(p_admin uuid, p_membership uuid)
        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE
            v_owner uuid;
            v_membership public.memberships%ROWTYPE;
            v_purchase public.payments%ROWTYPE;
            v_payment_id uuid;
        BEGIN
            SELECT m.user_id INTO v_owner FROM public.memberships m WHERE m.id = p_membership;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM111', MESSAGE = 'Membership not found';
            END IF;
            PERFORM 1 FROM public.users u
                WHERE u.id IN (v_owner, p_admin) ORDER BY u.id FOR UPDATE;
            IF NOT EXISTS (SELECT 1 FROM public.users u
                           WHERE u.id = p_admin AND u.role = 'admin' AND u.is_active) THEN
                RAISE EXCEPTION USING ERRCODE = 'FM112', MESSAGE = 'Active administrator required';
            END IF;
            SELECT m.* INTO v_membership FROM public.memberships m
                WHERE m.id = p_membership FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM111', MESSAGE = 'Membership not found';
            END IF;
            IF v_membership.user_id <> v_owner THEN
                RAISE EXCEPTION USING ERRCODE = 'FM112', MESSAGE = 'Membership owner changed';
            END IF;
            IF EXISTS (
                SELECT 1 FROM public.payments p WHERE p.membership_id = p_membership
                  AND p.operation = 'refund' AND p.status = 'succeeded'
            ) THEN
                RAISE EXCEPTION USING ERRCODE = 'FM117', MESSAGE = 'Membership already refunded';
            END IF;
            IF public.membership_effective_status(v_membership, clock_timestamp()) = 'cancelled'
               OR public.membership_has_visit_debit(p_membership)
               OR public.count_membership_bookings(p_membership) > 0 THEN
                RAISE EXCEPTION USING ERRCODE = 'FM116', MESSAGE = 'Membership cannot be refunded';
            END IF;
            SELECT p.* INTO v_purchase FROM public.payments p
                WHERE p.membership_id = p_membership AND p.operation = 'purchase'
                  AND p.status = 'succeeded';
            IF NOT FOUND OR v_purchase.amount <> v_membership.purchased_price THEN
                RAISE EXCEPTION USING ERRCODE = 'FM116', MESSAGE = 'No matching successful purchase';
            END IF;
            INSERT INTO public.payments (membership_id, operation, amount, method, status)
                VALUES (p_membership, 'refund', v_membership.purchased_price, v_purchase.method, 'succeeded')
                RETURNING id INTO v_payment_id;
            UPDATE public.memberships SET status = 'cancelled' WHERE id = p_membership;
            RETURN v_payment_id;
        END;
        $f$
    """)
    for signature in (*_READERS, *_OPERATIONS):
        op.execute(f"REVOKE EXECUTE ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO fitness_app")


def downgrade() -> None:
    for signature in (*_OPERATIONS, *_READERS):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("REVOKE SELECT (membership_id, delta) ON public.membership_usage FROM fitness_app")
    op.execute("REVOKE SELECT (id, starts_at) ON public.class_sessions FROM fitness_app")
    op.execute("REVOKE SELECT (membership_id, session_id, status) ON public.class_bookings FROM fitness_app")
