from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import json
import logging
import math
from pathlib import Path
import shutil
import time
from typing import TYPE_CHECKING, Any

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common.exceptions import (
    CommandTimeoutError,
    CorruptedMediaError,
    InvalidMediaError,
    MediaSplitError,
    ResourceLimitError,
    TranscodeError,
)
from transcodage.domain.media._profile_parser import MediaProfileParser
from transcodage.domain.media.compatibility import (
    CompatibilityMatrixReport,
    WebCompatibilityEvaluator,
)
from transcodage.domain.media.decision import (
    NormalizationAction,
    NormalizationPlan,
    NormalizationPlanner,
    NormalizationResult,
    VideoTransform,
)
from transcodage.domain.media.models import HealthReport, MediaProfile, PartSelection

if TYPE_CHECKING:
    from transcodage.infrastructure.media.runner import CommandRunner
    from transcodage.infrastructure.media.workspace import Workspace

logger = logging.getLogger(__name__)

_NON_COPY_SEGMENTABLE_FORMATS = frozenset({
    "gif",
    "apng",
    "webp_pipe",
    "image2",
    "image2pipe",
    "tty",
})
_CONTAINER_EXTENSION_MAP = {
    "mp4": ".mp4",
    "mov": ".mp4",
    "m4v": ".mp4",
    "matroska": ".mkv",
    "webm": ".webm",
    "mpegts": ".ts",
    "avi": ".avi",
    "flv": ".flv",
}
_SUPPORTED_SEGMENT_EXTENSIONS = frozenset({
    ".mp4",
    ".mov",
    ".mkv",
    ".webm",
    ".ts",
    ".avi",
    ".flv",
})
_MKV_COPY_SUBTITLE_CODECS = frozenset({
    "subrip",
    "srt",
    "ass",
    "ssa",
    "webvtt",
    "hdmv_pgs_subtitle",
    "dvd_subtitle",
})
_STATIC_IMAGE_FORMATS = frozenset({
    "image2",
    "image2pipe",
    "jpeg_pipe",
    "png_pipe",
    "bmp_pipe",
    "tiff_pipe",
    "ppm_pipe",
    "pgm_pipe",
})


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

    def _validate_file_constraints(self) -> None:
        """Vérifie l'existence, la non-vacuité et la limite de taille du fichier."""
        if not self.exists:
            raise InvalidMediaError(f"Video file does not exist: {self._path}")
        size = self.size_bytes
        if size <= 0:
            raise InvalidMediaError(f"Video file is empty: {self._path}")
        if size > self._config.max_file_size_bytes:
            raise ResourceLimitError(
                f"Video file exceeds max size limit ({size} > {self._config.max_file_size_bytes} bytes)"
            )

    def _probe_json(self) -> dict[str, Any]:
        """Exécute ffprobe au format JSON et retourne la structure brute validée."""
        result = self._runner.run_ffprobe(
            [
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(self._path),
            ],
            timeout_seconds=self._config.probe_timeout_seconds,
        )
        if result.returncode != 0:
            details = result.stderr.strip() or f"exit code {result.returncode}"
            raise InvalidMediaError(f"ffprobe failed for '{self._path}': {details}")

        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise InvalidMediaError(f"Invalid ffprobe JSON output for '{self._path}'") from exc

        if not isinstance(payload, dict):
            raise InvalidMediaError(f"Unexpected ffprobe payload type for '{self._path}'")
        return payload

    @staticmethod
    def _find_primary_video_stream(streams: list[dict[str, Any]]) -> dict[str, Any]:
        """Retourne le premier flux vidéo réel en excluant les pochettes embarquées."""
        for stream in streams:
            if stream.get("codec_type") != "video":
                continue
            disposition = stream.get("disposition") or {}
            if disposition.get("attached_pic") == 1:
                continue
            return stream
        raise InvalidMediaError("No valid video stream found (excluding attached pictures)")

    @staticmethod
    def _parse_float(value: Any) -> float | None:
        if value is None:
            return None
        try:
            parsed = float(value)
        except (TypeError, ValueError):
            return None
        return parsed if math.isfinite(parsed) else None

    @classmethod
    def _parse_positive_float(cls, value: Any) -> float | None:
        parsed = cls._parse_float(value)
        return parsed if parsed is not None and parsed > 0 else None

    def _extract_duration_seconds(
        self,
        probe_data: dict[str, Any],
        primary_video_stream: dict[str, Any],
    ) -> float:
        """Extrait une durée positive depuis le conteneur ou le flux vidéo principal."""
        format_info = probe_data.get("format") or {}
        duration = self._parse_positive_float(format_info.get("duration"))
        if duration is None:
            duration = self._parse_positive_float(primary_video_stream.get("duration"))
        if duration is None:
            raise InvalidMediaError(f"Unable to determine a valid positive duration for '{self._path}'")
        if duration > self._config.max_duration_seconds:
            raise ResourceLimitError(
                f"Video duration exceeds limit ({duration:.2f}s > {self._config.max_duration_seconds}s)"
            )
        return duration

    @classmethod
    def _is_static_image(
        cls,
        format_name: str,
        primary_video_stream: dict[str, Any],
    ) -> bool:
        tokens = {token.strip().lower() for token in format_name.split(",") if token.strip()}
        if tokens & _STATIC_IMAGE_FORMATS:
            return True
        if "webp_pipe" in tokens:
            nb_frames = cls._parse_float(primary_video_stream.get("nb_frames"))
            if nb_frames is not None and nb_frames <= 1:
                return True
        return False

    def _check_stream_coherence(
        self,
        probe_data: dict[str, Any],
        primary_video_stream: dict[str, Any],
        container_duration: float,
    ) -> tuple[list[str], list[str]]:
        """Vérifie dimensions, start_time et cohérence des durées."""
        errors: list[str] = []
        warnings: list[str] = []

        width = self._parse_float(primary_video_stream.get("width")) or 0.0
        height = self._parse_float(primary_video_stream.get("height")) or 0.0
        if width <= 0 or height <= 0:
            errors.append(f"Invalid video dimensions: {width}x{height}")

        format_info = probe_data.get("format") or {}
        raw_start = format_info.get("start_time")
        if raw_start is not None:
            start_time = self._parse_float(raw_start)
            if start_time is None:
                errors.append(f"Invalid container start_time: {raw_start!r}")
            elif start_time < -1.0 or start_time > 10.0:
                warnings.append(f"Unusual container start_time offset: {start_time:.3f}s")

        stream_duration = self._parse_float(primary_video_stream.get("duration"))
        if stream_duration is not None:
            if stream_duration <= 0:
                errors.append(f"Invalid video stream duration: {stream_duration}")
            elif abs(container_duration - stream_duration) > max(5.0, 0.5 * container_duration):
                warnings.append(
                    "Container duration differs significantly from video stream duration "
                    f"({container_duration:.2f}s vs {stream_duration:.2f}s)"
                )

        return errors, warnings

    def _run_decode_pass(
        self,
        *,
        video_index: int,
        seek_seconds: float | None = None,
        sample_duration: float | None = None,
    ) -> tuple[int, list[str]]:
        args = ["-hide_banner", "-v", "error", "-xerror"]
        if seek_seconds is not None:
            args.extend(["-ss", f"{seek_seconds:.2f}"])
        args.extend(["-i", str(self._path)])
        if sample_duration is not None:
            args.extend(["-t", f"{sample_duration:.2f}"])
        args.extend(["-map", f"0:{video_index}", "-map", "0:a?", "-fps_mode", "vfr", "-f", "null", "-"])

        result = self._runner.run_ffmpeg(
            args,
            timeout_seconds=self._config.health_timeout_seconds,
        )
        error_lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
        unique_errors = list(dict.fromkeys(error_lines))[:5]
        if result.returncode != 0 and not unique_errors:
            unique_errors.append(f"ffmpeg decode check failed with exit code {result.returncode}")
        return len(error_lines), unique_errors

    def _run_decode_integrity_check(
        self,
        video_index: int,
        duration_seconds: float,
        full_decode: bool,
    ) -> tuple[int, list[str]]:
        """Exécute un décodage complet ou échantillonné (début/milieu/fin) avec -xerror."""
        use_full = (
            full_decode
            or self._config.health_check_mode.lower() == "full"
            or duration_seconds <= self._config.health_sample_threshold_seconds
        )
        if use_full:
            return self._run_decode_pass(video_index=video_index)

        windows = (
            (0.0, 3.0),
            (max(0.0, (duration_seconds / 2.0) - 1.5), 3.0),
            (max(0.0, duration_seconds - 4.0), 4.0),
        )
        total_errors_count = 0
        collected_errors: list[str] = []
        for offset, window in windows:
            count, window_errors = self._run_decode_pass(
                video_index=video_index,
                seek_seconds=offset,
                sample_duration=window,
            )
            total_errors_count += count
            for err in window_errors:
                if err not in collected_errors:
                    collected_errors.append(err)
            if total_errors_count > 0 or window_errors:
                break

        return total_errors_count, collected_errors[:5]

    def _finalize_health_report(self, report: HealthReport) -> HealthReport:
        if report.is_healthy:
            logger.info(
                "Health check PASSED for '%s' (warnings=%d)",
                self._path,
                len(report.warnings),
            )
        else:
            logger.warning(
                "Health check FAILED for '%s' (decode_errors=%d, errors=%s)",
                self._path,
                report.decode_errors_count,
                list(report.errors),
            )
        return report

    def check_health(self, *, full_decode: bool = False) -> HealthReport:
        """Vérifie l'intégrité, la présence d'un flux vidéo et la décodabilité."""
        effective_mode = (
            "full"
            if (full_decode or self._config.health_check_mode.lower() == "full")
            else "sample"
        )
        logger.info("Starting health check for '%s' (mode=%s)", self._path, effective_mode)
        errors: list[str] = []
        warnings: list[str] = []

        try:
            self._validate_file_constraints()
            probe_data = self._probe_json()
        except (InvalidMediaError, ResourceLimitError, CommandTimeoutError) as exc:
            return self._finalize_health_report(
                HealthReport(
                    is_healthy=False,
                    has_video_stream=False,
                    decode_errors_count=0,
                    errors=(str(exc),),
                )
            )

        streams = probe_data.get("streams") or []
        if not isinstance(streams, list):
            return self._finalize_health_report(
                HealthReport(
                    is_healthy=False,
                    has_video_stream=False,
                    errors=(f"Invalid streams list in ffprobe output for '{self._path}'",),
                )
            )

        try:
            primary_video = self._find_primary_video_stream(streams)
        except InvalidMediaError as exc:
            return self._finalize_health_report(
                HealthReport(
                    is_healthy=False,
                    has_video_stream=False,
                    errors=(str(exc),),
                )
            )

        format_name = str((probe_data.get("format") or {}).get("format_name") or "")
        if self._is_static_image(format_name, primary_video):
            return self._finalize_health_report(
                HealthReport(
                    is_healthy=False,
                    has_video_stream=False,
                    errors=(f"Static image format '{format_name}' is not a valid video",),
                )
            )

        video_index = primary_video.get("index")
        if video_index is None:
            return self._finalize_health_report(
                HealthReport(
                    is_healthy=False,
                    has_video_stream=False,
                    errors=("Primary video stream is missing stream index",),
                )
            )

        try:
            duration = self._extract_duration_seconds(probe_data, primary_video)
        except (InvalidMediaError, ResourceLimitError) as exc:
            errors.append(str(exc))
            return self._finalize_health_report(
                HealthReport(
                    is_healthy=False,
                    has_video_stream=True,
                    errors=tuple(errors),
                )
            )

        coherence_errors, coherence_warnings = self._check_stream_coherence(
            probe_data,
            primary_video,
            duration,
        )
        errors.extend(coherence_errors)
        warnings.extend(coherence_warnings)

        if errors:
            return self._finalize_health_report(
                HealthReport(
                    is_healthy=False,
                    has_video_stream=True,
                    errors=tuple(errors),
                    warnings=tuple(warnings),
                )
            )

        try:
            decode_errors_count, decode_errors = self._run_decode_integrity_check(
                int(video_index),
                duration_seconds=duration,
                full_decode=full_decode,
            )
        except CommandTimeoutError as exc:
            return self._finalize_health_report(
                HealthReport(
                    is_healthy=False,
                    has_video_stream=True,
                    decode_errors_count=1,
                    errors=(str(exc),),
                    warnings=tuple(warnings),
                )
            )

        errors.extend(decode_errors)
        return self._finalize_health_report(
            HealthReport(
                is_healthy=len(errors) == 0 and decode_errors_count == 0,
                has_video_stream=True,
                decode_errors_count=decode_errors_count,
                errors=tuple(errors),
                warnings=tuple(warnings),
            )
        )

    def extract_profile(self) -> MediaProfile:
        """Extrait les points clés du conteneur et des flux pour la normalisation."""
        logger.info("Extracting media profile for '%s'", self._path)
        self._validate_file_constraints()
        probe_data = self._probe_json()

        streams = probe_data.get("streams") or []
        if not isinstance(streams, list):
            raise InvalidMediaError(f"Invalid streams list in ffprobe output for '{self._path}'")

        primary_video = self._find_primary_video_stream(streams)
        if primary_video.get("index") is None:
            raise InvalidMediaError("Primary video stream is missing stream index")

        duration = self._extract_duration_seconds(probe_data, primary_video)
        profile = MediaProfileParser(self._path).parse(
            probe_data=probe_data,
            primary_video_stream=primary_video,
            duration_seconds=duration,
            fallback_size_bytes=self.size_bytes,
        )
        logger.info(
            "Extracted profile for '%s': format=%s video=%s %dx%d@%.2ffps(%s) "
            "hdr=%s audio=%d subs=%d faststart=%s",
            self._path,
            profile.container.format_name,
            profile.video.codec_name,
            profile.video.width,
            profile.video.height,
            profile.video.fps,
            "VFR" if profile.video.is_vfr else "CFR",
            profile.video.is_hdr,
            len(profile.audio_streams),
            len(profile.subtitle_streams),
            profile.container.has_faststart,
        )
        return profile

    def evaluate_compatibility(
        self,
        profile: MediaProfile | None = None,
    ) -> CompatibilityMatrixReport:
        """Évalue la vidéo face à la matrice WebCompatibilityCriteria."""
        resolved_profile = profile if profile is not None else self.extract_profile()
        evaluator = WebCompatibilityEvaluator(
            criteria=self._config.web_criteria,
            preferred_audio_lang=self._config.preferred_audio_lang,
        )
        return evaluator.evaluate(resolved_profile, source_path=self._path)

    def plan_normalization(
        self,
        health: HealthReport | None = None,
        profile: MediaProfile | None = None,
        matrix: CompatibilityMatrixReport | None = None,
    ) -> NormalizationPlan:
        """Détermine la décision et les transformations exactes pour normaliser la vidéo."""
        resolved_health = health if health is not None else self.check_health()
        resolved_profile = profile
        resolved_matrix = matrix

        if resolved_health.is_healthy:
            if resolved_profile is None:
                resolved_profile = self.extract_profile()
            if resolved_matrix is None:
                resolved_matrix = self.evaluate_compatibility(profile=resolved_profile)

        planner = NormalizationPlanner(
            criteria=self._config.web_criteria,
            preferred_audio_lang=self._config.preferred_audio_lang,
        )
        return planner.plan(
            health=resolved_health,
            profile=resolved_profile,
            matrix=resolved_matrix,
        )

    def _validate_normalized_output(
        self,
        output_path: Path,
    ) -> tuple[HealthReport, CompatibilityMatrixReport]:
        """Vérifie après traitement que le MP4 généré est sain et conforme Web."""
        if not output_path.is_file() or output_path.stat().st_size <= 0:
            raise TranscodeError(f"Normalized output file is missing or empty: {output_path}")

        output_video = BaseVideo(path=output_path, config=self._config, runner=self._runner)
        output_health = output_video.check_health()
        if not output_health.is_healthy:
            raise CorruptedMediaError(
                f"Normalized output failed health check: {list(output_health.errors)}"
            )

        output_matrix = output_video.evaluate_compatibility()
        if not output_matrix.required_passed:
            failed_keys = [c.key for c in output_matrix.failed_checks]
            raise TranscodeError(
                f"Normalized output did not satisfy required web criteria: {failed_keys}"
            )
        return output_health, output_matrix

    def _execute_normalization_plan(
        self,
        *,
        target_path: Path,
        resolved_plan: NormalizationPlan,
        resolved_profile: MediaProfile | None,
        progress_label: str | None,
        video_encoder: str | None,
        apply_faststart: bool | None,
        on_progress: Callable[[float, str], None] | None,
    ) -> None:
        """Exécute la copie ou la commande FFmpeg pour produire target_path."""
        from transcodage.infrastructure.media.ffmpeg_builder import FFmpegCommandBuilder
        from transcodage.infrastructure.media.progress import LogProgressReporter

        target_path.parent.mkdir(parents=True, exist_ok=True)
        temp_output = target_path.with_name(f".{target_path.stem}.tmp_{int(time.time() * 1000)}.mp4")

        logger.info(
            "Starting normalization for '%s' -> '%s' (action=%s)",
            self._path,
            target_path,
            resolved_plan.action.value,
        )

        try:
            if resolved_plan.action == NormalizationAction.COPY_AS_IS:
                if on_progress is not None:
                    on_progress(50.0, progress_label or "Copie directe")
                if target_path.resolve() != self._path.resolve():
                    shutil.copy2(self._path, temp_output)
                    shutil.move(str(temp_output), str(target_path))
                return

            assert resolved_profile is not None
            builder = FFmpegCommandBuilder(self._config)
            selected_encoder = (
                video_encoder
                if video_encoder is not None
                else (
                    builder.resolve_video_encoder(self._runner)
                    if resolved_plan.requires_video_encode
                    else "copy"
                )
            )
            ffmpeg_args = builder.build_args(
                input_path=self._path,
                output_path=temp_output,
                profile=resolved_profile,
                plan=resolved_plan,
                video_encoder=selected_encoder,
                apply_faststart=apply_faststart,
            )
            logger.debug("Running FFmpeg normalization args: %s", ffmpeg_args)
            reporter = LogProgressReporter(
                total_duration_seconds=resolved_profile.container.duration_seconds,
                label=progress_label or f"Progression ({self._path.name})",
                on_update=on_progress,
            )
            run_with_progress = getattr(self._runner, "run_ffmpeg_with_progress", None)
            if callable(run_with_progress):
                result = run_with_progress(
                    ffmpeg_args,
                    timeout_seconds=self._config.transcode_timeout_seconds,
                    on_progress=reporter.on_progress,
                )
            else:
                result = self._runner.run_ffmpeg(
                    ffmpeg_args,
                    timeout_seconds=self._config.transcode_timeout_seconds,
                )
            if result.returncode != 0:
                details = result.stderr.strip() or f"exit code {result.returncode}"
                raise TranscodeError(
                    f"FFmpeg normalization failed for '{self._path}': {details}"
                )
            if not temp_output.is_file() or temp_output.stat().st_size <= 0:
                raise TranscodeError(
                    f"FFmpeg produced missing or empty output for '{self._path}'"
                )
            shutil.move(str(temp_output), str(target_path))
        finally:
            if temp_output.exists():
                temp_output.unlink(missing_ok=True)

    def _build_cfr_fallback_plan(self, plan: NormalizationPlan) -> NormalizationPlan:
        """Construit un plan de ré-encodage vidéo CFR si une copie vidéo a produit du VFR."""
        next_action = (
            NormalizationAction.TRANSCODE_FULL
            if plan.requires_audio_encode
            else NormalizationAction.TRANSCODE_VIDEO
        )
        return replace(
            plan,
            action=next_action,
            video_transforms=(VideoTransform.CFR_CAP_30FPS, VideoTransform.YUV420P_BT709),
            apply_faststart=plan.apply_faststart or self._config.web_criteria.require_faststart,
            reasons=(*plan.reasons, "Fallback ré-encodage vidéo CFR suite à sortie VFR après copie"),
        )

    def normalize(
        self,
        output_path: Path,
        plan: NormalizationPlan | None = None,
        profile: MediaProfile | None = None,
        progress_label: str | None = None,
        video_encoder: str | None = None,
        apply_faststart: bool | None = None,
        on_progress: Callable[[float, str], None] | None = None,
    ) -> NormalizationResult:
        """Exécute la normalisation MP4 Web (copy, remux ou transcodage) avec post-contrôle."""
        started_at = time.monotonic()
        input_size = self.size_bytes
        target_path = Path(output_path)

        resolved_profile = profile
        resolved_plan = plan
        if resolved_plan is None:
            health = self.check_health()
            if health.is_healthy and resolved_profile is None:
                resolved_profile = self.extract_profile()
            resolved_plan = self.plan_normalization(health=health, profile=resolved_profile)

        if resolved_plan.action == NormalizationAction.REJECT:
            raise CorruptedMediaError(
                f"Cannot normalize rejected video '{self._path}': {list(resolved_plan.reasons)}"
            )

        if resolved_plan.requires_processing and resolved_profile is None:
            resolved_profile = self.extract_profile()

        self._execute_normalization_plan(
            target_path=target_path,
            resolved_plan=resolved_plan,
            resolved_profile=resolved_profile,
            progress_label=progress_label,
            video_encoder=video_encoder,
            apply_faststart=apply_faststart,
            on_progress=on_progress,
        )

        if on_progress is not None:
            on_progress(98.0, "Validation MP4 finale")
        try:
            output_health, output_matrix = self._validate_normalized_output(target_path)
        except TranscodeError as exc:
            if resolved_plan.requires_video_encode or "['video.cfr']" not in str(exc):
                raise
            if resolved_profile is None:
                resolved_profile = self.extract_profile()
            resolved_plan = self._build_cfr_fallback_plan(resolved_plan)
            logger.warning(
                "Copy/remux output for '%s' failed CFR validation; retrying with video re-encode (%s)",
                self._path,
                resolved_plan.action.value,
            )
            if target_path.exists() and target_path.resolve() != self._path.resolve():
                target_path.unlink(missing_ok=True)
            fallback_encoder = None if video_encoder == "copy" else video_encoder
            self._execute_normalization_plan(
                target_path=target_path,
                resolved_plan=resolved_plan,
                resolved_profile=resolved_profile,
                progress_label=progress_label,
                video_encoder=fallback_encoder,
                apply_faststart=apply_faststart,
                on_progress=on_progress,
            )
            if on_progress is not None:
                on_progress(98.0, "Validation MP4 finale")
            output_health, output_matrix = self._validate_normalized_output(target_path)
        output_size = target_path.stat().st_size
        elapsed = time.monotonic() - started_at

        norm_result = NormalizationResult(
            source_path=self._path,
            output_path=target_path,
            action=resolved_plan.action,
            plan=resolved_plan,
            input_size_bytes=input_size,
            output_size_bytes=output_size,
            output_health=output_health,
            output_compatibility=output_matrix,
            elapsed_seconds=elapsed,
        )
        logger.info(
            "Normalization finished for '%s' in %.2fs: action=%s size=%d->%d bytes (gain=%.1f%%) "
            "web_score=%.1f%%",
            self._path,
            elapsed,
            norm_result.action.value,
            input_size,
            output_size,
            norm_result.compression_ratio_percent,
            output_matrix.score_percent,
        )
        return norm_result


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

    @staticmethod
    def _ensure_segmentable_format(format_name: str) -> None:
        tokens = {token.strip().lower() for token in format_name.split(",") if token.strip()}
        if not tokens:
            return
        if tokens & _NON_COPY_SEGMENTABLE_FORMATS and not (tokens & set(_CONTAINER_EXTENSION_MAP)):
            raise MediaSplitError(
                f"Format '{format_name}' cannot be split losslessly with stream copy"
            )

    def _resolve_segment_extension(self, format_name: str) -> str:
        suffix = self._path.suffix.lower()
        if suffix in {".m4v"}:
            return ".mp4"
        if suffix in {".m2ts", ".mts"}:
            return ".ts"
        if suffix in _SUPPORTED_SEGMENT_EXTENSIONS:
            return suffix

        for token in (item.strip().lower() for item in format_name.split(",")):
            if token in _CONTAINER_EXTENSION_MAP:
                return _CONTAINER_EXTENSION_MAP[token]
        return ".mkv"

    @staticmethod
    def _build_safe_map_args(
        streams: list[dict[str, Any]],
        primary_video_index: int,
        target_ext: str,
    ) -> list[str]:
        """Sélectionne uniquement les flux compatibles afin d'exclure data/tmcd/attached_pic."""
        map_args: list[str] = ["-map", f"0:{primary_video_index}"]

        for stream in streams:
            stream_index = stream.get("index")
            if stream_index is None:
                continue
            codec_type = stream.get("codec_type")
            codec_name = str(stream.get("codec_name") or "").lower()

            if codec_type == "audio":
                map_args.extend(["-map", f"0:{stream_index}"])
            elif codec_type == "subtitle":
                if target_ext in {".mp4", ".mov"} and codec_name == "mov_text":
                    map_args.extend(["-map", f"0:{stream_index}"])
                elif target_ext == ".mkv" and codec_name in _MKV_COPY_SUBTITLE_CODECS:
                    map_args.extend(["-map", f"0:{stream_index}"])

        return map_args

    @staticmethod
    def _cleanup_partial_segments(workspace: Workspace, extension: str) -> None:
        for partial in workspace.job_dir.glob(f"segment_*{extension}"):
            if partial.is_file():
                partial.unlink(missing_ok=True)

    @staticmethod
    def _cleanup_existing_segments(workspace: Workspace) -> None:
        for existing in workspace.job_dir.glob("segment_*"):
            if existing.is_file():
                existing.unlink(missing_ok=True)

    def _measure_segment_duration(self, segment_path: Path, fallback_duration: float) -> float:
        try:
            segment_probe = BaseVideo(
                path=segment_path,
                config=self._config,
                runner=self._runner,
            )._probe_json()
        except InvalidMediaError:
            return fallback_duration

        format_duration = self._parse_positive_float(
            (segment_probe.get("format") or {}).get("duration")
        )
        return format_duration if format_duration is not None else fallback_duration

    def split(
        self,
        workspace: Workspace,
        parts: PartSelection | None = None,
    ) -> list[VideoSegment]:
        """Découpe la vidéo en segments de X minutes et conserve les parties demandées."""
        logger.info(
            "Starting split for '%s' (segment_minutes=%d, parts=%s)",
            self._path,
            self._config.segment_minutes,
            parts.raw_spec if parts is not None else None,
        )
        self._validate_file_constraints()
        probe_data = self._probe_json()

        streams = probe_data.get("streams") or []
        if not isinstance(streams, list):
            raise InvalidMediaError(f"Invalid streams list in ffprobe output for '{self._path}'")

        primary_video = self._find_primary_video_stream(streams)
        primary_video_index = primary_video.get("index")
        if primary_video_index is None:
            raise InvalidMediaError("Primary video stream is missing stream index")

        duration = self._extract_duration_seconds(probe_data, primary_video)
        if duration <= self._config.segment_seconds:
            if parts is not None and not parts.select_indices(1):
                raise MediaSplitError(
                    f"Requested parts '{parts.raw_spec}' out of range (video has 1 part)"
                )
            logger.info(
                "No split needed for '%s' (duration=%.2fs <= %ds)",
                self._path,
                duration,
                self._config.segment_seconds,
            )
            return [
                VideoSegment(
                    path=self._path,
                    config=self._config,
                    runner=self._runner,
                    index=0,
                    duration_seconds=duration,
                    is_temporary=False,
                    parent_path=self._path,
                )
            ]

        format_name = str((probe_data.get("format") or {}).get("format_name") or "")
        self._ensure_segmentable_format(format_name)

        target_ext = self._resolve_segment_extension(format_name)
        workspace.prepare()
        self._cleanup_existing_segments(workspace)
        pattern = workspace.segment_pattern(extension=target_ext)
        map_args = self._build_safe_map_args(streams, int(primary_video_index), target_ext)

        ffmpeg_args = [
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            str(self._path),
            *map_args,
            "-map_chapters",
            "-1",
            "-c",
            "copy",
            "-f",
            "segment",
            "-segment_time",
            str(self._config.segment_seconds),
            "-reset_timestamps",
            "1",
            str(pattern),
        ]

        try:
            result = self._runner.run_ffmpeg(
                ffmpeg_args,
                timeout_seconds=self._config.split_timeout_seconds,
            )
        except Exception:
            self._cleanup_partial_segments(workspace, target_ext)
            raise

        if result.returncode != 0:
            self._cleanup_partial_segments(workspace, target_ext)
            details = result.stderr.strip() or f"exit code {result.returncode}"
            logger.error("Split failed for '%s': %s", self._path, details)
            raise MediaSplitError(f"Failed to split '{self._path}': {details}")

        segment_files = sorted(workspace.job_dir.glob(f"segment_*{target_ext}"))
        if not segment_files or any(seg_file.stat().st_size <= 0 for seg_file in segment_files):
            self._cleanup_partial_segments(workspace, target_ext)
            logger.error("Segmentation produced invalid or empty output for '%s'", self._path)
            raise MediaSplitError(f"Segmentation produced invalid or empty output for '{self._path}'")

        if parts is not None:
            selected_indices = set(parts.select_indices(len(segment_files)))
            if not selected_indices:
                self._cleanup_partial_segments(workspace, target_ext)
                raise MediaSplitError(
                    f"Requested parts '{parts.raw_spec}' out of range (video has {len(segment_files)} parts)"
                )
        else:
            selected_indices = set(range(len(segment_files)))

        segments: list[VideoSegment] = []
        remaining = duration
        for idx, segment_file in enumerate(segment_files):
            estimated = min(float(self._config.segment_seconds), max(remaining, 0.1))
            remaining = max(0.0, remaining - estimated)
            if idx not in selected_indices:
                segment_file.unlink(missing_ok=True)
                logger.debug("Discarded unselected segment %d: %s", idx, segment_file)
                continue

            seg_duration = self._measure_segment_duration(segment_file, fallback_duration=estimated)
            segments.append(
                VideoSegment(
                    path=segment_file,
                    config=self._config,
                    runner=self._runner,
                    index=idx,
                    duration_seconds=seg_duration,
                    is_temporary=True,
                    parent_path=self._path,
                )
            )

        logger.info(
            "Split completed for '%s': kept %d/%d segment(s) in '%s'",
            self._path,
            len(segments),
            len(segment_files),
            workspace.job_dir,
        )
        return segments
