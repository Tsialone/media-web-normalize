from __future__ import annotations

import io
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import inspect, text

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common import (
    AuthenticationError,
    DuplicateUserError,
    InvalidMediaError,
    JobNotFoundError,
    ResourceLimitError,
)
from transcodage.domain.files import (
    FileSpecifications,
    FileStatus,
    FileType,
    StoredFile,
)
from transcodage.domain.jobs import JobStatus, TranscodeJob
from transcodage.domain.media import (
    AudioStreamInfo,
    AudioTransform,
    CompatibilityMatrixReport,
    ContainerInfo,
    HealthReport,
    MediaProfile,
    NormalizationAction,
    NormalizationPlan,
    RequirementCheck,
    RequirementSeverity,
    RequirementStatus,
    SubtitleCategory,
    SubtitleStreamInfo,
    VideoStreamInfo,
    VideoTransform,
)
from transcodage.domain.users import User
from transcodage.infrastructure.persistence import (
    DatabaseManager,
    SQLAlchemyFileRepository,
    SQLAlchemyFileSpecificationsRepository,
    SQLAlchemyJobRepository,
    SQLAlchemyUserRepository,
)
from transcodage.infrastructure.security import PasswordHasher, TokenService
from transcodage.infrastructure.storage import LocalStorageBackend


class LocalStorageBackendTestCase(unittest.TestCase):
    """Vérifie le stockage streamé local, les limites anti-DoS et la purge."""

    def _create_storage(self, tmp_path: Path, max_file_size_mb: int = 1) -> LocalStorageBackend:
        config = PipelineConfig(
            default_api_inputs_dir=tmp_path / "api_inputs",
            default_output_dir=tmp_path / "outputs",
            max_file_size_mb=max_file_size_mb,
        )
        return LocalStorageBackend(config)

    def test_save_upload_and_cleanup_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            storage = self._create_storage(Path(tmp_dir), max_file_size_mb=1)
            payload = b"hello-video-stream" * 20
            saved_path, saved_size = storage.save_upload(
                "job-12345678",
                "../Mon Film (2025)!.mkv",
                io.BytesIO(payload),
            )

            self.assertEqual(saved_size, len(payload))
            self.assertTrue(saved_path.is_file())
            self.assertEqual(saved_path.read_bytes(), payload)

            output_path = storage.output_path_for("job-12345678", "Mon Film.mkv")
            self.assertEqual(output_path.name, "Mon_Film_job-1234.mp4")
            output_path.write_bytes(b"mp4-output")

            storage.delete_input_dir("job-12345678")
            self.assertFalse(saved_path.parent.exists())
            self.assertTrue(output_path.is_file())

            storage.delete_job_files("job-12345678", output_path=output_path)
            self.assertFalse(output_path.exists())

    def test_save_upload_rejects_empty_and_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            storage = self._create_storage(tmp_path)
            with self.assertRaises(InvalidMediaError):
                storage.save_upload("job-empty", "empty.mp4", io.BytesIO(b""))
            self.assertFalse((tmp_path / "api_inputs" / "job-empty").exists())

    def test_save_upload_aborts_when_exceeding_max_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            storage = self._create_storage(tmp_path, max_file_size_mb=1)
            oversized = io.BytesIO(b"x" * (1024 * 1024 + 64))
            with self.assertRaises(ResourceLimitError):
                storage.save_upload("job-oversize", "big.mkv", oversized)
            self.assertFalse((tmp_path / "api_inputs" / "job-oversize").exists())


class AuthServicesTestCase(unittest.TestCase):
    """Vérifie le hachage scrypt et les jetons JWT HS256."""

    def test_password_hasher_roundtrip(self) -> None:
        hasher = PasswordHasher()
        digest_one = hasher.hash_password("secret-123")
        digest_two = hasher.hash_password("secret-123")

        self.assertTrue(digest_one.startswith("scrypt$"))
        self.assertNotEqual(digest_one, digest_two)
        self.assertTrue(hasher.verify_password("secret-123", digest_one))
        self.assertFalse(hasher.verify_password("wrong-pass", digest_one))
        self.assertFalse(hasher.verify_password("secret-123", "invalid-format"))

        with self.assertRaises(ValueError):
            hasher.hash_password("123")

    def test_token_service_valid_expired_and_tampered(self) -> None:
        tokens = TokenService(secret_key="test-secret-key", expire_minutes=15)
        now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
        token = tokens.create_access_token(user_id="user-1", email="a@example.com", now=now)

        claims = tokens.decode_access_token(token, now=now + timedelta(minutes=5))
        self.assertEqual(claims["sub"], "user-1")
        self.assertEqual(claims["email"], "a@example.com")

        with self.assertRaises(AuthenticationError):
            tokens.decode_access_token(token, now=now + timedelta(minutes=20))

        header, payload, sig = token.split(".")
        tampered = f"{header}.{payload}.{'A' * len(sig)}"
        with self.assertRaises(AuthenticationError):
            tokens.decode_access_token(tampered, now=now)


class AlembicAndRepositoriesTestCase(unittest.TestCase):
    """Vérifie les migrations Alembic et les dépôts SQLAlchemy User/Job."""

    def _create_migrated_db(self) -> tuple[Path, DatabaseManager]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        db_path = tmp_path / "transcodage.db"
        db = DatabaseManager(f"sqlite:///{db_path.as_posix()}")
        self.addCleanup(db.dispose)
        db.run_migrations()
        return tmp_path, db

    def test_alembic_migrations_create_schema_and_are_idempotent(self) -> None:
        _, db = self._create_migrated_db()
        db.run_migrations()

        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        self.assertEqual(
            tables,
            {
                "alembic_version",
                "file_specifications",
                "file_statuses",
                "file_types",
                "files",
                "job_statuses",
                "job_types",
                "jobs",
                "statuses",
                "transcode_jobs",
                "users",
            },
        )

        with db.session_scope() as session:
            version = session.scalar(text("SELECT version_num FROM alembic_version"))
        self.assertEqual(version, "0008_bigint_pk_and_uuid")
        for tbl, pk_col in (
            ("users", "user_id"),
            ("statuses", "status_id"),
            ("file_types", "file_type_id"),
            ("files", "file_id"),
            ("file_statuses", "file_status_id"),
            ("job_types", "job_type_id"),
            ("jobs", "job_id"),
            ("job_statuses", "job_status_id"),
        ):
            cols = {c["name"]: c for c in inspector.get_columns(tbl)}
            self.assertIn("uuid", cols)
            self.assertIn("INT", str(cols[pk_col]["type"]).upper())

    def test_user_repository_crud_and_uniqueness(self) -> None:
        _, db = self._create_migrated_db()
        repo = SQLAlchemyUserRepository(db)

        user = User(
            user_id="usr-1",
            email="Alice@Example.COM",
            username="AliceDev",
            password_hash="scrypt$00$00",
            is_active=True,
            created_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        )
        created = repo.create_user(user)
        self.assertEqual(created.email, "alice@example.com")
        self.assertEqual(created.username, "alicedev")
        self.assertEqual(created.created_at.tzinfo, UTC)

        self.assertEqual(repo.get_by_email("ALICE@EXAMPLE.COM"), created)
        self.assertEqual(repo.get_by_username("ALICEDEV"), created)
        self.assertEqual(repo.get_by_id("usr-1"), created)
        self.assertIsNone(repo.get_by_id("missing"))

        with self.assertRaises(DuplicateUserError):
            repo.create_user(
                User(
                    user_id="usr-2",
                    email="alice@example.com",
                    username="other",
                    password_hash="scrypt$00$00",
                    is_active=True,
                    created_at=datetime(2026, 12, 1, 12, 1, tzinfo=UTC),
                )
            )

        with self.assertRaises(DuplicateUserError):
            repo.create_user(
                User(
                    user_id="usr-3",
                    email="bob@example.com",
                    username="AliceDev",
                    password_hash="scrypt$00$00",
                    is_active=True,
                    created_at=datetime(2026, 12, 1, 12, 2, tzinfo=UTC),
                )
            )

    def test_job_repository_queue_lifecycle_recovery_and_ttl(self) -> None:
        tmp_path, db = self._create_migrated_db()
        users = SQLAlchemyUserRepository(db)
        files = SQLAlchemyFileRepository(db)
        jobs = SQLAlchemyJobRepository(db)

        for uid in ("usr-a", "usr-b"):
            users.create_user(
                User(
                    user_id=uid,
                    email=f"{uid}@example.com",
                    username=uid,
                    password_hash="scrypt$00$00",
                    is_active=True,
                    created_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
                )
            )

        t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        files.create(
            StoredFile(
                file_id="src-1",
                user_id="usr-a",
                original_filename="first.mkv",
                file_type=FileType.VIDEO,
                mime_type="video/x-matroska",
                storage_path=tmp_path / "first.mkv",
                size_bytes=1024,
                status=FileStatus.READY,
                created_at=t0,
                updated_at=t0,
            )
        )
        files.create(
            StoredFile(
                file_id="src-2",
                user_id="usr-b",
                original_filename="second.mkv",
                file_type=FileType.VIDEO,
                mime_type="video/x-matroska",
                storage_path=tmp_path / "second.mkv",
                size_bytes=2048,
                status=FileStatus.READY,
                created_at=t0,
                updated_at=t0,
            )
        )

        job1 = TranscodeJob(
            job_id="job-1",
            user_id="usr-a",
            source_file_id="src-1",
            status=JobStatus.PENDING,
            preferred_audio_lang="fra",
            processing_device="cpu",
            created_at=t0,
            updated_at=t0,
        )
        job2 = TranscodeJob(
            job_id="job-2",
            user_id="usr-b",
            source_file_id="src-2",
            status=JobStatus.PENDING,
            created_at=t0 + timedelta(seconds=10),
            updated_at=t0 + timedelta(seconds=10),
        )
        jobs.enqueue(job1)
        jobs.enqueue(job2)

        claimed1 = jobs.claim_next_pending()
        self.assertIsNotNone(claimed1)
        assert claimed1 is not None
        self.assertEqual(claimed1.job_id, "job-1")
        self.assertEqual(claimed1.status, JobStatus.RUNNING)

        updated = jobs.update_progress("job-1", 135.0, "Normalisation")
        self.assertEqual(updated.progress_percent, 100.0)
        self.assertEqual(updated.progress_label, "Normalisation")

        recovered = jobs.recover_interrupted_jobs()
        self.assertEqual(recovered, 1)
        reloaded = jobs.get("job-1")
        assert reloaded is not None
        self.assertEqual(reloaded.status, JobStatus.PENDING)
        self.assertEqual(reloaded.progress_percent, 0.0)

        reclaimed = jobs.claim_next_pending()
        assert reclaimed is not None
        self.assertEqual(reclaimed.job_id, "job-1")

        out_path = tmp_path / "first_job-1.mp4"
        files.create(
            StoredFile(
                file_id="out-1",
                user_id="usr-a",
                original_filename="first.mp4",
                file_type=FileType.VIDEO,
                mime_type="video/mp4",
                storage_path=out_path,
                size_bytes=900,
                status=FileStatus.READY,
                source_file_id="src-1",
                created_at=t0,
                updated_at=t0,
            )
        )
        completed = jobs.mark_completed(
            "job-1",
            output_file_id="out-1",
            action="direct-stream",
            web_score_percent=100.0,
            expires_at=t0 + timedelta(hours=1),
        )
        self.assertEqual(completed.status, JobStatus.COMPLETED)
        self.assertEqual(completed.output_file_id, "out-1")
        self.assertEqual(completed.progress_percent, 100.0)

        claimed2 = jobs.claim_next_pending()
        assert claimed2 is not None
        self.assertEqual(claimed2.job_id, "job-2")
        failed = jobs.mark_failed(
            "job-2",
            status=JobStatus.REJECTED,
            error_message="Corrupted container",
            expires_at=t0 + timedelta(hours=48),
        )
        self.assertEqual(failed.status, JobStatus.REJECTED)
        self.assertEqual(failed.error_message, "Corrupted container")

        self.assertIsNone(jobs.claim_next_pending())

        usr_a_jobs = jobs.list_by_user("usr-a")
        self.assertEqual([item.job_id for item in usr_a_jobs], ["job-1"])
        usr_b_jobs = jobs.list_by_user("usr-b")
        self.assertEqual([item.job_id for item in usr_b_jobs], ["job-2"])

        expired = jobs.list_expired_jobs(now=t0 + timedelta(hours=2))
        self.assertEqual([item.job_id for item in expired], ["job-1"])

        self.assertTrue(jobs.delete_job("job-1"))
        self.assertFalse(jobs.delete_job("job-1"))
        self.assertIsNone(jobs.get("job-1"))

        with self.assertRaises(JobNotFoundError):
            jobs.update_progress("unknown", 50.0)

    def test_file_repository_lifecycle_type_filtering_and_ttl(self) -> None:
        tmp_path, db = self._create_migrated_db()
        users = SQLAlchemyUserRepository(db)
        files = SQLAlchemyFileRepository(db)
        user = users.create_user(
            User(
                user_id="usr-files",
                email="files@example.com",
                username="filesuser",
                password_hash="scrypt$00$00",
                is_active=True,
                created_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
            )
        )

        t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        vid = StoredFile.create_uploading(
            file_id="file-vid",
            user=user,
            original_filename="movie.mkv",
            storage_path=tmp_path / "files" / "file-vid" / "movie.mkv",
        )
        img = StoredFile.create_uploading(
            file_id="file-img",
            user=user,
            original_filename="poster.png",
            storage_path=tmp_path / "files" / "file-img" / "poster.png",
        )
        files.create(vid)
        files.create(img)

        updated = files.update_upload_bytes("file-vid", 512)
        self.assertEqual(updated.size_bytes, 512)
        self.assertEqual(updated.file_type, FileType.VIDEO)

        ready_vid = files.mark_ready("file-vid", size_bytes=1024, expires_at=t0 + timedelta(hours=1))
        self.assertEqual(ready_vid.status, FileStatus.READY)
        self.assertEqual(ready_vid.size_bytes, 1024)

        ready_img = files.mark_ready("file-img", size_bytes=256, expires_at=t0 + timedelta(hours=10))
        self.assertEqual(ready_img.file_type, FileType.IMAGE)

        only_videos = files.list_by_user("usr-files", file_type=FileType.VIDEO)
        self.assertEqual([item.file_id for item in only_videos], ["file-vid"])

        expired = files.list_expired_files(now=t0 + timedelta(hours=2))
        self.assertEqual([item.file_id for item in expired], ["file-vid"])

        self.assertTrue(files.delete_file("file-vid"))
        self.assertIsNone(files.get("file-vid"))

    def test_file_specifications_repository_upsert_roundtrip_and_cascade_delete(self) -> None:
        tmp_path, db = self._create_migrated_db()
        users = SQLAlchemyUserRepository(db)
        files = SQLAlchemyFileRepository(db)
        specs_repo = SQLAlchemyFileSpecificationsRepository(db)

        user = users.create_user(
            User(
                user_id="usr-specs",
                email="specs@example.com",
                username="specsuser",
                password_hash="scrypt$00$00",
                is_active=True,
                created_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
            )
        )
        stored = files.create(
            StoredFile.create_uploading(
                file_id="file-specs-1",
                user=user,
                original_filename="clip.mkv",
                storage_path=tmp_path / "files" / "file-specs-1" / "clip.mkv",
            )
        )

        profile = MediaProfile(
            container=ContainerInfo(
                format_name="matroska,webm",
                duration_seconds=12.5,
                size_bytes=4096,
                has_faststart=False,
            ),
            video=VideoStreamInfo(
                index=0,
                codec_name="h264",
                width=1280,
                height=720,
                fps=25.0,
                is_vfr=False,
                pix_fmt="yuv420p",
            ),
            audio_streams=(
                AudioStreamInfo(index=1, codec_name="aac", sample_rate=48000, channels=2, language="fra"),
            ),
            subtitle_streams=(
                SubtitleStreamInfo(index=2, codec_name="subrip", category=SubtitleCategory.TEXT, language="fra"),
            ),
        )
        matrix = CompatibilityMatrixReport(
            checks=(
                RequirementCheck(
                    key="container.format",
                    label="Format MP4",
                    category="container",
                    status=RequirementStatus.FAIL,
                    severity=RequirementSeverity.REQUIRED,
                    actual_value="matroska",
                    expected_value="mp4",
                    reason="MKV not universally supported",
                ),
            )
        )
        plan = NormalizationPlan(
            action=NormalizationAction.REMUX,
            reasons=("Remux to MP4",),
            selected_video_index=0,
            selected_audio_index=1,
            selected_audio_language="fra",
            video_transforms=(),
            audio_transforms=(AudioTransform.COPY_STREAM,),
            drop_subtitles=True,
            apply_faststart=True,
        )
        initial = FileSpecifications(
            file_id=stored.file_id,
            user_id=user.user_id,
            health=HealthReport(is_healthy=True, has_video_stream=True),
            profile=profile,
            compatibility=matrix,
            plan=plan,
            preferred_audio_lang="fra",
            health_check_mode="sample",
        )
        saved = specs_repo.upsert(initial)
        self.assertEqual(saved.file_id, stored.file_id)
        self.assertEqual(saved.plan.action, NormalizationAction.REMUX)
        self.assertEqual(saved.profile.video.width, 1280)
        self.assertEqual(saved.profile.audio_streams[0].language, "fra")
        self.assertEqual(saved.compatibility.failed_count, 1)

        reloaded = specs_repo.get_by_file_id(stored.file_id)
        self.assertIsNotNone(reloaded)
        assert reloaded is not None
        self.assertEqual(reloaded.plan.selected_audio_language, "fra")
        self.assertEqual(reloaded.profile.subtitle_streams[0].category, SubtitleCategory.TEXT)

        # Mise à jour (upsert)
        updated = specs_repo.upsert(
            FileSpecifications(
                file_id=stored.file_id,
                user_id=user.user_id,
                health=HealthReport(is_healthy=True, has_video_stream=True),
                profile=profile,
                compatibility=matrix,
                plan=NormalizationPlan(
                    action=NormalizationAction.TRANSCODE_VIDEO,
                    reasons=("Upsert test",),
                    video_transforms=(VideoTransform.YUV420P_BT709,),
                ),
                preferred_audio_lang="eng",
                health_check_mode="full",
            )
        )
        self.assertEqual(updated.preferred_audio_lang, "eng")
        self.assertEqual(updated.health_check_mode, "full")
        self.assertEqual(updated.plan.action, NormalizationAction.TRANSCODE_VIDEO)

        # Cascade DELETE lorsque le fichier parent est supprimé
        self.assertTrue(files.delete_file(stored.file_id))
        self.assertIsNone(specs_repo.get_by_file_id(stored.file_id))


if __name__ == "__main__":
    unittest.main()
