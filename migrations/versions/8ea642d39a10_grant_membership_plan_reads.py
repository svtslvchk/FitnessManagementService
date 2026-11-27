from alembic import op


revision = "8ea642d39a10"
down_revision = "1195fc61ba07"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT SELECT ON public.membership_plans, public.plan_price_history TO fitness_app")


def downgrade() -> None:
    pass
