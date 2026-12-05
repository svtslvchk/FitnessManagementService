"""Grant restricted access for scheduling sessions.

Revision ID: b005b005b005
Revises: b004b004b004

Booking/attendance operations are NOT granted in this migration.
"""

from alembic import op

revision = "b005b005b005"
down_revision = "b004b004b004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT INSERT (class_type_id, trainer_id, room_id, starts_at, ends_at, capacity, status), "
        "UPDATE (class_type_id, trainer_id, room_id, starts_at, ends_at, capacity, status) "
        "ON public.class_sessions TO fitness_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE INSERT (class_type_id, trainer_id, room_id, starts_at, ends_at, capacity, status), "
        "UPDATE (class_type_id, trainer_id, room_id, starts_at, ends_at, capacity, status) "
        "ON public.class_sessions FROM fitness_app"
    )
