"""Аналитика посещений, бронирований и расписания без изменения бизнес-данных."""
from alembic import op

revision = 'cb8e4a126f05'
down_revision = 'cb8e4a126f04'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''CREATE VIEW public.c_analytics_booking_facts AS
        SELECT b.id AS booking_id, b.session_id, b.user_id, b.membership_id,
               b.status, b.booked_at, b.cancelled_at, s.starts_at, s.ends_at, s.status AS session_status,
               s.trainer_id, s.room_id, s.class_type_id
        FROM public.class_bookings b JOIN public.class_sessions s ON s.id=b.session_id''')
    op.execute('''CREATE VIEW public.c_analytics_visit_facts AS
        SELECT v.id AS visit_id, b.booking_id, b.session_id, b.user_id, b.trainer_id,
               b.room_id, b.class_type_id, v.checked_in_at, b.starts_at
        FROM public.visits v JOIN public.c_analytics_booking_facts b ON b.booking_id=v.booking_id
        WHERE b.status='attended' AND b.session_status <> 'cancelled' ''')
    op.execute('''CREATE VIEW public.c_analytics_session_facts AS
        SELECT s.id AS session_id, s.trainer_id, s.room_id, s.class_type_id,
               s.starts_at, s.ends_at, s.status, s.capacity,
               count(b.id) FILTER (WHERE b.status IN ('booked','attended','no_show')) AS reserved,
               count(v.id) FILTER (WHERE b.status='attended' AND s.status <> 'cancelled') AS attended,
               extract(epoch FROM s.ends_at-s.starts_at)/60 AS scheduled_minutes
        FROM public.class_sessions s LEFT JOIN public.class_bookings b ON b.session_id=s.id
        LEFT JOIN public.visits v ON v.booking_id=b.id
        GROUP BY s.id''')
    op.execute('''CREATE VIEW public.c_analytics_usage_facts AS
        SELECT u.id AS usage_id, u.booking_id, u.membership_id, u.delta, u.reason, u.created_at,
               b.user_id, b.trainer_id, b.room_id, b.class_type_id
        FROM public.membership_usage u JOIN public.c_analytics_booking_facts b
          ON b.booking_id=u.booking_id AND b.membership_id=u.membership_id''')
    for name in ('booking_facts','visit_facts','session_facts','usage_facts'):
        op.execute(f'REVOKE ALL ON public.c_analytics_{name} FROM PUBLIC')
        op.execute(f'GRANT SELECT ON public.c_analytics_{name} TO fitness_app')


def downgrade():
    for name in ('usage_facts','session_facts','visit_facts','booking_facts'):
        op.execute(f'DROP VIEW public.c_analytics_{name}')
