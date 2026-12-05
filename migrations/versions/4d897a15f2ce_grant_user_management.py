from alembic import op


revision = "4d897a15f2ce"
down_revision = "a6e4a8d183c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT UPDATE (full_name, is_active) ON public.users TO fitness_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (full_name, is_active) ON public.users FROM fitness_app")
