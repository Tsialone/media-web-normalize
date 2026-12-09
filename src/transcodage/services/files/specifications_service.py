from __future__ import annotations

import logging
from dataclasses import dataclass

from transcodage.domain.common import StoredFileNotFoundError
from transcodage.domain.files import (
    FileReadStore,
    FileSpecifications,
    FileSpecificationsRepository,
    StoredFile,
)
from transcodage.domain.users import User
from transcodage.services.media import MediaInspectionService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FileSpecificationsResult:
    """Résultat retourné par le service de spécifications (`cached` indique un hit DB)."""

    specifications: FileSpecifications
    file: StoredFile
    cached: bool


class FileSpecificationsService:
    """Calcule au premier accès puis lit en cache DB les spécifications d'un fichier."""

    def __init__(
        self,
        file_read_store: FileReadStore,
        specs_repo: FileSpecificationsRepository,
        inspection_service: MediaInspectionService,
    ) -> None:
        self._file_read_store = file_read_store
        self._specs_repo = specs_repo
        self._inspection_service = inspection_service

    def get_or_compute(
        self,
        user: User,
        *,
        file_id: str,
        preferred_audio_lang: str | None = None,
        full_health_check: bool = False,
        use_cache: bool = True,
    ) -> FileSpecificationsResult:
        """Retourne les spécifications en base si `use_cache=True` et déjà calculées, sinon calcule et persiste."""
        user.ensure_active()
        stored_file = self._file_read_store.get(file_id)
        if stored_file is None:
            raise StoredFileNotFoundError(f"File '{file_id}' not found")
        stored_file.assert_owned_by(user)
        media_path = stored_file.ensure_video()

        normalized_lang = (
            preferred_audio_lang.strip().lower()
            if preferred_audio_lang and preferred_audio_lang.strip()
            else None
        )

        if use_cache:
            cached = self._specs_repo.get_by_file_id(file_id)
            if cached is not None and cached.matches_request(
                preferred_audio_lang=normalized_lang,
                full_health_check=full_health_check,
            ):
                logger.debug("Cache HIT file_specifications for file_id=%s", file_id)
                return FileSpecificationsResult(
                    specifications=cached,
                    file=stored_file,
                    cached=True,
                )

        outcome = self._inspection_service.inspect_path(
            media_path,
            source_filename=stored_file.original_filename,
            target_kind="output" if stored_file.is_output else "upload",
            preferred_audio_lang=normalized_lang,
            full_health_check=full_health_check,
        )
        specs = FileSpecifications(
            file_id=stored_file.file_id,
            user_id=stored_file.user_id,
            health=outcome.health,
            profile=outcome.profile,
            compatibility=outcome.compatibility,
            plan=outcome.plan,
            preferred_audio_lang=normalized_lang,
            health_check_mode="full" if full_health_check else "sample",
        )
        saved = self._specs_repo.upsert(specs)
        logger.info(
            "Computed and stored specifications for file_id=%s (action=%s, score=%s)",
            file_id,
            saved.plan.action.value,
            f"{saved.web_score_percent:.1f}%" if saved.web_score_percent is not None else "n/a",
        )
        return FileSpecificationsResult(
            specifications=saved,
            file=stored_file,
            cached=False,
        )
