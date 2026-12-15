from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path

from transcodage.config.settings import PipelineConfig
from transcodage.domain.media.models import HealthReport, MediaProfile, PartSelection
from transcodage.domain.media.video import SourceVideo, VideoSegment
from transcodage.infrastructure.media.runner import CommandRunner
from transcodage.infrastructure.media.workspace import Workspace

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SegmentInspection:
    """Inspection result for a single video segment."""

    segment: VideoSegment
    health: HealthReport
    profile: MediaProfile | None = None


@dataclass(frozen=True)
class InspectionResult:
    """Overall result produced by the inspection pipeline."""

    source_path: Path
    segments: tuple[SegmentInspection, ...]


class InspectionPipeline:
    """Orchestrates splitting, health checking, and profile extraction."""

    def __init__(self, config: PipelineConfig, runner: CommandRunner) -> None:
        self._config = config
        self._runner = runner

    @property
    def config(self) -> PipelineConfig:
        """Return the pipeline configuration."""
        return self._config

    @property
    def runner(self) -> CommandRunner:
        """Return the media command runner."""
        return self._runner

    def inspect(
        self,
        input_path: Path,
        parts: PartSelection | None = None,
        job_id: str | None = None,
        cleanup: bool = True,
    ) -> InspectionResult:
        """Run the full flow: splitting, health check, and profile extraction."""
        logger.info(
            "Starting inspection pipeline for '%s' (job_id=%s, parts=%s, cleanup=%s)",
            input_path,
            job_id,
            parts.raw_spec if parts is not None else None,
            cleanup,
        )
        workspace = Workspace.for_video(self._config, input_path, job_id=job_id)
        source = SourceVideo(path=input_path, config=self._config, runner=self._runner)

        try:
            segments = source.split(workspace, parts=parts)
            inspections: list[SegmentInspection] = []
            for segment in segments:
                logger.debug("Inspecting segment %d: %s", segment.index, segment.path)
                health = segment.check_health()
                profile = segment.extract_profile() if health.is_healthy else None
                inspections.append(
                    SegmentInspection(segment=segment, health=health, profile=profile)
                )
            healthy_count = sum(1 for item in inspections if item.health.is_healthy)
            logger.info(
                "Completed inspection for '%s': %d segment(s), %d healthy",
                source.path,
                len(inspections),
                healthy_count,
            )
            return InspectionResult(
                source_path=source.path,
                segments=tuple(inspections),
            )
        finally:
            if cleanup:
                workspace.cleanup()
