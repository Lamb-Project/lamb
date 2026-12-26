"""A short summary of each document."""

import sqlalchemy as sa
from alembic import op

revision = "d3f81b6c4e27"
down_revision = "a95d20c7e3b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_summaries",
        sa.Column("item_id", sa.String(), sa.ForeignKey("content_items.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("text", sa.Text()),
        sa.Column("corrected", sa.Boolean(), nullable=False),
        sa.Column("problem", sa.String()),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_document_summaries_due", "document_summaries", ["status", "next_attempt"])


def downgrade() -> None:
    op.drop_table("document_summaries")
