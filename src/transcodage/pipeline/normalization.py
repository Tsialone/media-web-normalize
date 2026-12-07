from __future__ import annotations

import logging
from pathlib import Path
import shutil
import time

from transcodage.config.settings import PipelineConfig
from transcodage.domain.decision import (
    NormalizationAction,
    NormalizationResult,
)
from transcodage.domain.exceptions import CorruptedMediaError, TranscodeError
from transcodage.domain.models import PartSelection
from transcodage.domain.video import BaseVideo, SourceVideo
from transcodage.infrastructure.ffmpeg_builder import FFmpegCommandBuilder
from transcodage.infrastructure.runner import CommandRunner
from transcodage.infrastructure.workspace import Workspace

logger = logging.getLogger(__name__)


class NormalizationPipeline:
    """Orchestre le flux complet : découpage, analyse, décision, traitement et assemblage MP4."""

    def __init__(self, config: PipelineConfig, runner: CommandRunner) -> None:
        self._config = config
        self._runner = runner

    @property
    def config(self) -> PipelineConfig:
        return self._config

    @property
    def runner(self) -> CommandRunner:
        return self._runner

    def default_output_path_for(self, input_path: Path) -> Path:
        """Retourne storage/outputs/<nom_du_fichier>.mp4."""
        return self._config.default_output_dir / f"{Path(input_path).stem}.mp4"

    @staticmethod
    def _write_concat_list(concat_file: Path, segment_outputs: list[Path]) -> None:
        lines = []
        for path in segment_outputs:
            escaped = path.resolve().as_posix().replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def normalize(
        self,
        input_path: Path,
        output_path: Path | None = None,
        parts: PartSelection | None = None,
        job_id: str | None = None,
        cleanup: bool = True,
    ) -> NormalizationResult:
        """Normalise une vidéo (mono ou multi-segments) vers un MP4 Web optimisé."""
        started_at = time.monotonic()
        target_output = Path(output_path) if output_path is not None else self.default_output_path_for(input_path)
        workspace = Workspace.for_video(self._config, input_path, job_id=job_id)
        source = SourceVideo(path=input_path, config=self._config, runner=self._runner)

        logger.info(
            "Starting normalization pipeline for '%s' -> '%s' (parts=%s, cleanup=%s)",
            source.path,
            target_output,
            parts.raw_spec if parts is not None else None,
            cleanup,
        )

        try:
            segments = source.split(workspace, parts=parts)
            if len(segments) == 1:
                return segments[0].normalize(output_path=target_output)

            workspace.prepare()
            segment_outputs: list[Path] = []
            last_plan = None
            for segment in segments:
                seg_out = workspace.path_for(f"norm_{segment.index:04d}.mp4")
                seg_result = segment.normalize(output_path=seg_out)
                segment_outputs.append(seg_result.output_path)
                last_plan = seg_result.plan

            assert last_plan is not None
            concat_file = workspace.path_for("concat_list.txt")
            self._write_concat_list(concat_file, segment_outputs)

            target_output.parent.mkdir(parents=True, exist_ok=True)
            temp_final = target_output.with_name(
                f".{target_output.stem}.concat_{int(time.time() * 1000)}.mp4"
            )
            try:
                concat_args = FFmpegCommandBuilder.build_concat_args(
                    concat_list_path=concat_file,
                    output_path=temp_final,
                )
                concat_res = self._runner.run_ffmpeg(
                    concat_args,
                    timeout_seconds=self._config.transcode_timeout_seconds,
                )
                if concat_res.returncode != 0:
                    details = concat_res.stderr.strip() or f"exit code {concat_res.returncode}"
                    raise TranscodeError(f"Segment concatenation failed: {details}")
                if not temp_final.is_file() or temp_final.stat().st_size <= 0:
                    raise TranscodeError("Segment concatenation produced missing or empty MP4")
                shutil.move(str(temp_final), str(target_output))
            finally:
                if temp_final.exists():
                    temp_final.unlink(missing_ok=True)

            output_video = BaseVideo(path=target_output, config=self._config, runner=self._runner)
            output_health = output_video.check_health()
            if not output_health.is_healthy:
                raise CorruptedMediaError(
                    f"Concatenated MP4 failed health check: {list(output_health.errors)}"
                )
            output_matrix = output_video.evaluate_compatibility()
            if not output_matrix.required_passed:
                failed = [c.key for c in output_matrix.failed_checks]
                raise TranscodeError(
                    f"Concatenated MP4 failed required web criteria: {failed}"
                )

            input_size = source.size_bytes
            output_size = target_output.stat().st_size
            elapsed = time.monotonic() - started_at

            final_result = NormalizationResult(
                source_path=source.path,
                output_path=target_output,
                action=last_plan.action,
                plan=last_plan,
                input_size_bytes=input_size,
                output_size_bytes=output_size,
                output_health=output_health,
                output_compatibility=output_matrix,
                elapsed_seconds=elapsed,
            )
            logger.info(
                "Multi-segment normalization completed for '%s' in %.2fs: "
                "segments=%d size=%d->%d bytes (gain=%.1f%%) score=%.1f%%",
                source.path,
                elapsed,
                len(segments),
                input_size,
                output_size,
                final_result.compression_ratio_percent,
                output_matrix.score_percent,
            )
            return final_result
        finally:
            if cleanup:
                workspace.cleanup()
