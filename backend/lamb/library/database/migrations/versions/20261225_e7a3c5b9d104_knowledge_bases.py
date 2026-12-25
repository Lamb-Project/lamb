"""Knowledge Bases built from Library documents."""

import sqlalchemy as sa
from alembic import op

revision = "e7a3c5b9d104"
down_revision = "c41d7e60a2f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("organization_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "knowledge_builds",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("knowledge_base_id", sa.String(), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("settings", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_knowledge_builds_base", "knowledge_builds", ["knowledge_base_id", "active"])
    op.create_table(
        "knowledge_sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("build_id", sa.Integer(), sa.ForeignKey("knowledge_builds.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", sa.String(), sa.ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("problem", sa.String()),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt", sa.DateTime(), nullable=False),
        sa.Column("passage_count", sa.Integer(), nullable=False),
        sa.Column("dimensions", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("vectors", sa.LargeBinary()),
        sa.UniqueConstraint("build_id", "item_id", name="uq_knowledge_source"),
    )
    op.create_index("idx_knowledge_sources_item", "knowledge_sources", ["item_id"])
    op.create_index("idx_knowledge_sources_due", "knowledge_sources", ["status", "next_attempt"])
    op.create_table(
        "knowledge_passages",
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("knowledge_sources.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("headings", sa.Text()),
        sa.Column("first_page", sa.Integer()),
        sa.Column("last_page", sa.Integer()),
    )


def downgrade() -> None:
    for table in ("knowledge_passages", "knowledge_sources", "knowledge_builds", "knowledge_bases"):
        op.drop_table(table)
