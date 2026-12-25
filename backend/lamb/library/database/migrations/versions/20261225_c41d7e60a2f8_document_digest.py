"""Recognise a document that is already in its Library."""

import sqlalchemy as sa
from alembic import op

revision = "c41d7e60a2f8"
down_revision = "bf0295ca8146"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("content_items", sa.Column("content_sha256", sa.String()))
    op.create_index("idx_items_digest", "content_items", ["library_id", "content_sha256"])


def downgrade() -> None:
    op.drop_index("idx_items_digest", "content_items")
    op.drop_column("content_items", "content_sha256")
