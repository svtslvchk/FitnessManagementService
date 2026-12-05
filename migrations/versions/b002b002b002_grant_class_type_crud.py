"""Grant class type write permissions to the application role.

Revision ID: b002b002b002
Revises: b001b001b001

SELECT permission already comes from migrator default privileges (01_roles.sh).
"""

from alembic import op

revision = "b002b002b002"
down_revision = "b001b001b001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT INSERT (name, default_duration_minutes, description), "
        "UPDATE (name, default_duration_minutes, description, is_active) "
        "ON public.class_types TO fitness_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE INSERT (name, default_duration_minutes, description), "
        "UPDATE (name, default_duration_minutes, description, is_active) "
        "ON public.class_types FROM fitness_app"
    )
