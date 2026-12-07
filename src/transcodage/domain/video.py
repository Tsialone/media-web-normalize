from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from transcodage.config.settings import PipelineConfig
from transcodage.domain.models import HealthReport, MediaProfile

if TYPE_CHECKING:
    from transcodage.infrastructure.runner import CommandRunner
    from transcodage.infrastructure.workspace import Workspace


class BaseVideo:
    """Classe mère concrète représentant toute vidéo existante sur disque."""

    def __init__(
        self,
        path: Path,
        config: PipelineConfig,
        runner: CommandRunner,
    ) -> None:
        self._path = Path(path)
        self._config = config
        self._runner = runner

    @property
    def path(self) -> Path:
        """Chemin du fichier vidéo sur disque."""
        return self._path

    @property
    def config(self) -> PipelineConfig:
        """Configuration associée au traitement de cette vidéo."""
        return self._config

    @property
    def runner(self) -> CommandRunner:
        """Exécuteur média utilisé pour analyser ou manipuler cette vidéo."""
        return self._runner

    @property
    def exists(self) -> bool:
        """Indique si le fichier existe sur le disque."""
        return self._path.is_file()

    @property
    def size_bytes(self) -> int:
        """Taille du fichier en octets (0 s'il n'existe pas)."""
        if not self.exists:
            return 0
        return self._path.stat().st_size

    def check_health(self) -> HealthReport:
        """Vérifie l'intégrité, la présence d'un flux vidéo et la décodabilité."""
        raise NotImplementedError("Video health check will be implemented in Sprint 1-3")

    def extract_profile(self) -> MediaProfile:
        """Extrait les points clés du conteneur et des flux pour la normalisation."""
        raise NotImplementedError("Metadata extraction will be implemented in Sprint 1-4")


class VideoSegment(BaseVideo):
    """Segment vidéo issu d'un découpage, héritant des comportements de BaseVideo."""

    def __init__(
        self,
        path: Path,
        config: PipelineConfig,
        runner: CommandRunner,
        index: int,
        duration_seconds: float,
        is_temporary: bool,
        parent_path: Path | None = None,
    ) -> None:
        super().__init__(path=path, config=config, runner=runner)
        self._index = index
        self._duration_seconds = duration_seconds
        self._is_temporary = is_temporary
        self._parent_path = Path(parent_path) if parent_path is not None else None

    @property
    def index(self) -> int:
        """Position ordonnée du segment (0, 1, 2...)."""
        return self._index

    @property
    def duration_seconds(self) -> float:
        """Durée estimée ou mesurée du segment en secondes."""
        return self._duration_seconds

    @property
    def is_temporary(self) -> bool:
        """Indique si le segment est un fichier temporaire créé lors du découpage."""
        return self._is_temporary

    @property
    def parent_path(self) -> Path | None:
        """Chemin de la vidéo source d'origine."""
        return self._parent_path


class SourceVideo(BaseVideo):
    """Vidéo source en entrée capable de se découper en segments ordonnés."""

    def split(self, workspace: Workspace) -> list[VideoSegment]:
        """Découpe la vidéo en segments de X minutes dans le workspace fourni."""
        raise NotImplementedError("Source video splitting will be implemented in Sprint 1-2")
