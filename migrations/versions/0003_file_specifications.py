"""Add file_specifications cache table

Revision ID: 0003_file_specifications
Revises: 0002_files_table
Create Date: 2026-12-07 19:24:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_file_specifications"
down_revision = "0002_files_table"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "file_specifications",
        sa.Column(
            "file_id",
            sa.String(length=64),
            sa.ForeignKey("files.file_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.String(length=64),
            sa.ForeignKey("users.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("is_healthy", sa.Boolean(), nullable=False),
        sa.Column("has_video_stream", sa.Boolean(), nullable=False),
        sa.Column("web_score_percent", sa.Float(), nullable=True),
        sa.Column("compatibility_level", sa.String(length=32), nullable=True),
        sa.Column("recommended_action", sa.String(length=32), nullable=False),
        sa.Column("preferred_audio_lang", sa.String(length=16), nullable=True),
        sa.Column("health_check_mode", sa.String(length=16), nullable=False, server_default="sample"),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_file_specifications_user_id", "file_specifications", ["user_id"], unique=False)
    op.create_index(
        "ix_file_specifications_action",
        "file_specifications",
        ["recommended_action"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_file_specifications_action", table_name="file_specifications")
    op.drop_index("ix_file_specifications_user_id", table_name="file_specifications")
    op.drop_table("file_specifications")
