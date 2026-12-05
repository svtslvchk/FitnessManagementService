"""Grant room write permissions to the application role.

Revision ID: b001b001b001
Revises: 2c734910fa62

SELECT permission already comes from migrator default privileges (01_roles.sh).
"""

from alembic import op

revision = "b001b001b001"
down_revision = "2c734910fa62"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT INSERT (name, capacity, description), "
        "UPDATE (name, capacity, description, is_active) "
        "ON public.rooms TO fitness_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE INSERT (name, capacity, description), "
        "UPDATE (name, capacity, description, is_active) "
        "ON public.rooms FROM fitness_app"
    )
