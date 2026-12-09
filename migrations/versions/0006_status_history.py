"""Normalisation des statuts (`statuses`) et historique (`file_statuses`, `job_statuses`).

Revision ID: 0006_status_history
Revises: 0005_normalized_files
Create Date: 2026-12-09 13:34:00
"""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision = "0006_status_history"
down_revision = "0005_normalized_files"
branch_labels = None
depends_on = None

_STATUSES_SEED = [
    ("st_file_uploading", "files", "uploading", "Upload en cours"),
    ("st_file_ready", "files", "ready", "Prêt"),
    ("st_file_failed", "files", "failed", "Échec"),
    ("st_job_pending", "jobs", "pending", "En attente"),
    ("st_job_running", "jobs", "running", "En cours"),
    ("st_job_completed", "jobs", "completed", "Terminé"),
    ("st_job_rejected", "jobs", "rejected", "Rejeté"),
    ("st_job_failed", "jobs", "failed", "Échec"),
]


def upgrade() -> None:
    op.create_table(
        "statuses",
        sa.Column("status_id", sa.String(length=64), nullable=False),
        sa.Column("entity_name", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("status_id"),
        sa.UniqueConstraint("entity_name", "code", name="uq_statuses_entity_code"),
    )
    op.create_index("ix_statuses_entity_code", "statuses", ["entity_name", "code"], unique=False)

    now = datetime.now(UTC)
    statuses_table = sa.table(
        "statuses",
        sa.column("status_id", sa.String(length=64)),
        sa.column("entity_name", sa.String(length=64)),
        sa.column("code", sa.String(length=32)),
        sa.column("label", sa.String(length=128)),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        statuses_table,
        [
            {
                "status_id": st_id,
                "entity_name": entity_name,
                "code": code,
                "label": label,
                "created_at": now,
            }
            for st_id, entity_name, code, label in _STATUSES_SEED
        ],
    )

    op.create_table(
        "file_statuses",
        sa.Column("file_status_id", sa.String(length=64), nullable=False),
        sa.Column("file_id", sa.String(length=64), nullable=False),
        sa.Column("status_id", sa.String(length=64), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["files.file_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["status_id"], ["statuses.status_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("file_status_id"),
    )
    op.create_index("ix_file_statuses_file_changed", "file_statuses", ["file_id", "changed_at"], unique=False)
    op.create_index("ix_file_statuses_status_id", "file_statuses", ["status_id"], unique=False)

    op.create_table(
        "job_statuses",
        sa.Column("job_status_id", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("status_id", sa.String(length=64), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.job_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["status_id"], ["statuses.status_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("job_status_id"),
    )
    op.create_index("ix_job_statuses_job_changed", "job_statuses", ["job_id", "changed_at"], unique=False)
    op.create_index("ix_job_statuses_status_id", "job_statuses", ["status_id"], unique=False)

    op.add_column("files", sa.Column("status_id", sa.String(length=64), nullable=True))
    op.add_column("jobs", sa.Column("status_id", sa.String(length=64), nullable=True))

    conn = op.get_bind()
    status_map = {(entity, code): st_id for st_id, entity, code, _ in _STATUSES_SEED}

    file_rows = conn.execute(sa.text("SELECT file_id, status, updated_at FROM files")).fetchall()
    for row in file_rows:
        st_id = status_map.get(("files", row.status), "st_file_failed")
        conn.execute(
            sa.text("UPDATE files SET status_id = :st_id WHERE file_id = :file_id"),
            {"st_id": st_id, "file_id": row.file_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO file_statuses (file_status_id, file_id, status_id, changed_at) "
                "VALUES (:id, :file_id, :st_id, :changed_at)"
            ),
            {
                "id": uuid4().hex,
                "file_id": row.file_id,
                "st_id": st_id,
                "changed_at": row.updated_at or now,
            },
        )

    job_rows = conn.execute(sa.text("SELECT job_id, status, updated_at FROM jobs")).fetchall()
    for row in job_rows:
        st_id = status_map.get(("jobs", row.status), "st_job_failed")
        conn.execute(
            sa.text("UPDATE jobs SET status_id = :st_id WHERE job_id = :job_id"),
            {"st_id": st_id, "job_id": row.job_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO job_statuses (job_status_id, job_id, status_id, changed_at) "
                "VALUES (:id, :job_id, :st_id, :changed_at)"
            ),
            {
                "id": uuid4().hex,
                "job_id": row.job_id,
                "st_id": st_id,
                "changed_at": row.updated_at or now,
            },
        )

    with op.batch_alter_table("files") as batch_op:
        batch_op.alter_column("status_id", existing_type=sa.String(length=64), nullable=False)
        batch_op.create_foreign_key(
            "fk_files_status_id",
            "statuses",
            ["status_id"],
            ["status_id"],
            ondelete="RESTRICT",
        )
        batch_op.drop_column("status")
    op.create_index("ix_files_status_id", "files", ["status_id"], unique=False)

    op.drop_index("ix_jobs_status_created", table_name="jobs")
    with op.batch_alter_table("jobs") as batch_op:
        batch_op.alter_column("status_id", existing_type=sa.String(length=64), nullable=False)
        batch_op.create_foreign_key(
            "fk_jobs_status_id",
            "statuses",
            ["status_id"],
            ["status_id"],
            ondelete="RESTRICT",
        )
        batch_op.drop_column("status")
    op.create_index("ix_jobs_status_created", "jobs", ["status_id", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_jobs_status_created", table_name="jobs")
    with op.batch_alter_table("jobs") as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=32), nullable=True))

    op.drop_index("ix_files_status_id", table_name="files")
    with op.batch_alter_table("files") as batch_op:
        batch_op.add_column(sa.Column("status", sa.String(length=32), nullable=True))

    conn = op.get_bind()
    for row in conn.execute(
        sa.text("SELECT f.file_id, s.code FROM files f JOIN statuses s ON s.status_id = f.status_id")
    ).fetchall():
        conn.execute(
            sa.text("UPDATE files SET status = :code WHERE file_id = :id"),
            {"code": row.code, "id": row.file_id},
        )
    for row in conn.execute(
        sa.text("SELECT j.job_id, s.code FROM jobs j JOIN statuses s ON s.status_id = j.status_id")
    ).fetchall():
        conn.execute(
            sa.text("UPDATE jobs SET status = :code WHERE job_id = :id"),
            {"code": row.code, "id": row.job_id},
        )

    with op.batch_alter_table("jobs") as batch_op:
        batch_op.alter_column("status", existing_type=sa.String(length=32), nullable=False)
        batch_op.drop_constraint("fk_jobs_status_id", type_="foreignkey")
        batch_op.drop_column("status_id")
    op.create_index("ix_jobs_status_created", "jobs", ["status", "created_at"], unique=False)

    with op.batch_alter_table("files") as batch_op:
        batch_op.alter_column("status", existing_type=sa.String(length=32), nullable=False)
        batch_op.drop_constraint("fk_files_status_id", type_="foreignkey")
        batch_op.drop_column("status_id")

    op.drop_index("ix_job_statuses_status_id", table_name="job_statuses")
    op.drop_index("ix_job_statuses_job_changed", table_name="job_statuses")
    op.drop_table("job_statuses")

    op.drop_index("ix_file_statuses_status_id", table_name="file_statuses")
    op.drop_index("ix_file_statuses_file_changed", table_name="file_statuses")
    op.drop_table("file_statuses")

    op.drop_index("ix_statuses_entity_code", table_name="statuses")
    op.drop_table("statuses")
