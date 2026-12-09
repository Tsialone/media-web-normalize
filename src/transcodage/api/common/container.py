from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common import StorageBackend
from transcodage.infrastructure.media import CommandRunner, SubprocessMediaRunner
from transcodage.infrastructure.persistence import (
    DatabaseManager,
    SQLAlchemyFileRepository,
    SQLAlchemyFileSpecificationsRepository,
    SQLAlchemyJobRepository,
    SQLAlchemyStatusRepository,
    SQLAlchemyUserRepository,
)
from transcodage.infrastructure.security import PasswordHasher, TokenService
from transcodage.infrastructure.storage import LocalStorageBackend
from transcodage.services.auth import AuthService
from transcodage.services.files import FileService, FileSpecificationsService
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
    files: SQLAlchemyFileRepository
    file_specifications: SQLAlchemyFileSpecificationsRepository
    jobs: SQLAlchemyJobRepository
    statuses: SQLAlchemyStatusRepository
    worker: TranscodeWorker
    auth_service: AuthService
    file_service: FileService
    file_specifications_service: FileSpecificationsService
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
    files = SQLAlchemyFileRepository(db)
    file_specifications = SQLAlchemyFileSpecificationsRepository(db)
    jobs = SQLAlchemyJobRepository(db)
    statuses = SQLAlchemyStatusRepository(db)
    hasher = PasswordHasher()
    tokens = TokenService(config.jwt_secret_key, config.jwt_expire_minutes)
    resolved_runner = runner or SubprocessMediaRunner()
    if worker_factory is not None:
        worker = worker_factory(config, jobs, storage, resolved_runner)
        if getattr(worker, "_file_store", None) is None:
            worker._file_store = files
    else:
        worker = TranscodeWorker(
            config=config,
            job_store=jobs,
            storage=storage,
            runner=resolved_runner,
            file_store=files,
        )
    auth_service = AuthService(
        users=users,
        hasher=hasher,
        tokens=tokens,
        token_expire_minutes=config.jwt_expire_minutes,
    )
    file_service = FileService(
        read_store=files,
        write_store=files,
        job_read_store=jobs,
        storage=storage,
        file_retention_hours=config.file_retention_hours,
    )
    job_service = JobService(
        read_store=jobs,
        write_store=jobs,
        storage=storage,
        notifier=worker,
        file_read_store=files,
    )
    inspection_service = MediaInspectionService(
        config=config,
        runner=resolved_runner,
        storage=storage,
        job_read_store=jobs,
        file_read_store=files,
    )
    file_specifications_service = FileSpecificationsService(
        file_read_store=files,
        specs_repo=file_specifications,
        inspection_service=inspection_service,
    )
    return AppContainer(
        config=config,
        db=db,
        storage=storage,
        users=users,
        files=files,
        file_specifications=file_specifications,
        jobs=jobs,
        statuses=statuses,
        worker=worker,
        auth_service=auth_service,
        file_service=file_service,
        file_specifications_service=file_specifications_service,
        job_service=job_service,
        inspection_service=inspection_service,
    )
