"""Record file cleanup in the same transaction that removes a library or item."""

import sqlalchemy as sa
from alembic import op

revision = "bf0295ca8146"
down_revision = "6e9a1d73b015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "file_cleanup",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("organization_id", sa.String()),
        sa.Column("library_id", sa.String()),
        sa.Column("item_id", sa.String()),
        sa.Column("uploads", sa.Text()),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("requested_at", sa.DateTime(), nullable=False),
        sa.Column("next_attempt", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime()),
    )
    op.create_index("idx_cleanup_due", "file_cleanup", ["completed_at", "next_attempt"])
    op.create_index("idx_cleanup_target", "file_cleanup", ["library_id", "item_id"])


def downgrade() -> None:
    active = sa.text("SELECT 1 FROM file_cleanup WHERE completed_at IS NULL LIMIT 1")
    if op.get_bind().execute(active).first():
        raise RuntimeError("Wait for pending Library Manager file cleanup before downgrade.")
    op.drop_table("file_cleanup")
