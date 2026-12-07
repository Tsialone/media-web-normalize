from __future__ import annotations

from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING
import uuid

if TYPE_CHECKING:
    from transcodage.config.settings import PipelineConfig


class Workspace:
    """Représente l'espace de travail temporaire isolé pour un job vidéo."""

    def __init__(self, root_dir: Path, job_id: str | None = None) -> None:
        self._root_dir = Path(root_dir)
        self._job_id = job_id or uuid.uuid4().hex
        self._job_dir = self._root_dir / self._job_id

    @classmethod
    def for_segments(cls, config: PipelineConfig, job_id: str | None = None) -> Workspace:
        """Crée un espace de travail isolé sous le dossier par défaut des segments."""
        return cls(root_dir=config.default_segments_dir, job_id=job_id)

    @property
    def job_id(self) -> str:
        """Identifiant unique du job associé à cet espace de travail."""
        return self._job_id

    @property
    def job_dir(self) -> Path:
        """Chemin du répertoire temporaire dédié au job."""
        return self._job_dir

    def prepare(self) -> Path:
        """Crée le répertoire temporaire du job sur le disque."""
        raise NotImplementedError("Workspace preparation will be implemented in Sprint 1-2")

    def segment_pattern(self, extension: str = ".mp4") -> Path:
        """Retourne le motif de nommage pour les segments générés."""
        normalized_ext = extension if extension.startswith(".") else f".{extension}"
        return self._job_dir / f"segment_%04d{normalized_ext}"

    def path_for(self, filename: str) -> Path:
        """Construit un chemin sûr à l'intérieur du répertoire du job."""
        return self._job_dir / Path(filename).name

    def cleanup(self) -> None:
        """Supprime le répertoire temporaire et tout son contenu."""
        raise NotImplementedError("Workspace cleanup will be implemented in Sprint 1-2")

    def __enter__(self) -> Workspace:
        self.prepare()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.cleanup()
