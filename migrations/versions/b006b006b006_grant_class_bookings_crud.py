"""Allow the application to reserve/cancel bookings but NOT debit visits.

Revision ID: b006b006b006
Revises: b005b005b005
"""

from alembic import op

revision = "b006b006b006"
down_revision = "b005b005b005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Full read is required to fetch/lock booking row and render API responses.
    op.execute("GRANT SELECT ON public.class_bookings TO fitness_app")
    op.execute(
        "GRANT INSERT (session_id, user_id, membership_id, status), "
        "UPDATE (status, cancelled_at) ON public.class_bookings TO fitness_app"
    )
    # Booking needs a membership lock to serialize with A's freeze/purchase.
    # App role must NOT receive UPDATE on memberships: use a narrow SECURITY DEFINER
    # function owned by fitness_migrator and execute in the caller's transaction.
    op.execute("""
        CREATE FUNCTION public.lock_membership_for_booking(
            p_user uuid, p_membership uuid DEFAULT NULL
        ) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $f$
        DECLARE result_id uuid;
        BEGIN
            IF p_membership IS NULL THEN
                SELECT m.id INTO result_id
                FROM public.memberships AS m
                WHERE m.user_id = p_user AND m.status IN ('active', 'frozen')
                ORDER BY m.id FOR UPDATE;
            ELSE
                SELECT m.id INTO result_id
                FROM public.memberships AS m
                WHERE m.id = p_membership AND m.user_id = p_user
                FOR UPDATE;
            END IF;
            RETURN result_id;
        END;
        $f$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.lock_membership_for_booking(uuid, uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.lock_membership_for_booking(uuid, uuid) TO fitness_app")
    # No DELETE, no write access to membership_usage, visits or memberships.visits_left.


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lock_membership_for_booking(uuid, uuid)")
    op.execute(
        "REVOKE INSERT (session_id, user_id, membership_id, status), "
        "UPDATE (status, cancelled_at) ON public.class_bookings FROM fitness_app"
    )
    op.execute("REVOKE SELECT ON public.class_bookings FROM fitness_app")
