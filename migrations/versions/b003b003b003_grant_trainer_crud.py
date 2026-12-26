"""Выдача роли приложения ограниченных прав на изменение профилей тренеров.

Ревизия: b003b003b003
Предыдущая ревизия: b002b002b002
Право SELECT предоставлено настройками прав по умолчанию для fitness_migrator.
"""

from alembic import op

revision = "b003b003b003"
down_revision = "b002b002b002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "GRANT INSERT (user_id, bio, experience_years), "
        "UPDATE (bio, experience_years, is_available) "
        "ON public.trainers TO fitness_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE INSERT (user_id, bio, experience_years), "
        "UPDATE (bio, experience_years, is_available) "
        "ON public.trainers FROM fitness_app"
    )
