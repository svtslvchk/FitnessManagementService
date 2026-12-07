"""Permit booking creation with nullable cancelled_at in ORM INSERT.

Revision ID: b007b007b007
Revises: d34ca9a40914

The SQLAlchemy booking insert lists cancelled_at=NULL explicitly. The b006
migration granted column-level INSERT on four other columns, but omitted
cancelled_at, so the API role gets permission denied for class_bookings.
This adds only the missing column privilege, not table-wide INSERT.
"""

from alembic import op

revision = "b007b007b007"
down_revision = "d34ca9a40914"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT INSERT (cancelled_at) ON public.class_bookings TO fitness_app")


def downgrade() -> None:
    op.execute("REVOKE INSERT (cancelled_at) ON public.class_bookings FROM fitness_app")
