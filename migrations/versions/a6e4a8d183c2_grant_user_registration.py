from alembic import op


revision = "a6e4a8d183c2"
down_revision = "7bead0c75962"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT SELECT, INSERT ON TABLE public.users TO fitness_app")


def downgrade() -> None:
    op.execute("REVOKE INSERT ON TABLE public.users FROM fitness_app")
