from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common import (
    InvalidMediaError,
    JobNotFoundError,
    JobStateConflictError,
    StorageBackend,
    StoredFileNotFoundError,
)
from transcodage.domain.files import FileReadStore, StoredFile
from transcodage.domain.jobs import JobReadStore, JobStatus, TranscodeJob
from transcodage.domain.media import (
    BaseVideo,
    CompatibilityMatrixReport,
    HealthReport,
    MediaProfile,
    NormalizationPlan,
)
from transcodage.domain.users import User
from transcodage.infrastructure.media import CommandRunner

logger = logging.getLogger(__name__)
_VALID_JOB_TARGETS = frozenset({"auto", "source", "output"})


@dataclass(frozen=True)
class MediaInspectionOutcome:
    """Résultat complet d'inspection (santé, profil, matrice Web et décision)."""

    source_filename: str
    target_kind: str
    health: HealthReport
    profile: MediaProfile | None
    compatibility: CompatibilityMatrixReport | None
    plan: NormalizationPlan


class MediaInspectionService:
    """Cas d'usage métier exposant santé, profil, matrice Web et décision."""

    def __init__(
        self,
        config: PipelineConfig,
        runner: CommandRunner,
        storage: StorageBackend,
        job_read_store: JobReadStore,
        file_read_store: FileReadStore | None = None,
    ) -> None:
        self._config = config
        self._runner = runner
        self._storage = storage
        self._job_read_store = job_read_store
        self._file_read_store = file_read_store

    def _effective_config(
        self,
        *,
        preferred_audio_lang: str | None = None,
        full_health_check: bool = False,
    ) -> PipelineConfig:
        lang = (
            preferred_audio_lang.strip().lower()
            if preferred_audio_lang and preferred_audio_lang.strip()
            else self._config.preferred_audio_lang
        )
        return replace(
            self._config,
            preferred_audio_lang=lang,
            health_check_mode="full" if full_health_check else "sample",
        )

    def _require_owned_video_file(self, user: User, file_id: str) -> tuple[StoredFile, Path]:
        user.ensure_active()
        if self._file_read_store is None:
            raise InvalidMediaError("File store is not configured")
        stored_file = self._file_read_store.get(file_id)
        if stored_file is None:
            raise StoredFileNotFoundError(f"File '{file_id}' not found")
        stored_file.assert_owned_by(user)
        return stored_file, stored_file.ensure_video()

    def check_file_health(
        self,
        user: User,
        *,
        file_id: str,
        full_health_check: bool = False,
    ) -> HealthReport:
        """Exécute `check_health()` sur un fichier vidéo déjà uploadé sans ré-upload."""
        _, media_path = self._require_owned_video_file(user, file_id)
        cfg = self._effective_config(full_health_check=full_health_check)
        return BaseVideo(path=media_path, config=cfg, runner=self._runner).check_health()

    def inspect_file(
        self,
        user: User,
        *,
        file_id: str,
        preferred_audio_lang: str | None = None,
        full_health_check: bool = False,
    ) -> MediaInspectionOutcome:
        """Analyse complète d'un fichier vidéo déjà uploadé sans ré-upload."""
        stored_file, media_path = self._require_owned_video_file(user, file_id)
        return self.inspect_path(
            media_path,
            source_filename=stored_file.original_filename,
            target_kind="output" if stored_file.is_output else "upload",
            preferred_audio_lang=preferred_audio_lang,
            full_health_check=full_health_check,
        )

    def check_health_on_upload(
        self,
        user: User,
        *,
        filename: str,
        stream: BinaryIO,
        full_health_check: bool = False,
    ) -> HealthReport:
        """Exécute uniquement `check_health()` sur un fichier uploadé puis nettoie."""
        user.ensure_active()
        temp_id = f"health-{uuid4().hex}"
        saved_path, _ = self._storage.save_upload(temp_id, filename, stream)
        try:
            cfg = self._effective_config(full_health_check=full_health_check)
            return BaseVideo(path=saved_path, config=cfg, runner=self._runner).check_health()
        finally:
            self._storage.delete_input_dir(temp_id)

    def inspect_uploaded_stream(
        self,
        user: User,
        *,
        filename: str,
        stream: BinaryIO,
        preferred_audio_lang: str | None = None,
        full_health_check: bool = False,
    ) -> MediaInspectionOutcome:
        """Analyse complète (santé + profil + matrice Web + décision) d'un upload."""
        user.ensure_active()
        temp_id = f"inspect-{uuid4().hex}"
        saved_path, _ = self._storage.save_upload(temp_id, filename, stream)
        try:
            return self.inspect_path(
                saved_path,
                source_filename=Path(filename).name or "upload.bin",
                target_kind="upload",
                preferred_audio_lang=preferred_audio_lang,
                full_health_check=full_health_check,
            )
        finally:
            self._storage.delete_input_dir(temp_id)

    def inspect_job_media(
        self,
        user: User,
        *,
        job_id: str,
        target: str = "auto",
        preferred_audio_lang: str | None = None,
        full_health_check: bool = False,
    ) -> MediaInspectionOutcome:
        """Inspecte la source ou la sortie MP4 d'un job existant possédé par `user`."""
        normalized_target = target.strip().lower()
        if normalized_target not in _VALID_JOB_TARGETS:
            raise InvalidMediaError(
                f"Unsupported inspection target '{target}' (expected auto, source, or output)"
            )

        job = self._job_read_store.get(job_id)
        if job is None:
            raise JobNotFoundError(f"Job '{job_id}' not found")
        job.assert_owned_by(user)

        media_path, target_kind = self._resolve_job_media_path(job, normalized_target)
        effective_lang = preferred_audio_lang or job.preferred_audio_lang
        return self.inspect_path(
            media_path,
            source_filename=job.source_filename,
            target_kind=target_kind,
            preferred_audio_lang=effective_lang,
            full_health_check=full_health_check,
        )

    def inspect_path(
        self,
        path: Path,
        *,
        source_filename: str,
        target_kind: str,
        preferred_audio_lang: str | None = None,
        full_health_check: bool = False,
    ) -> MediaInspectionOutcome:
        """Exécute santé, extraction, matrice Web et décision sur un fichier disque."""
        cfg = self._effective_config(
            preferred_audio_lang=preferred_audio_lang,
            full_health_check=full_health_check,
        )
        video = BaseVideo(path=path, config=cfg, runner=self._runner)
        health = video.check_health()

        profile: MediaProfile | None = None
        compat: CompatibilityMatrixReport | None = None
        if health.is_healthy:
            profile = video.extract_profile()
            compat = video.evaluate_compatibility(profile=profile)

        plan = video.plan_normalization(health=health, profile=profile, matrix=compat)
        logger.info(
            "Inspected '%s' (%s): healthy=%s action=%s score=%s",
            source_filename,
            target_kind,
            health.is_healthy,
            plan.action.value,
            f"{compat.score_percent:.1f}%" if compat is not None else "n/a",
        )
        return MediaInspectionOutcome(
            source_filename=source_filename,
            target_kind=target_kind,
            health=health,
            profile=profile,
            compatibility=compat,
            plan=plan,
        )

    @staticmethod
    def _resolve_job_media_path(job: TranscodeJob, target: str) -> tuple[Path, str]:
        use_output = target == "output" or (
            target == "auto" and job.status == JobStatus.COMPLETED
        )
        if use_output:
            output_path, _ = job.ensure_downloadable()
            return output_path, "job_output"

        if job.status == JobStatus.RUNNING:
            raise JobStateConflictError("Cannot inspect job source while transcoding is running")
        if not job.input_path.is_file() or job.input_path.stat().st_size <= 0:
            raise JobNotFoundError(
                "Job source file is not available (upload incomplete or already cleaned up)"
            )
        return job.input_path, "job_source"
