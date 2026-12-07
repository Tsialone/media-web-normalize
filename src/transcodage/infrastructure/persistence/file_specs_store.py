from __future__ import annotations

import json
import threading

from sqlalchemy import delete

from transcodage.domain.files import FileSpecifications
from transcodage.infrastructure.persistence.database import (
    DatabaseManager,
    FileSpecificationsRecord,
    ensure_utc,
    utcnow,
)


class SQLAlchemyFileSpecificationsRepository:
    """Dépôt SQLAlchemy persistant mettant en cache les spécifications d'un fichier."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db
        self._lock = threading.Lock()

    def get_by_file_id(self, file_id: str) -> FileSpecifications | None:
        """Retourne les spécifications en cache pour `file_id`, ou `None`."""
        with self._db.session_scope() as session:
            record = session.get(FileSpecificationsRecord, file_id)
            return self._to_domain(record) if record is not None else None

    def upsert(self, specs: FileSpecifications) -> FileSpecifications:
        """Insère ou met à jour atomiquement les spécifications calculées d'un fichier."""
        now = utcnow()
        computed_at = ensure_utc(specs.computed_at) if specs.computed_at is not None else now
        serialized = json.dumps(specs.to_payload_dict(), ensure_ascii=False, separators=(",", ":"))
        level_value = specs.compatibility_level.value if specs.compatibility_level is not None else None

        with self._lock, self._db.session_scope() as session:
            record = session.get(FileSpecificationsRecord, specs.file_id)
            if record is None:
                record = FileSpecificationsRecord(
                    file_id=specs.file_id,
                    user_id=specs.user_id,
                    is_healthy=specs.is_healthy,
                    has_video_stream=specs.has_video_stream,
                    web_score_percent=specs.web_score_percent,
                    compatibility_level=level_value,
                    recommended_action=specs.plan.action.value,
                    preferred_audio_lang=specs.preferred_audio_lang,
                    health_check_mode=specs.health_check_mode,
                    payload_json=serialized,
                    computed_at=computed_at,
                    updated_at=now,
                )
                session.add(record)
            else:
                record.is_healthy = specs.is_healthy
                record.has_video_stream = specs.has_video_stream
                record.web_score_percent = specs.web_score_percent
                record.compatibility_level = level_value
                record.recommended_action = specs.plan.action.value
                record.preferred_audio_lang = specs.preferred_audio_lang
                record.health_check_mode = specs.health_check_mode
                record.payload_json = serialized
                record.computed_at = computed_at
                record.updated_at = now
            session.flush()
            return self._to_domain(record)

    def delete_by_file_id(self, file_id: str) -> bool:
        """Supprime le cache de spécifications d'un fichier."""
        with self._lock, self._db.session_scope() as session:
            result = session.execute(
                delete(FileSpecificationsRecord).where(
                    FileSpecificationsRecord.file_id == file_id
                )
            )
            return bool(result.rowcount)

    @staticmethod
    def _to_domain(record: FileSpecificationsRecord) -> FileSpecifications:
        payload = json.loads(record.payload_json)
        return FileSpecifications.from_payload_dict(
            file_id=record.file_id,
            user_id=record.user_id,
            payload=payload,
            preferred_audio_lang=record.preferred_audio_lang,
            health_check_mode=record.health_check_mode,
            computed_at=ensure_utc(record.computed_at),
            updated_at=ensure_utc(record.updated_at),
        )
