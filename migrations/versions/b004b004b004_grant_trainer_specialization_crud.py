"""Разрешение роли приложения управлять специализациями тренеров.

Ревизия: b004b004b004
Предыдущая ревизия: b003b003b003
Право SELECT уже предоставлено настройками прав роли приложения по умолчанию.
Удаление ограничено составным внешним ключом class_sessions.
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
