"""Normalisation 3FN de `files` (`file_types` -> `files`) et suppression de `role`.

Revision ID: 0005_normalized_files
Revises: 0004_normalized_jobs
Create Date: 2026-12-09 13:25:00
"""
from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0005_normalized_files"
down_revision = "0004_normalized_jobs"
branch_labels = None
depends_on = None

_FILE_TYPES_SEED = [
    ("ft_video", "video", "Vidéo"),
    ("ft_audio", "audio", "Audio"),
    ("ft_subtitle", "subtitle", "Sous-titres"),
    ("ft_image", "image", "Image"),
    ("ft_other", "other", "Autre"),
]


def upgrade() -> None:
    op.create_table(
        "file_types",
        sa.Column("file_type_id", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("file_type_id"),
        sa.UniqueConstraint("code"),
    )
    op.create_index("ix_file_types_code", "file_types", ["code"], unique=True)

    now = datetime.now(UTC)
    file_types_table = sa.table(
        "file_types",
        sa.column("file_type_id", sa.String(length=64)),
        sa.column("code", sa.String(length=32)),
        sa.column("label", sa.String(length=128)),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        file_types_table,
        [
            {"file_type_id": ft_id, "code": code, "label": label, "created_at": now}
            for ft_id, code, label in _FILE_TYPES_SEED
        ],
    )

    op.add_column("files", sa.Column("file_type_id", sa.String(length=64), nullable=True))

    conn = op.get_bind()
    code_to_id = {code: ft_id for ft_id, code, _ in _FILE_TYPES_SEED}
    rows = conn.execute(sa.text("SELECT file_id, file_type FROM files")).fetchall()
    for row in rows:
        ft_id = code_to_id.get(row.file_type, "ft_other")
        conn.execute(
            sa.text("UPDATE files SET file_type_id = :ft_id WHERE file_id = :file_id"),
            {"ft_id": ft_id, "file_id": row.file_id},
        )

    op.drop_index("ix_files_user_type", table_name="files")
    with op.batch_alter_table("files") as batch_op:
        batch_op.alter_column("file_type_id", existing_type=sa.String(length=64), nullable=False)
        batch_op.create_foreign_key(
            "fk_files_file_type_id",
            "file_types",
            ["file_type_id"],
            ["file_type_id"],
            ondelete="RESTRICT",
        )
        batch_op.drop_column("file_type")
        batch_op.drop_column("role")

    op.create_index("ix_files_user_type", "files", ["user_id", "file_type_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_files_user_type", table_name="files")
    with op.batch_alter_table("files") as batch_op:
        batch_op.add_column(sa.Column("file_type", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("role", sa.String(length=32), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT f.file_id, ft.code, f.source_file_id "
            "FROM files f JOIN file_types ft ON ft.file_type_id = f.file_type_id"
        )
    ).fetchall()
    for row in rows:
        role = "output" if row.source_file_id else "upload"
        conn.execute(
            sa.text("UPDATE files SET file_type = :ft, role = :role WHERE file_id = :file_id"),
            {"ft": row.code, "role": role, "file_id": row.file_id},
        )

    with op.batch_alter_table("files") as batch_op:
        batch_op.alter_column("file_type", existing_type=sa.String(length=32), nullable=False)
        batch_op.alter_column("role", existing_type=sa.String(length=32), nullable=False)
        batch_op.drop_constraint("fk_files_file_type_id", type_="foreignkey")
        batch_op.drop_column("file_type_id")

    op.create_index("ix_files_user_type", "files", ["user_id", "file_type"], unique=False)
    op.drop_index("ix_file_types_code", table_name="file_types")
    op.drop_table("file_types")
