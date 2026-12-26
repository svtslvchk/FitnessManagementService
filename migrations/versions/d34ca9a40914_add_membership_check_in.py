"""Атомарная регистрация и списание посещения через роль приложения."""

from alembic import op


revision = "d34ca9a40914"
down_revision = "4dcc06a6bc04"
branch_labels = None
depends_on = None


_CHECK_IN = "public.register_membership_check_in(uuid, uuid)"
_VISIT_COLUMNS = "id, booking_id, checked_in_at, checked_in_by"


def upgrade() -> None:
    op.execute(f"GRANT SELECT ({_VISIT_COLUMNS}) ON public.visits TO fitness_app")
    op.execute("""
        CREATE FUNCTION public.register_membership_check_in(p_booking uuid, p_actor uuid)
        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE
            v_owner uuid;
            v_session_id uuid;
            v_membership_id uuid;
            v_membership_owner uuid;
            v_trainer uuid;
            v_status text;
        BEGIN
            SELECT b.user_id, b.session_id, b.membership_id
              INTO v_owner, v_session_id, v_membership_id
              FROM public.class_bookings b WHERE b.id = p_booking;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM125', MESSAGE = 'Booking not found';
            END IF;

            PERFORM 1 FROM public.users u
                WHERE u.id IN (v_owner, p_actor) ORDER BY u.id FOR UPDATE;
            SELECT s.trainer_id INTO v_trainer FROM public.class_sessions s
                WHERE s.id = v_session_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM126', MESSAGE = 'Booking session changed';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM public.users u WHERE u.id = p_actor AND u.is_active
                    AND (u.role = 'admin' OR (u.role = 'trainer' AND u.id = v_trainer))
            ) THEN
                RAISE EXCEPTION USING ERRCODE = 'FM112', MESSAGE = 'Administrator or assigned trainer required';
            END IF;

            SELECT m.user_id INTO v_membership_owner FROM public.memberships m
                WHERE m.id = v_membership_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE = 'FM111', MESSAGE = 'Membership not found';
            END IF;
            SELECT b.status INTO v_status FROM public.class_bookings b
                WHERE b.id = p_booking AND b.user_id = v_owner AND b.session_id = v_session_id
                    AND b.membership_id = v_membership_id FOR UPDATE;
            IF NOT FOUND OR v_membership_owner IS DISTINCT FROM v_owner THEN
                RAISE EXCEPTION USING ERRCODE = 'FM126', MESSAGE = 'Booking references changed';
            END IF;

            IF v_status = 'booked' THEN
                UPDATE public.class_bookings SET status = 'attended' WHERE id = p_booking;
                INSERT INTO public.visits (booking_id, checked_in_by, checked_in_at)
                    VALUES (p_booking, p_actor, clock_timestamp());
            ELSIF v_status <> 'attended' THEN
                RAISE EXCEPTION USING ERRCODE = 'FM127', MESSAGE = 'Check-in not allowed';
            END IF;
            RETURN public.debit_membership_visit(p_booking);
        END;
        $f$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {_CHECK_IN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_CHECK_IN} TO fitness_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {_CHECK_IN}")
    op.execute(f"REVOKE SELECT ({_VISIT_COLUMNS}) ON public.visits FROM fitness_app")
