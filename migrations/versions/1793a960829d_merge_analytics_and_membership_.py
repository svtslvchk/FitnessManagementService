"""merge analytics and membership integration

Revision ID: 1793a960829d
Revises: cb8e4a126f06, d34ca9a40914
Create Date: 2026-12-14 19:34:20.747126

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '1793a960829d'
down_revision: Union[str, Sequence[str], None] = ('cb8e4a126f06', 'd34ca9a40914')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
