from __future__ import annotations

import shutil
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common import CorruptedMediaError
from transcodage.domain.files import FileStatus, FileType, StoredFile
from transcodage.domain.jobs import JobParameters, JobStatus, TranscodeJob
from transcodage.domain.media import (
    AudioTransform,
    CompatibilityMatrixReport,
    HealthReport,
    NormalizationAction,
    NormalizationPlan,
    NormalizationResult,
    VideoTransform,
)
from transcodage.domain.users import User
from transcodage.infrastructure.media import SubprocessMediaRunner
from transcodage.infrastructure.persistence import (
    DatabaseManager,
    SQLAlchemyFileRepository,
    SQLAlchemyJobRepository,
    SQLAlchemyUserRepository,
)
from transcodage.infrastructure.storage import LocalStorageBackend
from transcodage.worker.transcode_worker import TranscodeWorker


def _dummy_compatibility() -> CompatibilityMatrixReport:
    return CompatibilityMatrixReport(checks=())


def _dummy_plan(action: NormalizationAction = NormalizationAction.TRANSCODE_FULL) -> NormalizationPlan:
    return NormalizationPlan(
        action=action,
        reasons=("Test plan",),
        video_transforms=(VideoTransform.YUV420P_BT709,),
        audio_transforms=(AudioTransform.AAC_ENCODE,),
        apply_faststart=True,
    )


class _ControlledFakePipeline:
    """Pipeline simulé vérifiant la concurrence stricte (=1) et les callbacks."""

    def __init__(self, config: PipelineConfig, runner: object, state: dict) -> None:
        self.config = config
        self.runner = runner
        self.state = state

    def normalize(
        self,
        input_path: Path,
        output_path: Path | None = None,
        parts=None,
        job_id: str | None = None,
        cleanup: bool = True,
        split: bool = False,
        on_progress=None,
    ) -> NormalizationResult:
        with self.state["lock"]:
            self.state["active"] += 1
            self.state["max_active"] = max(self.state["max_active"], self.state["active"])
            self.state["seen_configs"].append(
                (
                    job_id,
                    self.config.preferred_audio_lang,
                    self.config.processing_device,
                    self.config.ffmpeg_preset,
                    self.config.video_crf,
                )
            )

        try:
            mode = self.state.get("modes", {}).get(job_id, "ok")
            if mode == "reject":
                raise CorruptedMediaError("Invalid stream")
            if mode == "crash":
                raise RuntimeError("Unexpected ffmpeg crash")

            if on_progress is not None:
                on_progress(15.0, "Analyse")
                time.sleep(0.05)
                on_progress(65.0, "Transcodage H.264")
                time.sleep(0.05)

            assert output_path is not None
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(b"normalized-mp4-data")
            return NormalizationResult(
                source_path=input_path,
                output_path=output_path,
                action=NormalizationAction.TRANSCODE_FULL,
                plan=_dummy_plan(),
                input_size_bytes=input_path.stat().st_size,
                output_size_bytes=output_path.stat().st_size,
                output_health=HealthReport(
                    is_healthy=True,
                    has_video_stream=True,
                    decode_errors_count=0,
                ),
                output_compatibility=_dummy_compatibility(),
                elapsed_seconds=0.1,
            )
        finally:
            with self.state["lock"]:
                self.state["active"] -= 1


class TranscodeWorkerUnitTests(unittest.TestCase):
    """Tests unitaires du worker séquentiel 1-job à la fois."""

    def _setup_env(
        self,
    ) -> tuple[
        Path,
        PipelineConfig,
        DatabaseManager,
        LocalStorageBackend,
        SQLAlchemyFileRepository,
        SQLAlchemyJobRepository,
    ]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        config = PipelineConfig(
            default_api_inputs_dir=root / "api_inputs",
            default_files_dir=root / "files",
            default_output_dir=root / "outputs",
            default_segments_dir=root / "segments",
            job_retention_hours=24,
        )
        db = DatabaseManager(f"sqlite:///{(root / 'worker.db').as_posix()}")
        self.addCleanup(db.dispose)
        db.run_migrations()

        users = SQLAlchemyUserRepository(db)
        users.create_user(
            User(
                user_id="usr-1",
                email="worker@example.com",
                username="worker",
                password_hash="scrypt$00$00",
                is_active=True,
                created_at=datetime.now(UTC),
            )
        )
        storage = LocalStorageBackend(config)
        files = SQLAlchemyFileRepository(db)
        jobs = SQLAlchemyJobRepository(db)
        return root, config, db, storage, files, jobs

    def _create_source_file(
        self,
        storage: LocalStorageBackend,
        files: SQLAlchemyFileRepository,
        file_id: str,
        filename: str,
        data: bytes = b"video-bytes" * 10,
    ) -> StoredFile:
        src_path = storage.prepare_file_upload_target(file_id, filename)
        src_path.write_bytes(data)
        return files.create(
            StoredFile(
                file_id=file_id,
                user_id="usr-1",
                original_filename=filename,
                file_type=FileType.VIDEO,
                mime_type="video/x-matroska",
                storage_path=src_path,
                size_bytes=len(data),
                status=FileStatus.READY,
                expires_at=datetime.now(UTC) + timedelta(hours=24),
            )
        )

    def _wait_until(self, predicate, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        self.fail("Condition not satisfied before timeout")

    def test_worker_processes_queue_sequentially_updates_progress_and_cleans_inputs(self) -> None:
        _, config, _, storage, files, jobs = self._setup_env()
        state: dict = {
            "lock": threading.Lock(),
            "active": 0,
            "max_active": 0,
            "seen_configs": [],
            "modes": {},
        }

        for idx, lang in enumerate(("fra", "eng"), start=1):
            job_id = f"job-{idx:04d}"
            src_file = self._create_source_file(storage, files, f"src-{idx}", f"clip_{idx}.mkv")
            jobs.enqueue(
                TranscodeJob(
                    job_id=job_id,
                    user_id="usr-1",
                    source_file_id=src_file.file_id,
                    status=JobStatus.PENDING,
                    preferred_audio_lang=lang,
                    processing_device="cpu",
                    ffmpeg_preset="faster",
                    video_crf=22,
                )
            )

        worker = TranscodeWorker(
            config=config,
            job_store=jobs,
            file_store=files,
            storage=storage,
            poll_interval_seconds=0.05,
            cleanup_interval_seconds=60.0,
            pipeline_factory=lambda cfg, runner: _ControlledFakePipeline(cfg, runner, state),
        )
        worker.start()
        self.addCleanup(worker.stop)

        self._wait_until(
            lambda: all(
                (j := jobs.get(jid)) is not None and j.status == JobStatus.COMPLETED
                for jid in ("job-0001", "job-0002")
            )
        )
        worker.stop()
        self.assertFalse(worker.is_running)
        self.assertEqual(state["max_active"], 1)
        self.assertEqual(
            [entry[1] for entry in state["seen_configs"]],
            ["fra", "eng"],
        )

        for idx, jid in enumerate(("job-0001", "job-0002"), start=1):
            job = jobs.get(jid)
            assert job is not None
            self.assertEqual(job.status, JobStatus.COMPLETED)
            self.assertEqual(job.progress_percent, 100.0)
            self.assertIsNotNone(job.output_file_id)
            assert job.output_file_id is not None
            out_file = files.get(job.output_file_id)
            assert out_file is not None
            self.assertTrue(out_file.storage_path.is_file())
            src_file = files.get(f"src-{idx}")
            assert src_file is not None
            self.assertTrue(src_file.storage_path.is_file())

    def test_worker_isolates_rejected_and_failed_jobs_and_recovers_on_start(self) -> None:
        _, config, _, storage, files, jobs = self._setup_env()
        state: dict = {
            "lock": threading.Lock(),
            "active": 0,
            "max_active": 0,
            "seen_configs": [],
            "modes": {
                "job-reject": "reject",
                "job-crash": "crash",
                "job-ok": "ok",
            },
        }

        specs = [
            ("job-reject", JobStatus.PENDING),
            ("job-crash", JobStatus.PENDING),
            ("job-ok", JobStatus.RUNNING),  # Simule un job interrompu avant redémarrage
        ]
        t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
        for offset, (jid, status) in enumerate(specs):
            src_file = self._create_source_file(storage, files, f"src-{jid}", f"{jid}.mkv", data=b"data" * 10)
            jobs.enqueue(
                TranscodeJob(
                    job_id=jid,
                    user_id="usr-1",
                    source_file_id=src_file.file_id,
                    status=status,
                    created_at=t0 + timedelta(seconds=offset),
                    updated_at=t0 + timedelta(seconds=offset),
                )
            )

        worker = TranscodeWorker(
            config=config,
            job_store=jobs,
            file_store=files,
            storage=storage,
            poll_interval_seconds=0.05,
            pipeline_factory=lambda cfg, runner: _ControlledFakePipeline(cfg, runner, state),
        )
        worker.start()
        self.addCleanup(worker.stop)

        self._wait_until(
            lambda: all(
                (j := jobs.get(jid)) is not None and j.status in {
                    JobStatus.COMPLETED,
                    JobStatus.REJECTED,
                    JobStatus.FAILED,
                }
                for jid, _ in specs
            )
        )
        worker.stop()

        rejected = jobs.get("job-reject")
        crashed = jobs.get("job-crash")
        ok_job = jobs.get("job-ok")
        assert rejected and crashed and ok_job

        self.assertEqual(rejected.status, JobStatus.REJECTED)
        self.assertIn("Invalid stream", rejected.error_message or "")
        self.assertEqual(crashed.status, JobStatus.FAILED)
        self.assertIn("Unexpected ffmpeg crash", crashed.error_message or "")
        self.assertEqual(ok_job.status, JobStatus.COMPLETED)

    def test_worker_purge_expired_jobs_removes_files_and_db_records(self) -> None:
        _, config, _, storage, files, jobs = self._setup_env()
        src_exp = self._create_source_file(storage, files, "src-exp", "old.mkv")
        src_fresh = self._create_source_file(storage, files, "src-fresh", "new.mkv")

        now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        jobs.enqueue(
            TranscodeJob(
                job_id="job-exp",
                user_id="usr-1",
                source_file_id=src_exp.file_id,
                status=JobStatus.COMPLETED,
                expires_at=now - timedelta(minutes=5),
                created_at=now - timedelta(hours=25),
            )
        )
        jobs.enqueue(
            TranscodeJob(
                job_id="job-fresh",
                user_id="usr-1",
                source_file_id=src_fresh.file_id,
                status=JobStatus.COMPLETED,
                expires_at=now + timedelta(hours=10),
                created_at=now,
            )
        )

        worker = TranscodeWorker(config=config, job_store=jobs, file_store=files, storage=storage)
        purged = worker.purge_expired_jobs(now=now)
        self.assertEqual(purged, 1)
        self.assertIsNone(jobs.get("job-exp"))
        self.assertIsNotNone(jobs.get("job-fresh"))

    def test_worker_preserves_source_file_creates_output_file_and_purges_expired_files(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = PipelineConfig(
            default_api_inputs_dir=root / "api_inputs",
            default_files_dir=root / "files",
            default_output_dir=root / "outputs",
            default_segments_dir=root / "segments",
            file_retention_hours=12,
        )
        db = DatabaseManager(f"sqlite:///{(root / 'worker_files.db').as_posix()}")
        self.addCleanup(db.dispose)
        db.run_migrations()

        user = User(
            user_id="usr-1",
            email="u@example.com",
            username="user1",
            password_hash="scrypt$00$00",
            is_active=True,
            created_at=datetime.now(UTC),
        )
        SQLAlchemyUserRepository(db).create_user(user)
        files = SQLAlchemyFileRepository(db)
        jobs = SQLAlchemyJobRepository(db)
        storage = LocalStorageBackend(config)

        src_path = storage.prepare_file_upload_target("src-1", "movie.mkv")
        src_path.write_bytes(b"source-mkv-data")
        source_file = files.create(
            StoredFile(
                file_id="src-1",
                user_id="usr-1",
                original_filename="movie.mkv",
                file_type=FileType.VIDEO,
                mime_type="video/x-matroska",
                storage_path=src_path,
                size_bytes=len(b"source-mkv-data"),
                status=FileStatus.READY,
                expires_at=datetime.now(UTC) + timedelta(hours=12),
            )
        )

        jobs.enqueue(
            TranscodeJob.create_pending(
                job_id="job-from-file",
                user=user,
                source_file_id=source_file.file_id,
                parameters=JobParameters(),
            )
        )

        state = {"lock": threading.Lock(), "active": 0, "max_active": 0, "seen_configs": []}
        worker = TranscodeWorker(
            config=config,
            job_store=jobs,
            file_store=files,
            storage=storage,
            pipeline_factory=lambda cfg, runner: _ControlledFakePipeline(cfg, runner, state),
        )
        self.assertTrue(worker.process_once())

        # Source file doit rester intact pour réutilisation ultérieure
        self.assertTrue(src_path.is_file())
        self.assertIsNotNone(files.get("src-1"))

        done_job = jobs.get("job-from-file")
        assert done_job is not None
        self.assertEqual(done_job.status, JobStatus.COMPLETED)
        self.assertIsNotNone(done_job.output_file_id)
        assert done_job.output_file_id is not None

        output_file = files.get(done_job.output_file_id)
        assert output_file is not None
        self.assertTrue(output_file.is_output)
        self.assertEqual(output_file.source_file_id, "src-1")
        self.assertTrue(output_file.storage_path.is_file())

        # Purge TTL : rien expiré maintenant, tout purgé à +24h
        self.assertEqual(worker.purge_expired_files(now=datetime.now(UTC)), 0)
        purged = worker.purge_expired_files(now=datetime.now(UTC) + timedelta(hours=24))
        self.assertEqual(purged, 2)
        self.assertFalse(src_path.exists())
        self.assertFalse(output_file.storage_path.exists())


class TranscodeWorkerIntegrationTests(unittest.TestCase):
    """Test d'intégration réel de TranscodeWorker avec FFmpeg."""

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe are required for worker integration test",
    )
    def test_worker_process_once_real_ffmpeg_mkv_to_web_mp4(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = PipelineConfig(
            default_api_inputs_dir=root / "api_inputs",
            default_files_dir=root / "files",
            default_output_dir=root / "outputs",
            default_segments_dir=root / "segments",
            ffmpeg_preset="ultrafast",
        )
        db = DatabaseManager(f"sqlite:///{(root / 'int.db').as_posix()}")
        self.addCleanup(db.dispose)
        db.run_migrations()

        SQLAlchemyUserRepository(db).create_user(
            User(
                user_id="usr-int",
                email="int@example.com",
                username="intuser",
                password_hash="scrypt$00$00",
                is_active=True,
                created_at=datetime.now(UTC),
            )
        )
        files = SQLAlchemyFileRepository(db)
        jobs = SQLAlchemyJobRepository(db)
        storage = LocalStorageBackend(config)
        runner = SubprocessMediaRunner()

        src_mkv = root / "sample.mkv"
        gen = runner.run_ffmpeg(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1:size=320x240:rate=25",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-c:a",
                "aac",
                "-metadata:s:a:0",
                "language=fra",
                str(src_mkv),
            ],
            timeout_seconds=30,
        )
        self.assertEqual(gen.returncode, 0, msg=gen.stderr)

        in_path = storage.prepare_file_upload_target("src-int-1", "sample.mkv")
        shutil.copyfile(src_mkv, in_path)
        files.create(
            StoredFile(
                file_id="src-int-1",
                user_id="usr-int",
                original_filename="sample.mkv",
                file_type=FileType.VIDEO,
                mime_type="video/x-matroska",
                storage_path=in_path,
                size_bytes=in_path.stat().st_size,
                status=FileStatus.READY,
                expires_at=datetime.now(UTC) + timedelta(hours=24),
            )
        )

        jobs.enqueue(
            TranscodeJob(
                job_id="job-int-1",
                user_id="usr-int",
                source_file_id="src-int-1",
                status=JobStatus.PENDING,
                preferred_audio_lang="fra",
                processing_device="cpu",
                ffmpeg_preset="ultrafast",
            )
        )

        worker = TranscodeWorker(config=config, job_store=jobs, file_store=files, storage=storage, runner=runner)
        self.assertTrue(worker.process_once())
        self.assertFalse(worker.process_once())

        done = jobs.get("job-int-1")
        assert done is not None
        self.assertEqual(done.status, JobStatus.COMPLETED)
        self.assertEqual(done.progress_percent, 100.0)
        self.assertEqual(done.web_score_percent, 100.0)
        self.assertIsNotNone(done.output_file_id)
        assert done.output_file_id is not None
        out_file = files.get(done.output_file_id)
        assert out_file is not None
        self.assertTrue(out_file.storage_path.is_file())
        self.assertFalse((config.default_api_inputs_dir / "job-int-1").exists())


if __name__ == "__main__":
    unittest.main()
