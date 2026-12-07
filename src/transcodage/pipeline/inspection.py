from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from transcodage.config.settings import PipelineConfig
from transcodage.domain.models import HealthReport, MediaProfile
from transcodage.domain.video import VideoSegment
from transcodage.infrastructure.runner import CommandRunner


@dataclass(frozen=True)
class SegmentInspection:
    """Résultat d'inspection d'un segment vidéo."""

    segment: VideoSegment
    health: HealthReport
    profile: MediaProfile | None = None


@dataclass(frozen=True)
class InspectionResult:
    """Résultat global produit par le pipeline d'inspection."""

    source_path: Path
    segments: tuple[SegmentInspection, ...]


class InspectionPipeline:
    """Orchestre le découpage, la vérification de santé et l'extraction de profil."""

    def __init__(self, config: PipelineConfig, runner: CommandRunner) -> None:
        self._config = config
        self._runner = runner

    @property
    def config(self) -> PipelineConfig:
        """Configuration utilisée par le pipeline."""
        return self._config

    @property
    def runner(self) -> CommandRunner:
        """Exécuteur média utilisé par le pipeline."""
        return self._runner

    def inspect(self, input_path: Path) -> InspectionResult:
        """Exécute le flux complet d'analyse sur une vidéo source."""
        raise NotImplementedError("Inspection pipeline will be implemented after Sprint 1-4")
