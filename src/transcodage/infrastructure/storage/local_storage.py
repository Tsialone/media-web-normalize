from __future__ import annotations

import logging
from pathlib import Path
import re
import shutil
from typing import BinaryIO

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common.storage_port import StorageBackend
from transcodage.domain.common.exceptions import (
    InvalidMediaError,
    JobStateConflictError,
    ResourceLimitError,
)

logger = logging.getLogger(__name__)
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_CHUNK_SIZE_BYTES = 4 * 1024 * 1024


class LocalStorageBackend:
    """Implémentation locale de StorageBackend sous storage/api_inputs et storage/outputs."""

    def __init__(self, config: PipelineConfig) -> None:
        self._config = config
        self._inputs_root = Path(config.default_api_inputs_dir)
        self._files_root = Path(config.default_files_dir)
        self._outputs_root = Path(config.default_output_dir)

    @staticmethod
    def sanitize_filename(filename: str) -> str:
        raw_name = Path(filename).name
        cleaned = _SAFE_FILENAME_RE.sub("_", raw_name).strip("._")
        return cleaned or "video.bin"

    def prepare_upload_target(self, job_id: str, filename: str) -> Path:
        """Prépare le chemin destination isolé sous `storage/api_inputs/<job_id>/`."""
        safe_name = self.sanitize_filename(filename)
        job_dir = self._inputs_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        return job_dir / safe_name

    def prepare_file_upload_target(self, file_id: str, filename: str) -> Path:
        """Prépare le chemin destination isolé sous `storage/files/<file_id>/`."""
        safe_name = self.sanitize_filename(filename)
        file_dir = self._files_root / file_id
        file_dir.mkdir(parents=True, exist_ok=True)
        return file_dir / safe_name

    def append_upload_chunk(
        self,
        dest_path: Path,
        data: bytes,
        *,
        expected_offset: int | None = None,
    ) -> int:
        """Ajoute un bloc binaire en vérifiant l'offset et le plafond anti-DoS."""
        resolved_dest = Path(dest_path).resolve()
        allowed_roots = (self._inputs_root.resolve(), self._files_root.resolve())
        if not any(resolved_dest.is_relative_to(root) for root in allowed_roots):
            raise InvalidMediaError("Invalid upload target path")

        resolved_dest.parent.mkdir(parents=True, exist_ok=True)
        current_size = resolved_dest.stat().st_size if resolved_dest.is_file() else 0
        if expected_offset is not None and expected_offset != current_size:
            raise JobStateConflictError(
                f"Chunk offset mismatch: expected {current_size}, got {expected_offset}"
            )

        new_size = current_size + len(data)
        max_bytes = self._config.max_file_size_bytes
        if new_size > max_bytes:
            shutil.rmtree(resolved_dest.parent, ignore_errors=True)
            raise ResourceLimitError(
                f"Uploaded file exceeds max size limit ({max_bytes} bytes)"
            )

        if data:
            with resolved_dest.open("ab") as handle:
                handle.write(data)
        elif not resolved_dest.exists():
            resolved_dest.touch()
        return new_size

    def finalize_upload(self, dest_path: Path) -> tuple[Path, int]:
        """Vérifie qu'un upload chunké/streamé est complet et non vide."""
        resolved_dest = Path(dest_path)
        size_bytes = resolved_dest.stat().st_size if resolved_dest.is_file() else 0
        if size_bytes <= 0:
            shutil.rmtree(resolved_dest.parent, ignore_errors=True)
            raise InvalidMediaError("Uploaded video file is empty")
        return resolved_dest, size_bytes

    def save_upload(self, job_id: str, filename: str, stream: BinaryIO) -> tuple[Path, int]:
        """Sauvegarde un upload en streaming avec contrôle strict de taille max."""
        dest_path = self.prepare_upload_target(job_id, filename)
        job_dir = dest_path.parent

        max_bytes = self._config.max_file_size_bytes
        total_bytes = 0
        try:
            with dest_path.open("wb") as handle:
                while True:
                    chunk = stream.read(_CHUNK_SIZE_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise ResourceLimitError(
                            f"Uploaded file exceeds max size limit ({max_bytes} bytes)"
                        )
                    handle.write(chunk)

            if total_bytes <= 0:
                raise InvalidMediaError("Uploaded video file is empty")
        except Exception:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise

        logger.debug("Saved streamed upload '%s' (%d bytes) for job=%s", dest_path, total_bytes, job_id)
        return dest_path, total_bytes

    def output_path_for(self, job_id: str, filename: str) -> Path:
        """Retourne un chemin unique storage/outputs/<stem>_<job_id[:8]>.mp4."""
        self._outputs_root.mkdir(parents=True, exist_ok=True)
        safe_stem = Path(self.sanitize_filename(filename)).stem or "video"
        short_id = job_id[:8]
        return self._outputs_root / f"{safe_stem}_{short_id}.mp4"

    def delete_input_dir(self, job_id: str) -> None:
        job_dir = self._inputs_root / job_id
        if job_dir.exists():
            shutil.rmtree(job_dir, ignore_errors=True)
            logger.debug("Deleted API input directory for job=%s", job_id)

    def delete_file_dir(self, file_id: str) -> None:
        file_dir = self._files_root / file_id
        if file_dir.exists():
            shutil.rmtree(file_dir, ignore_errors=True)
            logger.debug("Deleted file directory for file_id=%s", file_id)

    def delete_stored_file(self, file_id: str, storage_path: Path | None = None) -> None:
        self.delete_file_dir(file_id)
        if storage_path is not None:
            resolved = Path(storage_path)
            if resolved.is_file():
                resolved.unlink(missing_ok=True)
                logger.debug("Deleted stored file '%s' for file_id=%s", resolved, file_id)

    def delete_job_files(self, job_id: str, output_path: Path | None = None) -> None:
        self.delete_input_dir(job_id)
        if output_path is not None:
            resolved = Path(output_path)
            if resolved.is_file():
                resolved.unlink(missing_ok=True)
                logger.debug("Deleted output file '%s' for job=%s", resolved, job_id)
