"""Atomic visit debit for the attendance workflow (proposed B/C contract)."""

from alembic import op

revision = "cb8e4a126f03"
down_revision = "cb8e4a126f02"
branch_labels = None
depends_on = None

_SIGNATURE = "public.debit_membership_visit(uuid)"


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.debit_membership_visit(p_booking uuid)
        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE
            v_owner uuid;
            v_session_id uuid;
            v_membership_id uuid;
            v_booking public.class_bookings%ROWTYPE;
            v_session public.class_sessions%ROWTYPE;
            v_membership public.memberships%ROWTYPE;
            v_debit public.membership_usage%ROWTYPE;
            v_check_in timestamptz;
            v_reason text;
            v_now timestamptz;
        BEGIN
            SELECT b.user_id, b.session_id, b.membership_id
              INTO v_owner, v_session_id, v_membership_id
              FROM public.class_bookings b WHERE b.id = p_booking;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM125', MESSAGE = 'Booking not found';
            END IF;

            -- Same order as compensation and booking workflows.
            PERFORM 1 FROM public.users u WHERE u.id = v_owner FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM126', MESSAGE = 'Booking owner changed';
            END IF;
            SELECT s.* INTO v_session FROM public.class_sessions s
                WHERE s.id = v_session_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM126', MESSAGE = 'Booking session changed';
            END IF;
            SELECT m.* INTO v_membership FROM public.memberships m
                WHERE m.id = v_membership_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM111', MESSAGE = 'Membership not found';
            END IF;
            SELECT b.* INTO v_booking FROM public.class_bookings b
                WHERE b.id = p_booking FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM125', MESSAGE = 'Booking not found';
            END IF;
            IF (v_booking.user_id, v_booking.session_id, v_booking.membership_id)
                IS DISTINCT FROM (v_owner, v_session_id, v_membership_id)
                OR v_membership.user_id IS DISTINCT FROM v_owner THEN
                RAISE EXCEPTION USING ERRCODE = 'FM126', MESSAGE = 'Booking references changed';
            END IF;

            SELECT v.checked_in_at INTO v_check_in FROM public.visits v
                WHERE v.booking_id = p_booking;
            IF v_booking.status = 'attended' AND v_check_in IS NOT NULL THEN
                v_reason := 'check_in';
            ELSIF v_booking.status = 'no_show' AND v_check_in IS NULL THEN
                v_reason := 'no_show';
            ELSE
                RAISE EXCEPTION USING ERRCODE = 'FM127', MESSAGE = 'Visit write-off not allowed';
            END IF;

            -- Repeat returns the original debit even after compensation, as in B's service.
            SELECT u.* INTO v_debit FROM public.membership_usage u
                WHERE u.booking_id = p_booking AND u.delta = -1 FOR UPDATE;
            IF FOUND THEN
                IF v_debit.reason IS DISTINCT FROM v_reason
                    OR v_debit.membership_id IS DISTINCT FROM v_membership_id THEN
                    RAISE EXCEPTION USING ERRCODE = 'FM127', MESSAGE = 'Visit write-off not allowed';
                END IF;
                RETURN v_debit.id;
            END IF;

            v_now := clock_timestamp();
            IF v_session.status = 'cancelled'
                OR (v_check_in IS NOT NULL AND
                    (v_check_in < v_session.starts_at - interval '15 minutes'
                     OR v_check_in > v_session.ends_at))
                OR (v_check_in IS NULL AND v_now <= v_session.ends_at)
                OR NOT public.membership_is_in_period(v_membership, v_session.starts_at)
                OR public.membership_effective_status(v_membership, v_session.starts_at)
                    NOT IN ('active', 'exhausted') THEN
                RAISE EXCEPTION USING ERRCODE = 'FM127', MESSAGE = 'Visit write-off not allowed';
            END IF;
            IF v_membership.visits_left <= 0 OR v_membership.visits_left - 1
                    < public.count_membership_bookings(v_membership_id) THEN
                RAISE EXCEPTION USING ERRCODE = 'FM128', MESSAGE = 'Insufficient visits';
            END IF;

            v_membership.visits_left := v_membership.visits_left - 1;
            UPDATE public.memberships
                SET visits_left = v_membership.visits_left,
                    status = public.membership_effective_status(v_membership, v_now)
                WHERE id = v_membership_id;
            INSERT INTO public.membership_usage (membership_id, booking_id, delta, reason)
                VALUES (v_membership_id, p_booking, -1, v_reason)
                RETURNING * INTO v_debit;
            RETURN v_debit.id;
        END;
        $f$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_SIGNATURE} TO fitness_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_SIGNATURE}")
