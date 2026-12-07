from __future__ import annotations

import logging
from pathlib import Path
import re
import shutil
from typing import BinaryIO, Protocol

from transcodage.config.settings import PipelineConfig
from transcodage.domain.exceptions import InvalidMediaError, ResourceLimitError

logger = logging.getLogger(__name__)
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_CHUNK_SIZE_BYTES = 64 * 1024


class StorageBackend(Protocol):
    """Contrat d'accès au stockage média (local aujourd'hui, extensible S3/R2 plus tard)."""

    def save_upload(self, job_id: str, filename: str, stream: BinaryIO) -> tuple[Path, int]:
        """Écrit un flux uploadé par morceaux et retourne (chemin, taille_octets)."""
        ...

    def output_path_for(self, job_id: str, filename: str) -> Path:
        """Retourne le chemin cible de sortie MP4 pour ce job."""
        ...

    def delete_input_dir(self, job_id: str) -> None:
        """Supprime le répertoire d'entrée temporaire d'un job."""
        ...

    def delete_job_files(self, job_id: str, output_path: Path | None = None) -> None:
        """Supprime l'entrée et le fichier de sortie associés à un job."""
        ...


class LocalStorageBackend:
    """Implémentation locale de StorageBackend sous storage/api_inputs et storage/outputs."""

    def __init__(self, config: PipelineConfig) -> None:
        self._config = config
        self._inputs_root = Path(config.default_api_inputs_dir)
        self._outputs_root = Path(config.default_output_dir)

    @staticmethod
    def sanitize_filename(filename: str) -> str:
        raw_name = Path(filename).name
        cleaned = _SAFE_FILENAME_RE.sub("_", raw_name).strip("._")
        return cleaned or "video.bin"

    def save_upload(self, job_id: str, filename: str, stream: BinaryIO) -> tuple[Path, int]:
        """Sauvegarde un upload en streaming avec contrôle strict de taille max."""
        safe_name = self.sanitize_filename(filename)
        job_dir = self._inputs_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        dest_path = job_dir / safe_name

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

    def delete_job_files(self, job_id: str, output_path: Path | None = None) -> None:
        self.delete_input_dir(job_id)
        if output_path is not None:
            resolved = Path(output_path)
            if resolved.is_file():
                resolved.unlink(missing_ok=True)
                logger.debug("Deleted output file '%s' for job=%s", resolved, job_id)
