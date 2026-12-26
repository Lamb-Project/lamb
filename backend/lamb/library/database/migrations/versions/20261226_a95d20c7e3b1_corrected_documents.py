"""Prepare the passages of a corrected document again."""

import sqlalchemy as sa
from alembic import op

revision = "a95d20c7e3b1"
down_revision = "e7a3c5b9d104"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("knowledge_sources", sa.Column("changed_at", sa.DateTime()))


def downgrade() -> None:
    op.drop_column("knowledge_sources", "changed_at")
