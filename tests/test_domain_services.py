from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import io
from pathlib import Path
import tempfile
import unittest

from transcodage.domain.common import (
    AuthenticationError,
    AuthorizationError,
    DuplicateUserError,
    InvalidMediaError,
    JobNotFoundError,
    JobStateConflictError,
    ResourceLimitError,
    StorageBackend,
)
from transcodage.domain.jobs import JobParameters, JobStatus, TranscodeJob
from transcodage.domain.users import User
from transcodage.infrastructure.security import PasswordHasher, TokenService
from transcodage.services import AuthService, JobService


class _InMemoryUserRepo:
    """Adaptateur mémoire implémentant UserRepository sans base SQL."""

    def __init__(self) -> None:
        self._by_id: dict[str, User] = {}

    def create_user(self, user: User) -> User:
        for existing in self._by_id.values():
            if existing.email == user.email or existing.username == user.username:
                raise DuplicateUserError("Duplicate user")
        self._by_id[user.user_id] = user
        return user

    def get_by_email(self, email: str) -> User | None:
        normalized = email.strip().lower()
        return next((u for u in self._by_id.values() if u.email == normalized), None)

    def get_by_username(self, username: str) -> User | None:
        normalized = username.strip().lower()
        return next((u for u in self._by_id.values() if u.username == normalized), None)

    def get_by_id(self, user_id: str) -> User | None:
        return self._by_id.get(user_id)


class _InMemoryJobRepo:
    """Adaptateur mémoire implémentant JobReadStore & JobWriteStore."""

    def __init__(self) -> None:
        self._jobs: dict[str, TranscodeJob] = {}

    def enqueue(self, job: TranscodeJob) -> TranscodeJob:
        self._jobs[job.job_id] = job
        return job

    def get(self, job_id: str) -> TranscodeJob | None:
        return self._jobs.get(job_id)

    def list_by_user(self, user_id: str, *, limit: int = 50) -> list[TranscodeJob]:
        return [j for j in self._jobs.values() if j.user_id == user_id][:limit]

    def count_by_status(self) -> dict[JobStatus, int]:
        counts = {s: 0 for s in JobStatus}
        for job in self._jobs.values():
            counts[job.status] += 1
        return counts

    def update_upload_bytes(
        self,
        job_id: str,
        input_size_bytes: int,
        progress_label: str = "Upload en cours",
    ) -> TranscodeJob:
        job = self._jobs[job_id]
        updated = replace(job, input_size_bytes=input_size_bytes, progress_label=progress_label)
        self._jobs[job_id] = updated
        return updated

    def mark_upload_committed(self, job_id: str, *, input_size_bytes: int) -> TranscodeJob:
        job = self._jobs[job_id]
        updated = replace(
            job,
            status=JobStatus.PENDING,
            input_size_bytes=input_size_bytes,
            progress_percent=0.0,
            progress_label="En attente",
        )
        self._jobs[job_id] = updated
        return updated

    def delete_job(self, job_id: str) -> bool:
        return self._jobs.pop(job_id, None) is not None


class _InMemoryStorage(StorageBackend):
    """Adaptateur mémoire simulant StorageBackend sans I/O FFmpeg."""

    def __init__(self, root: Path, *, max_bytes: int = 1024) -> None:
        self.root = root
        self.max_bytes = max_bytes
        self.deleted_inputs: list[str] = []
        self.deleted_jobs: list[str] = []

    def prepare_upload_target(self, job_id: str, filename: str) -> Path:
        target = self.root / job_id / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def append_upload_chunk(
        self,
        dest_path: Path,
        data: bytes,
        *,
        expected_offset: int | None = None,
    ) -> int:
        current = dest_path.stat().st_size if dest_path.is_file() else 0
        if expected_offset is not None and expected_offset != current:
            raise JobStateConflictError("Offset mismatch")
        if current + len(data) > self.max_bytes:
            raise ResourceLimitError("Too large")
        with dest_path.open("ab") as handle:
            handle.write(data)
        return current + len(data)

    def finalize_upload(self, dest_path: Path) -> tuple[Path, int]:
        size = dest_path.stat().st_size if dest_path.is_file() else 0
        if size <= 0:
            raise InvalidMediaError("Empty upload")
        return dest_path, size

    def save_upload(self, job_id: str, filename: str, stream) -> tuple[Path, int]:
        data = stream.read()
        if not data:
            raise InvalidMediaError("Empty upload")
        if len(data) > self.max_bytes:
            raise ResourceLimitError("Too large")
        target = self.root / job_id / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target, len(data)

    def output_path_for(self, job_id: str, filename: str) -> Path:
        return self.root / f"{job_id}.mp4"

    def delete_input_dir(self, job_id: str) -> None:
        self.deleted_inputs.append(job_id)

    def delete_job_files(self, job_id: str, output_path: Path | None = None) -> None:
        self.deleted_jobs.append(job_id)
        if output_path is not None:
            output_path.unlink(missing_ok=True)


class _SpyNotifier:
    def __init__(self) -> None:
        self.notifications = 0

    def notify(self) -> None:
        self.notifications += 1


class DomainAndServicesUnitTests(unittest.TestCase):
    """Tests 100% isolés (zéro FastAPI, zéro SQLAlchemy) du domaine et des services."""

    def test_job_parameters_and_job_state_invariants(self) -> None:
        params = JobParameters(
            preferred_audio_lang=" FRA ",
            processing_device="CPU",
            ffmpeg_preset=" faster ",
            video_crf=21,
            segment_minutes=5,
            parts_spec="1:2",
        )
        self.assertEqual(params.preferred_audio_lang, "fra")
        self.assertEqual(params.processing_device, "cpu")
        self.assertEqual(params.ffmpeg_preset, "faster")
        self.assertEqual(params.parts_spec, "1:2")

        with self.assertRaises(InvalidMediaError):
            JobParameters(processing_device="tpu")
        with self.assertRaises(InvalidMediaError):
            JobParameters(video_crf=99)
        with self.assertRaises(InvalidMediaError):
            JobParameters(parts_spec="invalid-range")

        owner = User(
            user_id="u1",
            email="owner@example.com",
            username="owner",
            password_hash="x",
            is_active=True,
            created_at=datetime.now(timezone.utc),
        )
        stranger = User(
            user_id="u2",
            email="other@example.com",
            username="other",
            password_hash="x",
            is_active=True,
            created_at=datetime.now(timezone.utc),
        )
        running_job = TranscodeJob(
            job_id="j1",
            user_id=owner.user_id,
            source_filename="clip.mkv",
            input_path=Path("in.mkv"),
            output_path=None,
            status=JobStatus.RUNNING,
        )
        running_job.assert_owned_by(owner)
        with self.assertRaises(AuthorizationError):
            running_job.assert_owned_by(stranger)
        with self.assertRaises(JobStateConflictError):
            running_job.ensure_deletable()
        with self.assertRaises(JobStateConflictError):
            running_job.ensure_downloadable()

    def test_auth_service_with_in_memory_ports(self) -> None:
        repo = _InMemoryUserRepo()
        auth = AuthService(
            users=repo,
            hasher=PasswordHasher(),
            tokens=TokenService("domain-test-secret", expire_minutes=30),
            token_expire_minutes=30,
        )

        created = auth.register(
            email="Alice@Example.com",
            username="Alice",
            password="password-123",
        )
        self.assertEqual(created.email, "alice@example.com")

        user, token, ttl = auth.authenticate(email="alice@example.com", password="password-123")
        self.assertEqual(user.user_id, created.user_id)
        self.assertEqual(ttl, 1800)
        self.assertEqual(auth.verify_token(token).user_id, created.user_id)

        with self.assertRaises(AuthenticationError):
            auth.authenticate(email="alice@example.com", password="wrong")

        repo._by_id[created.user_id] = User(
            user_id=created.user_id,
            email=created.email,
            username=created.username,
            password_hash=created.password_hash,
            is_active=False,
            created_at=created.created_at,
        )
        with self.assertRaises(AuthenticationError):
            auth.verify_token(token)

    def test_job_service_with_in_memory_ports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            repo = _InMemoryJobRepo()
            storage = _InMemoryStorage(root)
            notifier = _SpyNotifier()
            service = JobService(
                read_store=repo,
                write_store=repo,
                storage=storage,
                notifier=notifier,
            )
            user = User.create(email="u@example.com", username="user", password_hash="h")
            other = User.create(email="o@example.com", username="other", password_hash="h")

            job = service.submit_upload(
                user,
                filename="movie.mkv",
                stream=io.BytesIO(b"video-data"),
                parameters=JobParameters(preferred_audio_lang="fra"),
            )
            self.assertEqual(notifier.notifications, 1)
            self.assertEqual(service.list_user_jobs(user), [job])

            with self.assertRaises(AuthorizationError):
                service.get_owned_job(other, job.job_id)
            with self.assertRaises(JobNotFoundError):
                service.get_owned_job(user, "missing")

            out_file = root / f"{job.job_id}.mp4"
            out_file.write_bytes(b"mp4")
            repo._jobs[job.job_id] = TranscodeJob(
                job_id=job.job_id,
                user_id=user.user_id,
                source_filename="movie.mkv",
                input_path=job.input_path,
                output_path=out_file,
                status=JobStatus.COMPLETED,
            )
            path, dl_name = service.get_download_target(user, job.job_id)
            self.assertEqual(path, out_file)
            self.assertEqual(dl_name, "movie.mp4")

            service.delete_owned_job(user, job.job_id)
            self.assertIn(job.job_id, storage.deleted_jobs)
            self.assertFalse(out_file.exists())

            chunk_job = service.init_chunked_upload(
                user,
                filename="big_movie.mkv",
                parameters=JobParameters(processing_device="cpu"),
            )
            self.assertEqual(chunk_job.status, JobStatus.UPLOADING)
            self.assertEqual(notifier.notifications, 1)

            total = service.append_upload_chunk(user, job_id=chunk_job.job_id, data=b"part1-", offset=0)
            self.assertEqual(total, 6)
            with self.assertRaises(JobStateConflictError):
                service.append_upload_chunk(user, job_id=chunk_job.job_id, data=b"bad", offset=99)
            total = service.append_upload_chunk(user, job_id=chunk_job.job_id, data=b"part2", offset=6)
            self.assertEqual(total, 11)

            committed = service.commit_chunked_upload(user, job_id=chunk_job.job_id)
            self.assertEqual(committed.status, JobStatus.PENDING)
            self.assertEqual(committed.input_size_bytes, 11)
            self.assertEqual(notifier.notifications, 2)


if __name__ == "__main__":
    unittest.main()
