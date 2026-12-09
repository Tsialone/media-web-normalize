"""Normalize jobs into job_types, jobs, and transcode_jobs (3NF)

Revision ID: 0004_normalized_jobs
Revises: 0003_file_specifications
Create Date: 2026-12-09 13:05:00
"""
from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0004_normalized_jobs"
down_revision = "0003_file_specifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_types",
        sa.Column("job_type_id", sa.String(length=64), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_job_types_code", "job_types", ["code"], unique=True)

    now = datetime.now(UTC)
    job_types_table = sa.table(
        "job_types",
        sa.column("job_type_id", sa.String(length=64)),
        sa.column("code", sa.String(length=32)),
        sa.column("label", sa.String(length=64)),
        sa.column("description", sa.Text()),
        sa.column("is_active", sa.Boolean()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        job_types_table,
        [
            {
                "job_type_id": "jt_transcode",
                "code": "transcode",
                "label": "Transcodage vidéo",
                "description": "Normalisation vidéo vers MP4 Web universel.",
                "is_active": True,
                "created_at": now,
            },
            {
                "job_type_id": "jt_rclone_upload",
                "code": "rclone_upload",
                "label": "Upload rclone",
                "description": "Transfert asynchrone vers un stockage distant rclone.",
                "is_active": True,
                "created_at": now,
            },
        ],
    )

    op.create_table(
        "jobs_normalized",
        sa.Column("job_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=64),
            sa.ForeignKey("users.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_type_id",
            sa.String(length=64),
            sa.ForeignKey("job_types.job_type_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "source_file_id",
            sa.String(length=64),
            sa.ForeignKey("files.file_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "output_file_id",
            sa.String(length=64),
            sa.ForeignKey("files.file_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("progress_percent", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("progress_label", sa.String(length=128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "transcode_jobs",
        sa.Column(
            "job_id",
            sa.String(length=64),
            sa.ForeignKey("jobs_normalized.job_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("preferred_audio_lang", sa.String(length=16), nullable=True),
        sa.Column(
            "processing_device",
            sa.String(length=16),
            nullable=False,
            server_default="cpu",
        ),
        sa.Column(
            "ffmpeg_preset",
            sa.String(length=32),
            nullable=False,
            server_default="veryfast",
        ),
        sa.Column("video_crf", sa.Integer(), nullable=False, server_default=sa.text("23")),
        sa.Column("action", sa.String(length=64), nullable=True),
        sa.Column("web_score_percent", sa.Float(), nullable=True),
    )

    # Migre les éventuels jobs existants (hors `uploading`) vers la structure normalisée
    op.execute(
        """
        INSERT INTO jobs_normalized (
            job_id, user_id, job_type_id, status, source_file_id, output_file_id,
            progress_percent, progress_label, error_message, created_at, updated_at, expires_at
        )
        SELECT
            job_id, user_id, 'jt_transcode',
            CASE WHEN status = 'uploading' THEN 'failed' ELSE status END,
            source_file_id, output_file_id,
            progress_percent, progress_label, error_message, created_at, updated_at, expires_at
        FROM jobs
        """
    )
    op.execute(
        """
        INSERT INTO transcode_jobs (
            job_id, preferred_audio_lang, processing_device, ffmpeg_preset,
            video_crf, action, web_score_percent
        )
        SELECT
            job_id, preferred_audio_lang, processing_device, ffmpeg_preset,
            video_crf, action, web_score_percent
        FROM jobs
        """
    )

    op.drop_table("jobs")
    op.rename_table("jobs_normalized", "jobs")
    op.create_index("ix_jobs_status_created", "jobs", ["status", "created_at"], unique=False)
    op.create_index("ix_jobs_user_created", "jobs", ["user_id", "created_at"], unique=False)
    op.create_index("ix_jobs_source_file_id", "jobs", ["source_file_id"], unique=False)
    op.create_index("ix_jobs_job_type_id", "jobs", ["job_type_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_jobs_job_type_id", table_name="jobs")
    op.drop_index("ix_jobs_source_file_id", table_name="jobs")
    op.drop_index("ix_jobs_user_created", table_name="jobs")
    op.drop_index("ix_jobs_status_created", table_name="jobs")
    op.drop_table("transcode_jobs")
    op.drop_table("jobs")
    op.drop_index("ix_job_types_code", table_name="job_types")
    op.drop_table("job_types")
