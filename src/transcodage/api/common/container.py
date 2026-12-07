from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common import StorageBackend
from transcodage.infrastructure.media import CommandRunner, SubprocessMediaRunner
from transcodage.infrastructure.persistence import (
    DatabaseManager,
    SQLAlchemyJobRepository,
    SQLAlchemyUserRepository,
)
from transcodage.infrastructure.security import PasswordHasher, TokenService
from transcodage.infrastructure.storage import LocalStorageBackend
from transcodage.services.auth import AuthService
from transcodage.services.jobs import JobService
from transcodage.services.media import MediaInspectionService
from transcodage.worker.transcode_worker import TranscodeWorker

WorkerFactory = Callable[
    [PipelineConfig, SQLAlchemyJobRepository, StorageBackend, CommandRunner],
    TranscodeWorker,
]


@dataclass
class AppContainer:
    """Conteneur d'exécution reliant adaptateurs infra, services métier et worker."""

    config: PipelineConfig
    db: DatabaseManager
    storage: StorageBackend
    users: SQLAlchemyUserRepository
    jobs: SQLAlchemyJobRepository
    worker: TranscodeWorker
    auth_service: AuthService
    job_service: JobService
    inspection_service: MediaInspectionService


def build_container(
    config: PipelineConfig,
    *,
    runner: CommandRunner | None = None,
    worker_factory: WorkerFactory | None = None,
) -> AppContainer:
    """Assemble l'application selon l'architecture Hexagonale (Ports & Adapters)."""
    db = DatabaseManager(config.database_url)
    storage = LocalStorageBackend(config)
    users = SQLAlchemyUserRepository(db)
    jobs = SQLAlchemyJobRepository(db)
    hasher = PasswordHasher()
    tokens = TokenService(config.jwt_secret_key, config.jwt_expire_minutes)
    resolved_runner = runner or SubprocessMediaRunner()
    worker = (
        worker_factory(config, jobs, storage, resolved_runner)
        if worker_factory is not None
        else TranscodeWorker(config=config, job_store=jobs, storage=storage, runner=resolved_runner)
    )
    auth_service = AuthService(
        users=users,
        hasher=hasher,
        tokens=tokens,
        token_expire_minutes=config.jwt_expire_minutes,
    )
    job_service = JobService(
        read_store=jobs,
        write_store=jobs,
        storage=storage,
        notifier=worker,
    )
    inspection_service = MediaInspectionService(
        config=config,
        runner=resolved_runner,
        storage=storage,
        job_read_store=jobs,
    )
    return AppContainer(
        config=config,
        db=db,
        storage=storage,
        users=users,
        jobs=jobs,
        worker=worker,
        auth_service=auth_service,
        job_service=job_service,
        inspection_service=inspection_service,
    )
