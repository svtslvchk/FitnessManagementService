"""Выдача роли приложения прав на изменение видов занятий.

Ревизия: b002b002b002
Предыдущая ревизия: b001b001b001
Право SELECT предоставлено настройками прав по умолчанию для мигратора (01_roles.sh).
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
