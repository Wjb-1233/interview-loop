"""Deduplicate text turns and index the ordered video queue."""

import sqlalchemy as sa
from alembic import op

revision = "20261220_0053"
down_revision = "20261124_0052"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "turn_receipts",
        sa.Column(
            "session_id",
            sa.String(36),
            sa.ForeignKey("training_sessions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("request_id", sa.String(36), primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("response", sa.JSON(), nullable=True),
    )
    op.add_column("lesson_video_jobs", sa.Column("lease_id", sa.String(36), nullable=True))
    op.create_index("idx_lesson_queue", "lesson_video_jobs", ["status", "updated_at", "id"])


def downgrade():
    op.drop_index("idx_lesson_queue", table_name="lesson_video_jobs")
    op.drop_column("lesson_video_jobs", "lease_id")
    op.drop_table("turn_receipts")
