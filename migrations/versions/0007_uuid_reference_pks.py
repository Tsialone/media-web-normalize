"""Remplace les PK préfixées de `job_types`, `file_types` et `statuses` par des UUID (`uuid4().hex`).

Revision ID: 0007_uuid_reference_pks
Revises: 0006_status_history
Create Date: 2026-12-09 13:57:00
"""
from __future__ import annotations

import re
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision = "0007_uuid_reference_pks"
down_revision = "0006_status_history"
branch_labels = None
depends_on = None

_UUID_HEX_RE = re.compile(r"^[0-9a-f]{32}$")


def _is_uuid_hex(value: str) -> bool:
    return bool(_UUID_HEX_RE.match(value))


def upgrade() -> None:
    conn = op.get_bind()

    # 1. job_types -> jobs.job_type_id
    job_types = conn.execute(
        sa.text("SELECT job_type_id, code, label, description, is_active, created_at FROM job_types")
    ).fetchall()
    for row in job_types:
        if _is_uuid_hex(row.job_type_id):
            continue
        new_id = uuid4().hex
        conn.execute(
            sa.text("UPDATE job_types SET code = :tmp_code WHERE job_type_id = :old_id"),
            {"tmp_code": f"__old__{row.code}", "old_id": row.job_type_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO job_types (job_type_id, code, label, description, is_active, created_at) "
                "VALUES (:new_id, :code, :label, :description, :is_active, :created_at)"
            ),
            {
                "new_id": new_id,
                "code": row.code,
                "label": row.label,
                "description": row.description,
                "is_active": row.is_active,
                "created_at": row.created_at,
            },
        )
        conn.execute(
            sa.text("UPDATE jobs SET job_type_id = :new_id WHERE job_type_id = :old_id"),
            {"new_id": new_id, "old_id": row.job_type_id},
        )
        conn.execute(
            sa.text("DELETE FROM job_types WHERE job_type_id = :old_id"),
            {"old_id": row.job_type_id},
        )

    # 2. file_types -> files.file_type_id
    file_types = conn.execute(
        sa.text("SELECT file_type_id, code, label, created_at FROM file_types")
    ).fetchall()
    for row in file_types:
        if _is_uuid_hex(row.file_type_id):
            continue
        new_id = uuid4().hex
        conn.execute(
            sa.text("UPDATE file_types SET code = :tmp_code WHERE file_type_id = :old_id"),
            {"tmp_code": f"__old__{row.code}", "old_id": row.file_type_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO file_types (file_type_id, code, label, created_at) "
                "VALUES (:new_id, :code, :label, :created_at)"
            ),
            {
                "new_id": new_id,
                "code": row.code,
                "label": row.label,
                "created_at": row.created_at,
            },
        )
        conn.execute(
            sa.text("UPDATE files SET file_type_id = :new_id WHERE file_type_id = :old_id"),
            {"new_id": new_id, "old_id": row.file_type_id},
        )
        conn.execute(
            sa.text("DELETE FROM file_types WHERE file_type_id = :old_id"),
            {"old_id": row.file_type_id},
        )

    # 3. statuses -> files.status_id, jobs.status_id, file_statuses.status_id, job_statuses.status_id
    statuses = conn.execute(
        sa.text("SELECT status_id, entity_name, code, label, created_at FROM statuses")
    ).fetchall()
    for row in statuses:
        if _is_uuid_hex(row.status_id):
            continue
        new_id = uuid4().hex
        conn.execute(
            sa.text("UPDATE statuses SET code = :tmp_code WHERE status_id = :old_id"),
            {"tmp_code": f"__old__{row.code}", "old_id": row.status_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO statuses (status_id, entity_name, code, label, created_at) "
                "VALUES (:new_id, :entity_name, :code, :label, :created_at)"
            ),
            {
                "new_id": new_id,
                "entity_name": row.entity_name,
                "code": row.code,
                "label": row.label,
                "created_at": row.created_at,
            },
        )
        for table_name in ("files", "jobs", "file_statuses", "job_statuses"):
            conn.execute(
                sa.text(f"UPDATE {table_name} SET status_id = :new_id WHERE status_id = :old_id"),
                {"new_id": new_id, "old_id": row.status_id},
            )
        conn.execute(
            sa.text("DELETE FROM statuses WHERE status_id = :old_id"),
            {"old_id": row.status_id},
        )


def downgrade() -> None:
    pass
