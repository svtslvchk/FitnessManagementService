from alembic import op


revision = "1195fc61ba07"
down_revision = "4d897a15f2ce"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT INSERT (name, description, duration_days, visit_limit, freeze_days_limit, price), "
        "UPDATE (name, description, duration_days, visit_limit, freeze_days_limit, is_active) "
        "ON public.membership_plans TO fitness_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE INSERT (name, description, duration_days, visit_limit, freeze_days_limit, price), "
        "UPDATE (name, description, duration_days, visit_limit, freeze_days_limit, is_active) "
        "ON public.membership_plans FROM fitness_app"
    )
