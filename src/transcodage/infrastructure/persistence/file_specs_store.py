from __future__ import annotations

import json
import threading

from sqlalchemy import delete, select

from transcodage.domain.common.exceptions import StoredFileNotFoundError
from transcodage.domain.files import FileSpecifications
from transcodage.infrastructure.persistence.database import (
    DatabaseManager,
    FileSpecificationsRecord,
    StoredFileRecord,
    UserRecord,
    ensure_utc,
    utcnow,
)


class SQLAlchemyFileSpecificationsRepository:
    """Dépôt SQLAlchemy persistant mettant en cache les spécifications d'un fichier."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db
        self._lock = threading.Lock()

    def get_by_file_id(self, file_id: str) -> FileSpecifications | None:
        """Retourne les spécifications en cache pour `file_id` (uuid), ou `None`."""
        with self._db.session_scope() as session:
            row = session.execute(
                select(FileSpecificationsRecord, StoredFileRecord.uuid, UserRecord.uuid)
                .join(StoredFileRecord, FileSpecificationsRecord.file_id == StoredFileRecord.file_id)
                .join(UserRecord, FileSpecificationsRecord.user_id == UserRecord.user_id)
                .where(StoredFileRecord.uuid == file_id)
            ).first()
            return self._to_domain(row[0], row[1], row[2]) if row is not None else None

    def upsert(self, specs: FileSpecifications) -> FileSpecifications:
        """Insère ou met à jour atomiquement les spécifications calculées d'un fichier."""
        now = utcnow()
        computed_at = ensure_utc(specs.computed_at) if specs.computed_at is not None else now
        serialized = json.dumps(specs.to_payload_dict(), ensure_ascii=False, separators=(",", ":"))
        level_value = specs.compatibility_level.value if specs.compatibility_level is not None else None

        with self._lock, self._db.session_scope() as session:
            file_rec = session.scalar(
                select(StoredFileRecord).where(StoredFileRecord.uuid == specs.file_id)
            )
            if file_rec is None:
                raise StoredFileNotFoundError(f"Unknown file '{specs.file_id}'")
            user_rec = session.scalar(
                select(UserRecord).where(UserRecord.uuid == specs.user_id)
            )
            assert user_rec is not None

            record = session.get(FileSpecificationsRecord, file_rec.file_id)
            if record is None:
                record = FileSpecificationsRecord(
                    file_id=file_rec.file_id,
                    user_id=user_rec.user_id,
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
            return self._to_domain(record, file_rec.uuid, user_rec.uuid)

    def delete_by_file_id(self, file_id: str) -> bool:
        """Supprime le cache de spécifications d'un fichier."""
        with self._lock, self._db.session_scope() as session:
            db_file_id = session.scalar(
                select(StoredFileRecord.file_id).where(StoredFileRecord.uuid == file_id)
            )
            if db_file_id is None:
                return False
            result = session.execute(
                delete(FileSpecificationsRecord).where(
                    FileSpecificationsRecord.file_id == db_file_id
                )
            )
            return bool(result.rowcount)

    @staticmethod
    def _to_domain(
        record: FileSpecificationsRecord,
        file_uuid: str,
        user_uuid: str,
    ) -> FileSpecifications:
        payload = json.loads(record.payload_json)
        return FileSpecifications.from_payload_dict(
            file_id=file_uuid,
            user_id=user_uuid,
            payload=payload,
            preferred_audio_lang=record.preferred_audio_lang,
            health_check_mode=record.health_check_mode,
            computed_at=ensure_utc(record.computed_at),
            updated_at=ensure_utc(record.updated_at),
        )
