from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from transcodage.domain.common import (
    AuthenticationError,
    AuthorizationError,
    DuplicateUserError,
    InvalidMediaError,
    JobNotFoundError,
    JobStateConflictError,
    StoredFileNotFoundError,
)
from transcodage.domain.files import FileStatus, FileType, StoredFile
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

    def delete_job(self, job_id: str) -> bool:
        return self._jobs.pop(job_id, None) is not None


class _InMemoryFileRepo:
    """Adaptateur mémoire implémentant FileReadStore."""

    def __init__(self) -> None:
        self._files: dict[str, StoredFile] = {}

    def add(self, stored_file: StoredFile) -> StoredFile:
        self._files[stored_file.file_id] = stored_file
        return stored_file

    def get(self, file_id: str) -> StoredFile | None:
        return self._files.get(file_id)

    def list_by_user(
        self,
        user_id: str,
        *,
        file_type: FileType | None = None,
        limit: int = 50,
    ) -> list[StoredFile]:
        items = [f for f in self._files.values() if f.user_id == user_id]
        if file_type is not None:
            items = [f for f in items if f.file_type == file_type]
        return items[:limit]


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
        )
        self.assertEqual(params.preferred_audio_lang, "fra")
        self.assertEqual(params.processing_device, "cpu")
        self.assertEqual(params.ffmpeg_preset, "faster")
        self.assertEqual(params.video_crf, 21)

        with self.assertRaises(InvalidMediaError):
            JobParameters(processing_device="tpu")
        with self.assertRaises(InvalidMediaError):
            JobParameters(video_crf=99)

        owner = User(
            user_id="u1",
            email="owner@example.com",
            username="owner",
            password_hash="x",
            is_active=True,
            created_at=datetime.now(UTC),
        )
        stranger = User(
            user_id="u2",
            email="other@example.com",
            username="other",
            password_hash="x",
            is_active=True,
            created_at=datetime.now(UTC),
        )
        running_job = TranscodeJob(
            job_id="j1",
            user_id=owner.user_id,
            source_file_id="f1",
            status=JobStatus.RUNNING,
        )
        running_job.assert_owned_by(owner)
        with self.assertRaises(AuthorizationError):
            running_job.assert_owned_by(stranger)
        with self.assertRaises(JobStateConflictError):
            running_job.ensure_deletable()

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
            src_path = root / "movie.mkv"
            src_path.write_bytes(b"video-data")

            repo = _InMemoryJobRepo()
            file_repo = _InMemoryFileRepo()
            notifier = _SpyNotifier()
            service = JobService(
                read_store=repo,
                write_store=repo,
                file_read_store=file_repo,
                notifier=notifier,
            )
            user = User.create(email="u@example.com", username="user", password_hash="h")
            other = User.create(email="o@example.com", username="other", password_hash="h")

            source_file = StoredFile(
                file_id="f-src-1",
                user_id=user.user_id,
                original_filename="movie.mkv",
                file_type=FileType.VIDEO,
                mime_type="video/x-matroska",
                storage_path=src_path,
                size_bytes=10,
                status=FileStatus.READY,
            )
            file_repo.add(source_file)

            job = service.create_from_file(
                user,
                file_id=source_file.file_id,
                parameters=JobParameters(preferred_audio_lang="fra"),
            )
            self.assertEqual(notifier.notifications, 1)
            self.assertEqual(job.source_file_id, "f-src-1")
            self.assertEqual(service.list_user_jobs(user), [job])
            self.assertEqual(service.queue_metrics()[JobStatus.PENDING], 1)

            with self.assertRaises(AuthorizationError):
                service.get_owned_job(other, job.job_id)
            with self.assertRaises(AuthorizationError):
                service.create_from_file(other, file_id=source_file.file_id)
            with self.assertRaises(StoredFileNotFoundError):
                service.create_from_file(user, file_id="missing-file")
            with self.assertRaises(JobNotFoundError):
                service.get_owned_job(user, "missing")

            service.delete_owned_job(user, job.job_id)
            self.assertIsNone(repo.get(job.job_id))


if __name__ == "__main__":
    unittest.main()
