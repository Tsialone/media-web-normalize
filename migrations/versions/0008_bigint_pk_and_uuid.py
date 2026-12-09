"""Conversion globale des PK/FK en BIGINT auto-incrémenté + colonne `uuid` UNIQUE sur chaque table.

Revision ID: 0008_bigint_pk_and_uuid
Revises: 0007_uuid_reference_pks
Create Date: 2026-12-09 14:05:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_bigint_pk_and_uuid"
down_revision = "0007_uuid_reference_pks"
branch_labels = None
depends_on = None

_PK_INT = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    conn = op.get_bind()

    # Lecture des données existantes avant reconstruction
    old_users = conn.execute(
        sa.text("SELECT user_id, email, username, password_hash, is_active, created_at FROM users")
    ).fetchall()
    old_statuses = conn.execute(
        sa.text("SELECT status_id, entity_name, code, label, created_at FROM statuses")
    ).fetchall()
    old_file_types = conn.execute(
        sa.text("SELECT file_type_id, code, label, created_at FROM file_types")
    ).fetchall()
    old_job_types = conn.execute(
        sa.text("SELECT job_type_id, code, label, description, is_active, created_at FROM job_types")
    ).fetchall()
    old_files = conn.execute(
        sa.text(
            "SELECT file_id, user_id, file_type_id, status_id, original_filename, mime_type, "
            "storage_path, size_bytes, source_file_id, created_at, updated_at, expires_at FROM files"
        )
    ).fetchall()
    old_file_statuses = conn.execute(
        sa.text("SELECT file_status_id, file_id, status_id, changed_at FROM file_statuses")
    ).fetchall()
    old_file_specs = conn.execute(
        sa.text(
            "SELECT file_id, user_id, is_healthy, has_video_stream, web_score_percent, "
            "compatibility_level, recommended_action, preferred_audio_lang, health_check_mode, "
            "payload_json, computed_at, updated_at FROM file_specifications"
        )
    ).fetchall()
    old_jobs = conn.execute(
        sa.text(
            "SELECT job_id, user_id, job_type_id, status_id, source_file_id, output_file_id, "
            "progress_percent, progress_label, error_message, created_at, updated_at, expires_at FROM jobs"
        )
    ).fetchall()
    old_job_statuses = conn.execute(
        sa.text("SELECT job_status_id, job_id, status_id, changed_at FROM job_statuses")
    ).fetchall()
    old_transcode_jobs = conn.execute(
        sa.text(
            "SELECT job_id, preferred_audio_lang, processing_device, ffmpeg_preset, "
            "video_crf, action, web_score_percent FROM transcode_jobs"
        )
    ).fetchall()

    # Suppression des anciennes tables dans l'ordre inverse des FK
    for table_name in (
        "transcode_jobs",
        "job_statuses",
        "jobs",
        "job_types",
        "file_specifications",
        "file_statuses",
        "files",
        "file_types",
        "statuses",
        "users",
    ):
        op.drop_table(table_name)

    # Recréation des tables avec PK BIGINT auto-incrémentée + uuid UNIQUE
    op.create_table(
        "users",
        sa.Column("user_id", _PK_INT, autoincrement=True, nullable=False),
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("uuid"),
        sa.UniqueConstraint("email"),
        sa.UniqueConstraint("username"),
    )
    op.create_index("ix_users_uuid", "users", ["uuid"], unique=True)
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    op.create_table(
        "statuses",
        sa.Column("status_id", _PK_INT, autoincrement=True, nullable=False),
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("entity_name", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("status_id"),
        sa.UniqueConstraint("uuid"),
        sa.UniqueConstraint("entity_name", "code", name="uq_statuses_entity_code"),
    )
    op.create_index("ix_statuses_uuid", "statuses", ["uuid"], unique=True)
    op.create_index("ix_statuses_entity_code", "statuses", ["entity_name", "code"], unique=False)

    op.create_table(
        "file_types",
        sa.Column("file_type_id", _PK_INT, autoincrement=True, nullable=False),
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("file_type_id"),
        sa.UniqueConstraint("uuid"),
        sa.UniqueConstraint("code"),
    )
    op.create_index("ix_file_types_uuid", "file_types", ["uuid"], unique=True)
    op.create_index("ix_file_types_code", "file_types", ["code"], unique=True)

    op.create_table(
        "files",
        sa.Column("file_id", _PK_INT, autoincrement=True, nullable=False),
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("user_id", _PK_INT, nullable=False),
        sa.Column("file_type_id", _PK_INT, nullable=False),
        sa.Column("status_id", _PK_INT, nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("source_file_id", _PK_INT, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["file_type_id"], ["file_types.file_type_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["status_id"], ["statuses.status_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_file_id"], ["files.file_id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("file_id"),
        sa.UniqueConstraint("uuid"),
    )
    op.create_index("ix_files_uuid", "files", ["uuid"], unique=True)
    op.create_index("ix_files_user_created", "files", ["user_id", "created_at"], unique=False)
    op.create_index("ix_files_user_type", "files", ["user_id", "file_type_id"], unique=False)
    op.create_index("ix_files_status_id", "files", ["status_id"], unique=False)
    op.create_index("ix_files_expires_at", "files", ["expires_at"], unique=False)

    op.create_table(
        "file_statuses",
        sa.Column("file_status_id", _PK_INT, autoincrement=True, nullable=False),
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("file_id", _PK_INT, nullable=False),
        sa.Column("status_id", _PK_INT, nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["files.file_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["status_id"], ["statuses.status_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("file_status_id"),
        sa.UniqueConstraint("uuid"),
    )
    op.create_index("ix_file_statuses_uuid", "file_statuses", ["uuid"], unique=True)
    op.create_index("ix_file_statuses_file_changed", "file_statuses", ["file_id", "changed_at"], unique=False)
    op.create_index("ix_file_statuses_status_id", "file_statuses", ["status_id"], unique=False)

    op.create_table(
        "file_specifications",
        sa.Column("file_id", _PK_INT, nullable=False),
        sa.Column("user_id", _PK_INT, nullable=False),
        sa.Column("is_healthy", sa.Boolean(), nullable=False),
        sa.Column("has_video_stream", sa.Boolean(), nullable=False),
        sa.Column("web_score_percent", sa.Float(), nullable=True),
        sa.Column("compatibility_level", sa.String(length=32), nullable=True),
        sa.Column("recommended_action", sa.String(length=32), nullable=False),
        sa.Column("preferred_audio_lang", sa.String(length=16), nullable=True),
        sa.Column("health_check_mode", sa.String(length=16), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["files.file_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("file_id"),
    )
    op.create_index("ix_file_specifications_user_id", "file_specifications", ["user_id"], unique=False)
    op.create_index("ix_file_specifications_action", "file_specifications", ["recommended_action"], unique=False)

    op.create_table(
        "job_types",
        sa.Column("job_type_id", _PK_INT, autoincrement=True, nullable=False),
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("job_type_id"),
        sa.UniqueConstraint("uuid"),
        sa.UniqueConstraint("code"),
    )
    op.create_index("ix_job_types_uuid", "job_types", ["uuid"], unique=True)
    op.create_index("ix_job_types_code", "job_types", ["code"], unique=True)

    op.create_table(
        "jobs",
        sa.Column("job_id", _PK_INT, autoincrement=True, nullable=False),
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("user_id", _PK_INT, nullable=False),
        sa.Column("job_type_id", _PK_INT, nullable=False),
        sa.Column("status_id", _PK_INT, nullable=False),
        sa.Column("source_file_id", _PK_INT, nullable=True),
        sa.Column("output_file_id", _PK_INT, nullable=True),
        sa.Column("progress_percent", sa.Float(), nullable=False),
        sa.Column("progress_label", sa.String(length=128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_type_id"], ["job_types.job_type_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["status_id"], ["statuses.status_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_file_id"], ["files.file_id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["output_file_id"], ["files.file_id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("job_id"),
        sa.UniqueConstraint("uuid"),
    )
    op.create_index("ix_jobs_uuid", "jobs", ["uuid"], unique=True)
    op.create_index("ix_jobs_status_created", "jobs", ["status_id", "created_at"], unique=False)
    op.create_index("ix_jobs_user_created", "jobs", ["user_id", "created_at"], unique=False)
    op.create_index("ix_jobs_source_file_id", "jobs", ["source_file_id"], unique=False)
    op.create_index("ix_jobs_job_type_id", "jobs", ["job_type_id"], unique=False)

    op.create_table(
        "job_statuses",
        sa.Column("job_status_id", _PK_INT, autoincrement=True, nullable=False),
        sa.Column("uuid", sa.String(length=36), nullable=False),
        sa.Column("job_id", _PK_INT, nullable=False),
        sa.Column("status_id", _PK_INT, nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.job_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["status_id"], ["statuses.status_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("job_status_id"),
        sa.UniqueConstraint("uuid"),
    )
    op.create_index("ix_job_statuses_uuid", "job_statuses", ["uuid"], unique=True)
    op.create_index("ix_job_statuses_job_changed", "job_statuses", ["job_id", "changed_at"], unique=False)
    op.create_index("ix_job_statuses_status_id", "job_statuses", ["status_id"], unique=False)

    op.create_table(
        "transcode_jobs",
        sa.Column("job_id", _PK_INT, nullable=False),
        sa.Column("preferred_audio_lang", sa.String(length=16), nullable=True),
        sa.Column("processing_device", sa.String(length=16), nullable=False),
        sa.Column("ffmpeg_preset", sa.String(length=32), nullable=False),
        sa.Column("video_crf", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=True),
        sa.Column("web_score_percent", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.job_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("job_id"),
    )

    # Réinsertion avec mapping UUID -> BIGINT PK
    user_map: dict[str, int] = {}
    for row in old_users:
        res = conn.execute(
            sa.text(
                "INSERT INTO users (uuid, email, username, password_hash, is_active, created_at) "
                "VALUES (:uuid, :email, :username, :password_hash, :is_active, :created_at) "
                "RETURNING user_id"
            ),
            {
                "uuid": row.user_id,
                "email": row.email,
                "username": row.username,
                "password_hash": row.password_hash,
                "is_active": row.is_active,
                "created_at": row.created_at,
            },
        )
        user_map[row.user_id] = int(res.scalar_one())

    status_map: dict[str, int] = {}
    for row in old_statuses:
        res = conn.execute(
            sa.text(
                "INSERT INTO statuses (uuid, entity_name, code, label, created_at) "
                "VALUES (:uuid, :entity_name, :code, :label, :created_at) "
                "RETURNING status_id"
            ),
            {
                "uuid": row.status_id,
                "entity_name": row.entity_name,
                "code": row.code,
                "label": row.label,
                "created_at": row.created_at,
            },
        )
        status_map[row.status_id] = int(res.scalar_one())

    file_type_map: dict[str, int] = {}
    for row in old_file_types:
        res = conn.execute(
            sa.text(
                "INSERT INTO file_types (uuid, code, label, created_at) "
                "VALUES (:uuid, :code, :label, :created_at) "
                "RETURNING file_type_id"
            ),
            {
                "uuid": row.file_type_id,
                "code": row.code,
                "label": row.label,
                "created_at": row.created_at,
            },
        )
        file_type_map[row.file_type_id] = int(res.scalar_one())

    job_type_map: dict[str, int] = {}
    for row in old_job_types:
        res = conn.execute(
            sa.text(
                "INSERT INTO job_types (uuid, code, label, description, is_active, created_at) "
                "VALUES (:uuid, :code, :label, :description, :is_active, :created_at) "
                "RETURNING job_type_id"
            ),
            {
                "uuid": row.job_type_id,
                "code": row.code,
                "label": row.label,
                "description": row.description,
                "is_active": row.is_active,
                "created_at": row.created_at,
            },
        )
        job_type_map[row.job_type_id] = int(res.scalar_one())

    file_map: dict[str, int] = {}
    for row in old_files:
        res = conn.execute(
            sa.text(
                "INSERT INTO files (uuid, user_id, file_type_id, status_id, original_filename, "
                "mime_type, storage_path, size_bytes, source_file_id, created_at, updated_at, expires_at) "
                "VALUES (:uuid, :user_id, :file_type_id, :status_id, :original_filename, "
                ":mime_type, :storage_path, :size_bytes, NULL, :created_at, :updated_at, :expires_at) "
                "RETURNING file_id"
            ),
            {
                "uuid": row.file_id,
                "user_id": user_map[row.user_id],
                "file_type_id": file_type_map[row.file_type_id],
                "status_id": status_map[row.status_id],
                "original_filename": row.original_filename,
                "mime_type": row.mime_type,
                "storage_path": row.storage_path,
                "size_bytes": row.size_bytes,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "expires_at": row.expires_at,
            },
        )
        file_map[row.file_id] = int(res.scalar_one())

    for row in old_files:
        if row.source_file_id and row.source_file_id in file_map:
            conn.execute(
                sa.text("UPDATE files SET source_file_id = :src_id WHERE file_id = :file_id"),
                {"src_id": file_map[row.source_file_id], "file_id": file_map[row.file_id]},
            )

    for row in old_file_statuses:
        conn.execute(
            sa.text(
                "INSERT INTO file_statuses (uuid, file_id, status_id, changed_at) "
                "VALUES (:uuid, :file_id, :status_id, :changed_at)"
            ),
            {
                "uuid": row.file_status_id,
                "file_id": file_map[row.file_id],
                "status_id": status_map[row.status_id],
                "changed_at": row.changed_at,
            },
        )

    for row in old_file_specs:
        conn.execute(
            sa.text(
                "INSERT INTO file_specifications (file_id, user_id, is_healthy, has_video_stream, "
                "web_score_percent, compatibility_level, recommended_action, preferred_audio_lang, "
                "health_check_mode, payload_json, computed_at, updated_at) "
                "VALUES (:file_id, :user_id, :is_healthy, :has_video_stream, :web_score_percent, "
                ":compatibility_level, :recommended_action, :preferred_audio_lang, "
                ":health_check_mode, :payload_json, :computed_at, :updated_at)"
            ),
            {
                "file_id": file_map[row.file_id],
                "user_id": user_map[row.user_id],
                "is_healthy": row.is_healthy,
                "has_video_stream": row.has_video_stream,
                "web_score_percent": row.web_score_percent,
                "compatibility_level": row.compatibility_level,
                "recommended_action": row.recommended_action,
                "preferred_audio_lang": row.preferred_audio_lang,
                "health_check_mode": row.health_check_mode,
                "payload_json": row.payload_json,
                "computed_at": row.computed_at,
                "updated_at": row.updated_at,
            },
        )

    job_map: dict[str, int] = {}
    for row in old_jobs:
        res = conn.execute(
            sa.text(
                "INSERT INTO jobs (uuid, user_id, job_type_id, status_id, source_file_id, output_file_id, "
                "progress_percent, progress_label, error_message, created_at, updated_at, expires_at) "
                "VALUES (:uuid, :user_id, :job_type_id, :status_id, :source_file_id, :output_file_id, "
                ":progress_percent, :progress_label, :error_message, :created_at, :updated_at, :expires_at) "
                "RETURNING job_id"
            ),
            {
                "uuid": row.job_id,
                "user_id": user_map[row.user_id],
                "job_type_id": job_type_map[row.job_type_id],
                "status_id": status_map[row.status_id],
                "source_file_id": file_map.get(row.source_file_id) if row.source_file_id else None,
                "output_file_id": file_map.get(row.output_file_id) if row.output_file_id else None,
                "progress_percent": row.progress_percent,
                "progress_label": row.progress_label,
                "error_message": row.error_message,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "expires_at": row.expires_at,
            },
        )
        job_map[row.job_id] = int(res.scalar_one())

    for row in old_job_statuses:
        conn.execute(
            sa.text(
                "INSERT INTO job_statuses (uuid, job_id, status_id, changed_at) "
                "VALUES (:uuid, :job_id, :status_id, :changed_at)"
            ),
            {
                "uuid": row.job_status_id,
                "job_id": job_map[row.job_id],
                "status_id": status_map[row.status_id],
                "changed_at": row.changed_at,
            },
        )

    for row in old_transcode_jobs:
        conn.execute(
            sa.text(
                "INSERT INTO transcode_jobs (job_id, preferred_audio_lang, processing_device, "
                "ffmpeg_preset, video_crf, action, web_score_percent) "
                "VALUES (:job_id, :preferred_audio_lang, :processing_device, "
                ":ffmpeg_preset, :video_crf, :action, :web_score_percent)"
            ),
            {
                "job_id": job_map[row.job_id],
                "preferred_audio_lang": row.preferred_audio_lang,
                "processing_device": row.processing_device,
                "ffmpeg_preset": row.ffmpeg_preset,
                "video_crf": row.video_crf,
                "action": row.action,
                "web_score_percent": row.web_score_percent,
            },
        )


def downgrade() -> None:
    pass
