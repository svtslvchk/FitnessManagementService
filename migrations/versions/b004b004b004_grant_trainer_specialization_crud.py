"""Allow the application role to link trainers with class types.

Revision ID: b004b004b004
Revises: b003b003b003

Application SELECT rights are already provided by role default grants.
DELETE is restricted by the class_sessions composite FK.
"""

from alembic import op

revision = "b004b004b004"
down_revision = "b003b003b003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT INSERT (trainer_id, class_type_id), DELETE "
        "ON public.trainer_specializations TO fitness_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE INSERT (trainer_id, class_type_id), DELETE "
        "ON public.trainer_specializations FROM fitness_app"
    )
