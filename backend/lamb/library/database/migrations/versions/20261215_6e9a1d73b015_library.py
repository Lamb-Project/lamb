"""Freeze the five active Library Manager tables from the pre-Alembic service.

The same definition checks legacy installations before they are stamped.
Keep this revision independent of future changes to database.models.
"""

import sqlalchemy as sa
from alembic import op

revision = "6e9a1d73b015"
down_revision = None
branch_labels = None
depends_on = None


def baseline_metadata() -> sa.MetaData:
    schema = sa.MetaData()
    import_jobs = sa.Table(
        "import_jobs",
        schema,
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("content_item_id", sa.String(), nullable=False),
        sa.Column("library_id", sa.String(), nullable=False),
        sa.Column("organization_id", sa.String(), nullable=False),
        sa.Column("source_type", sa.String(), nullable=False),
        sa.Column("plugin_name", sa.String(), nullable=False),
        sa.Column("plugin_params", sa.Text(), nullable=True),
        sa.Column("source_path", sa.String(), nullable=True),
        sa.Column("source_url", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    sa.Index("idx_import_jobs_item", import_jobs.c.content_item_id)
    sa.Index("idx_import_jobs_status", import_jobs.c.status)
    sa.Index("idx_import_jobs_status_created", import_jobs.c.status, import_jobs.c.created_at)
    sa.Table(
        "organizations",
        schema,
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    sa.Table(
        "libraries",
        schema,
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("organization_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("import_config", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "name", name="uq_library_org_name"),
    )
    content_items = sa.Table(
        "content_items",
        schema,
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("library_id", sa.String(), nullable=False),
        sa.Column("organization_id", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("source_type", sa.String(), nullable=False),
        sa.Column("original_filename", sa.String(), nullable=True),
        sa.Column("content_type", sa.String(), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=True),
        sa.Column("source_url", sa.String(), nullable=True),
        sa.Column("base_path", sa.String(), nullable=False),
        sa.Column("original_path", sa.String(), nullable=True),
        sa.Column("full_markdown_path", sa.String(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("image_count", sa.Integer(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("permalink_base", sa.String(), nullable=False),
        sa.Column("metadata", sa.Text(), nullable=True),
        sa.Column("import_plugin", sa.String(), nullable=False),
        sa.Column("import_params", sa.Text(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("processing_stats", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["library_id"], ["libraries.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    sa.Index("idx_content_items_library", content_items.c.library_id)
    sa.Index("idx_content_items_org", content_items.c.organization_id)
    sa.Index("idx_content_items_status", content_items.c.status)
    content_images = sa.Table(
        "content_images",
        schema,
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("content_item_id", sa.String(), nullable=False),
        sa.Column("image_path", sa.String(), nullable=False),
        sa.Column("llm_description", sa.Text(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["content_item_id"], ["content_items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    sa.Index("idx_content_images_item", content_images.c.content_item_id)
    return schema


def upgrade() -> None:
    for table in baseline_metadata().sorted_tables:
        op.execute(sa.schema.CreateTable(table))
        for index in sorted(table.indexes, key=lambda idx: idx.name):
            op.execute(sa.schema.CreateIndex(index))


def downgrade() -> None:
    # Production rollback is a database + content restore. Never erase imports.
    tables = list(reversed(baseline_metadata().sorted_tables))
    if any(op.get_bind().execute(sa.select(1).select_from(t).limit(1)).first() for t in tables):
        raise RuntimeError("Cannot remove a populated Library Manager baseline.")
    for table in tables:
        op.drop_table(table.name)
