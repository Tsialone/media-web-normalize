"""Add files table and link source/output file IDs on jobs

Revision ID: 0002_files_table
Revises: 0001_initial
Create Date: 2026-12-07 18:40:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_files_table"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "files",
        sa.Column("file_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=64),
            sa.ForeignKey("users.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_type", sa.String(length=32), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "source_file_id",
            sa.String(length=64),
            sa.ForeignKey("files.file_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_files_user_created", "files", ["user_id", "created_at"], unique=False)
    op.create_index("ix_files_user_type", "files", ["user_id", "file_type"], unique=False)
    op.create_index("ix_files_expires_at", "files", ["expires_at"], unique=False)

    with op.batch_alter_table("jobs") as batch_op:
        batch_op.add_column(sa.Column("source_file_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("output_file_id", sa.String(length=64), nullable=True))
        batch_op.create_foreign_key(
            "fk_jobs_source_file_id_files",
            "files",
            ["source_file_id"],
            ["file_id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_jobs_output_file_id_files",
            "files",
            ["output_file_id"],
            ["file_id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_jobs_source_file_id", ["source_file_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("jobs") as batch_op:
        batch_op.drop_index("ix_jobs_source_file_id")
        batch_op.drop_constraint("fk_jobs_output_file_id_files", type_="foreignkey")
        batch_op.drop_constraint("fk_jobs_source_file_id_files", type_="foreignkey")
        batch_op.drop_column("output_file_id")
        batch_op.drop_column("source_file_id")

    op.drop_index("ix_files_expires_at", table_name="files")
    op.drop_index("ix_files_user_type", table_name="files")
    op.drop_index("ix_files_user_created", table_name="files")
    op.drop_table("files")
