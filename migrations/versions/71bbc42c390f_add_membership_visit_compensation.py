from alembic import op


revision = "71bbc42c390f"
down_revision = "2c734910fa62"
branch_labels = None
depends_on = None


_COMPENSATE = "public.compensate_membership_visit(uuid, uuid)"
_USAGE_COLUMNS = "id, booking_id, reason, created_at, compensates_usage_id"


def upgrade() -> None:
    op.execute(f"GRANT SELECT ({_USAGE_COLUMNS}) ON public.membership_usage TO fitness_app")
    op.execute("""
        CREATE FUNCTION public.compensate_membership_visit(p_usage uuid, p_admin uuid)
        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE
            v_booking_id uuid;
            v_membership_id uuid;
            v_session_id uuid;
            v_owner uuid;
            v_delta smallint;
            v_credit public.membership_usage%ROWTYPE;
            v_membership public.memberships%ROWTYPE;
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM public.users u WHERE u.id = p_admin AND u.role = 'admin' AND u.is_active
            ) THEN
                RAISE EXCEPTION USING ERRCODE = 'FM112', MESSAGE = 'Active administrator required';
            END IF;

            SELECT u.booking_id, u.membership_id, u.delta INTO v_booking_id, v_membership_id, v_delta
                FROM public.membership_usage u WHERE u.id = p_usage;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM121', MESSAGE = 'Membership usage not found';
            END IF;
            IF v_delta <> -1 THEN
                RAISE EXCEPTION USING ERRCODE = 'FM122', MESSAGE = 'Only a debit can be compensated';
            END IF;
            SELECT b.user_id, b.session_id INTO v_owner, v_session_id FROM public.class_bookings b
                WHERE b.id = v_booking_id AND b.membership_id = v_membership_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM123', MESSAGE = 'Debit has no matching booking';
            END IF;

            PERFORM 1 FROM public.users u WHERE u.id IN (v_owner, p_admin) ORDER BY u.id FOR UPDATE;
            IF NOT EXISTS (
                SELECT 1 FROM public.users u WHERE u.id = p_admin AND u.role = 'admin' AND u.is_active
            ) THEN
                RAISE EXCEPTION USING ERRCODE = 'FM112', MESSAGE = 'Active administrator required';
            END IF;
            PERFORM 1 FROM public.class_sessions s WHERE s.id = v_session_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM123', MESSAGE = 'Booking has no matching session';
            END IF;
            SELECT m.* INTO v_membership FROM public.memberships m WHERE m.id = v_membership_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM111', MESSAGE = 'Membership not found';
            END IF;
            PERFORM 1 FROM public.class_bookings b
                WHERE b.id = v_booking_id AND b.user_id = v_owner AND b.session_id = v_session_id
                    AND b.membership_id = v_membership_id FOR UPDATE;
            IF NOT FOUND OR v_membership.user_id <> v_owner THEN
                RAISE EXCEPTION USING ERRCODE = 'FM123', MESSAGE = 'Debit booking references changed';
            END IF;
            PERFORM 1 FROM public.membership_usage u
                WHERE u.id = p_usage AND u.booking_id = v_booking_id AND u.membership_id = v_membership_id
                    AND u.delta = -1 FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM123', MESSAGE = 'Debit references changed';
            END IF;

            SELECT u.* INTO v_credit FROM public.membership_usage u WHERE u.compensates_usage_id = p_usage;
            IF FOUND THEN
                IF v_credit.delta <> 1 OR v_credit.reason <> 'admin_correction'
                    OR v_credit.membership_id <> v_membership_id OR v_credit.booking_id <> v_booking_id THEN
                    RAISE EXCEPTION USING ERRCODE = 'FM123', MESSAGE = 'Compensation references do not match debit';
                END IF;
                RETURN v_credit.id;
            END IF;
            IF v_membership.status = 'cancelled' OR v_membership.visits_left >= v_membership.purchased_visit_limit THEN
                RAISE EXCEPTION USING ERRCODE = 'FM124', MESSAGE = 'Membership cannot accept a visit credit';
            END IF;
            v_membership.visits_left := v_membership.visits_left + 1;
            IF v_membership.visits_left < public.count_membership_bookings(v_membership_id) THEN
                RAISE EXCEPTION USING ERRCODE = 'FM123', MESSAGE = 'Reservations exceed remaining visits';
            END IF;
            UPDATE public.memberships
                SET visits_left = v_membership.visits_left,
                    status = public.membership_effective_status(v_membership, clock_timestamp())
                WHERE id = v_membership_id;
            INSERT INTO public.membership_usage (membership_id, booking_id, delta, reason, compensates_usage_id)
                VALUES (v_membership_id, v_booking_id, 1, 'admin_correction', p_usage)
                RETURNING * INTO v_credit;
            INSERT INTO public.audit_logs (table_name, record_id, operation, new_data, changed_by)
                VALUES ('membership_usage', v_credit.id::text, 'INSERT', to_jsonb(v_credit), p_admin);
            RETURN v_credit.id;
        END;
        $f$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {_COMPENSATE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_COMPENSATE} TO fitness_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_COMPENSATE}")
    op.execute(f"REVOKE SELECT ({_USAGE_COLUMNS}) ON public.membership_usage FROM fitness_app")
