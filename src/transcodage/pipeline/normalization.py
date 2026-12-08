from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import shutil
import time

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common.exceptions import CorruptedMediaError, TranscodeError
from transcodage.domain.media.decision import NormalizationResult
from transcodage.domain.media.models import PartSelection
from transcodage.domain.media.video import BaseVideo, SourceVideo
from transcodage.infrastructure.media.ffmpeg_builder import FFmpegCommandBuilder
from transcodage.infrastructure.media.progress import LogProgressReporter
from transcodage.infrastructure.media.runner import CommandRunner
from transcodage.infrastructure.media.workspace import Workspace

logger = logging.getLogger(__name__)


class NormalizationPipeline:
    """Orchestre la normalisation MP4 Web en flux direct (Option A) ou segmenté."""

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

    @staticmethod
    def _scale_progress(
        base: float,
        span: float,
        callback: Callable[[float, str], None] | None,
    ) -> Callable[[float, str], None] | None:
        if callback is None:
            return None

        def _wrapped(percent: float, label: str) -> None:
            scaled = base + (max(0.0, min(100.0, percent)) / 100.0) * span
            callback(scaled, label)

        return _wrapped

    def normalize(
        self,
        input_path: Path,
        output_path: Path | None = None,
        parts: PartSelection | None = None,
        job_id: str | None = None,
        cleanup: bool = True,
        split: bool = False,
        on_progress: Callable[[float, str], None] | None = None,
    ) -> NormalizationResult:
        """Normalise une vidéo en flux direct (défaut) ou en mode segmenté (--parts / --split)."""
        started_at = time.monotonic()
        target_output = (
            Path(output_path)
            if output_path is not None
            else self.default_output_path_for(input_path)
        )
        source = SourceVideo(path=input_path, config=self._config, runner=self._runner)

        use_split = split or (parts is not None)
        logger.info(
            "Starting normalization pipeline for '%s' -> '%s' "
            "(mode=%s, device=%s, parts=%s, cleanup=%s)",
            source.path,
            target_output,
            "segmented" if use_split else "direct-stream",
            self._config.processing_device,
            parts.raw_spec if parts is not None else None,
            cleanup,
        )

        if on_progress is not None:
            on_progress(5.0, "Analyse et contrôle santé")

        # Option A : sans --parts ni --split, aucun découpage intermédiaire (1x disque)
        if not use_split:
            return source.normalize(
                output_path=target_output,
                apply_faststart=True,
                on_progress=on_progress,
            )

        workspace = Workspace.for_video(self._config, input_path, job_id=job_id)
        try:
            segments = source.split(workspace, parts=parts)
            if len(segments) == 1:
                result = segments[0].normalize(
                    output_path=target_output,
                    apply_faststart=True,
                    on_progress=on_progress,
                )
                if segments[0].is_temporary and cleanup:
                    segments[0].path.unlink(missing_ok=True)
                return result

            workspace.prepare()
            segment_outputs: list[Path] = []
            last_plan = None
            resolved_encoder: str | None = None
            total_segments = len(segments)
            total_duration = sum(seg.duration_seconds for seg in segments)
            segment_span = 80.0 / total_segments

            for idx, segment in enumerate(segments):
                seg_health = segment.check_health()
                seg_profile = segment.extract_profile() if seg_health.is_healthy else None
                seg_plan = segment.plan_normalization(health=seg_health, profile=seg_profile)

                if seg_plan.requires_video_encode and resolved_encoder is None:
                    resolved_encoder = FFmpegCommandBuilder(self._config).resolve_video_encoder(
                        self._runner
                    )

                seg_out = workspace.path_for(f"norm_{segment.index:04d}.mp4")
                # Pas de +faststart sur les segments intermédiaires : appliqué une seule fois à la fin
                seg_result = segment.normalize(
                    output_path=seg_out,
                    plan=seg_plan,
                    profile=seg_profile,
                    progress_label=f"Segment {idx + 1}/{total_segments}",
                    video_encoder=resolved_encoder,
                    apply_faststart=False,
                    on_progress=self._scale_progress(
                        10.0 + idx * segment_span,
                        segment_span,
                        on_progress,
                    ),
                )
                if segment.is_temporary and cleanup:
                    segment.path.unlink(missing_ok=True)
                    logger.debug("Released temporary source segment: %s", segment.path)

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
                concat_reporter = LogProgressReporter(
                    total_duration_seconds=total_duration,
                    label="Assemblage MP4",
                    on_update=self._scale_progress(90.0, 8.0, on_progress),
                )
                run_with_progress = getattr(self._runner, "run_ffmpeg_with_progress", None)
                if callable(run_with_progress):
                    concat_res = run_with_progress(
                        concat_args,
                        timeout_seconds=self._config.transcode_timeout_seconds,
                        on_progress=concat_reporter.on_progress,
                    )
                else:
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

            if on_progress is not None:
                on_progress(98.0, "Validation MP4 finale")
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
