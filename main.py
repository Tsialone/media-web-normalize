from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from transcodage import (  # noqa: E402
    CommandRunner,
    CompatibilityMatrixReport,
    HealthReport,
    InspectionPipeline,
    InspectionResult,
    LoggingConfigurator,
    MediaProfile,
    NormalizationPipeline,
    NormalizationPlan,
    NormalizationResult,
    PartSelection,
    PipelineConfig,
    SourceVideo,
    SubprocessMediaRunner,
    TranscodeError,
    Workspace,
)

_LOG_LEVEL_CHOICES = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class TranscodeCLI:
    """Modular command-line interface to drive video actions."""

    def __init__(
        self,
        runner: CommandRunner | None = None,
        configure_logging: bool = True,
    ) -> None:
        self._custom_runner = runner
        self._configure_logging = configure_logging

    def run(self, argv: list[str] | None = None) -> int:
        """Main CLI entry point."""
        parser = self._build_parser()
        args = parser.parse_args(argv)

        handlers = {
            "split": self._handle_split,
            "check": self._handle_check,
            "inspect": self._handle_inspect,
            "check-web": self._handle_check_web,
            "normalize": self._handle_normalize,
        }
        return handlers[args.command](args)

    @staticmethod
    def _build_logging_parent() -> argparse.ArgumentParser:
        parent = argparse.ArgumentParser(add_help=False)
        parent.add_argument(
            "--log-level",
            choices=_LOG_LEVEL_CHOICES,
            default=PipelineConfig().log_level,
            help="Logging verbosity level (default: INFO)",
        )
        parent.add_argument(
            "--no-log-file",
            action="store_true",
            help="Disable writing logs to storage/logs/transcodage.log",
        )
        return parent

    @staticmethod
    def _add_segment_options(
        subparser: argparse.ArgumentParser,
        *,
        include_cleanup: bool = True,
    ) -> None:
        subparser.add_argument(
            "video",
            help="Filename in storage/inputs/ or full path",
        )
        subparser.add_argument(
            "--minutes",
            type=int,
            default=PipelineConfig().segment_minutes,
            help="Maximum segment duration in minutes (default: 5)",
        )
        subparser.add_argument(
            "--parts",
            default=None,
            help="Parts to keep (1-indexed), e.g. '[1:2]', '1:2', '2:', ':2', '2', '1,3'",
        )
        subparser.add_argument(
            "--job-id",
            default=None,
            help="Custom folder name inside storage/segments/ (default: filename)",
        )
        subparser.add_argument(
            "--max-duration",
            type=int,
            default=None,
            help="Maximum accepted video duration in seconds (default: 7200)",
        )
        if include_cleanup:
            subparser.add_argument(
                "--cleanup",
                action="store_true",
                help="Delete temporary segments after execution",
            )

    def _build_parser(self) -> argparse.ArgumentParser:
        logging_parent = self._build_logging_parent()
        parser = argparse.ArgumentParser(
            prog="main.py",
            description="CLI tool for video analysis and web normalization.",
        )
        subparsers = parser.add_subparsers(dest="command", required=True)

        split_parser = subparsers.add_parser(
            "split",
            parents=[logging_parent],
            help="Split a video into X-minute segments",
        )
        self._add_segment_options(split_parser)
        split_parser.add_argument(
            "--check",
            action="store_true",
            help="Also check the health of each kept segment",
        )

        check_parser = subparsers.add_parser(
            "check",
            parents=[logging_parent],
            help="Check the health of a video or segment",
        )
        check_parser.add_argument(
            "video",
            help="Filename in storage/inputs/ or storage/segments/, or full path",
        )
        check_parser.add_argument(
            "--timeout",
            type=int,
            default=PipelineConfig().health_timeout_seconds,
            help="FFmpeg verification timeout in seconds (default: 120)",
        )
        check_parser.add_argument(
            "--full",
            action="store_true",
            help="Force 100%% full decode (default: fast start/middle/end sampling if > 30s)",
        )

        inspect_parser = subparsers.add_parser(
            "inspect",
            parents=[logging_parent],
            help="Run the full pipeline (split + health + key feature extraction)",
        )
        self._add_segment_options(inspect_parser)
        inspect_parser.add_argument(
            "--json",
            action="store_true",
            dest="as_json",
            help="Print full result as JSON",
        )

        check_web_parser = subparsers.add_parser(
            "check-web",
            parents=[logging_parent],
            help="Evaluate the Web compatibility matrix (PASS/WARN/FAIL checks + score)",
        )
        self._add_segment_options(check_web_parser)
        check_web_parser.add_argument(
            "--lang",
            default=None,
            help="Target audio language to prefer (e.g. fra, eng)",
        )
        check_web_parser.add_argument(
            "--json",
            action="store_true",
            dest="as_json",
            help="Print compatibility matrix as JSON",
        )

        normalize_parser = subparsers.add_parser(
            "normalize",
            parents=[logging_parent],
            help="Normalize a video into a web-optimized MP4",
        )
        self._add_segment_options(normalize_parser, include_cleanup=False)
        normalize_parser.add_argument(
            "-o",
            "--output",
            default=None,
            help="Final MP4 path (default: storage/outputs/<filename>.mp4)",
        )
        normalize_parser.add_argument(
            "--lang",
            default=None,
            help="Audio language to keep as single track (e.g. fra, eng)",
        )
        normalize_parser.add_argument(
            "--device",
            choices=("cpu", "gpu", "auto"),
            default=PipelineConfig().processing_device,
            help="Video encoding device: cpu (libx264), gpu (NVENC/QSV/AMF), auto (default: cpu)",
        )
        normalize_parser.add_argument(
            "--gpu-encoder",
            choices=("auto", "h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox"),
            default=PipelineConfig().gpu_encoder,
            help="Forced GPU hardware encoder when --device gpu/auto (default: auto)",
        )
        normalize_parser.add_argument(
            "--split",
            action="store_true",
            help="Force splitting into segments even without --parts (default: direct stream 1x disk)",
        )
        normalize_parser.add_argument(
            "--preset",
            default=PipelineConfig().ffmpeg_preset,
            help="libx264 preset (default: veryfast)",
        )
        normalize_parser.add_argument(
            "--crf",
            type=int,
            default=PipelineConfig().video_crf,
            help="libx264 CRF quality 0..51 (default: 23)",
        )
        normalize_parser.add_argument(
            "--threads",
            type=int,
            default=PipelineConfig().ffmpeg_threads,
            help="Max FFmpeg threads (default: 2)",
        )
        normalize_parser.add_argument(
            "--keep-segments",
            action="store_true",
            help="Keep temporary segments in storage/segments/ after processing",
        )
        normalize_parser.add_argument(
            "--full-health-check",
            action="store_true",
            help="Force 100%% full health check before/after (default: fast sampling if > 30s)",
        )
        normalize_parser.add_argument(
            "--timeout",
            type=int,
            default=PipelineConfig().transcode_timeout_seconds,
            help="Max FFmpeg processing timeout in seconds (default: 7200)",
        )
        normalize_parser.add_argument(
            "--json",
            action="store_true",
            dest="as_json",
            help="Print normalization result as JSON",
        )

        return parser

    def _setup_logging(self, config: PipelineConfig) -> None:
        if self._configure_logging:
            LoggingConfigurator.configure(config)

    def _create_runner(self, config: PipelineConfig) -> CommandRunner:
        if self._custom_runner is not None:
            return self._custom_runner
        return SubprocessMediaRunner(
            ffmpeg_binary=config.ffmpeg_binary,
            ffprobe_binary=config.ffprobe_binary,
        )

    @staticmethod
    def _resolve_input_path(raw_input: str, config: PipelineConfig) -> Path:
        candidate = Path(raw_input)
        if candidate.is_file():
            return candidate
        for base_dir in (config.default_source_dir, config.default_segments_dir):
            resolved = base_dir / raw_input
            if resolved.is_file():
                return resolved
        return candidate

    @staticmethod
    def _parse_segment_config(args: argparse.Namespace) -> tuple[PipelineConfig, PartSelection | None]:
        env_defaults = PipelineConfig.from_env()
        config = PipelineConfig.from_env(
            segment_minutes=args.minutes,
            max_duration_seconds=args.max_duration,
            log_level=args.log_level,
            log_to_file=not args.no_log_file,
            preferred_audio_lang=getattr(args, "lang", None),
            processing_device=getattr(args, "device", env_defaults.processing_device),
            gpu_encoder=getattr(args, "gpu_encoder", env_defaults.gpu_encoder),
            ffmpeg_preset=getattr(args, "preset", env_defaults.ffmpeg_preset),
            video_crf=getattr(args, "crf", env_defaults.video_crf),
            ffmpeg_threads=getattr(args, "threads", env_defaults.ffmpeg_threads),
            health_check_mode="full" if getattr(args, "full_health_check", False) else "sample",
            transcode_timeout_seconds=getattr(args, "timeout", env_defaults.transcode_timeout_seconds),
        )
        part_selection = PartSelection.parse(args.parts) if args.parts is not None else None
        return config, part_selection

    @staticmethod
    def _print_health_report(label: str, report: HealthReport) -> None:
        status = "HEALTHY" if report.is_healthy else "UNHEALTHY"
        video_flag = "yes" if report.has_video_stream else "no"
        print(
            f"  [Health - {label}] {status} | video stream={video_flag} "
            f"| decode errors={report.decode_errors_count}"
        )
        for warning in report.warnings:
            print(f"    ! Warning: {warning}")
        for error in report.errors:
            print(f"    x Error: {error}")

    @staticmethod
    def _print_media_profile(profile: MediaProfile) -> None:
        c = profile.container
        v = profile.video
        faststart = "yes" if c.has_faststart is True else ("no" if c.has_faststart is False else "n/a")
        print(
            f"  [Container] {c.format_name} | duration={c.duration_seconds:.2f}s "
            f"| size={c.size_bytes} B | faststart={faststart} "
            f"| sensitive_metadata={'yes' if c.has_sensitive_metadata else 'no'}"
        )
        print(
            f"  [Video] {v.codec_name} {v.width}x{v.height} @ {v.fps:.2f}fps "
            f"({'VFR' if v.is_vfr else 'CFR'}) | {v.pix_fmt or '?'} ({v.bit_depth}-bit) "
            f"| rotation={v.rotation}° ({'portrait' if v.is_portrait else 'landscape'}) "
            f"| HDR={'yes' if v.is_hdr else 'no'} | alpha={'yes' if v.has_alpha else 'no'}"
        )
        if profile.is_muted:
            print("  [Audio] no track (muted video)")
        else:
            for audio in profile.audio_streams:
                lang = audio.language or "und"
                print(
                    f"  [Audio #{audio.index}] {audio.codec_name} | {audio.sample_rate or '?'}Hz "
                    f"| channels={audio.channels or '?'} | lang={lang} | default={audio.is_default}"
                )
        for sub in profile.subtitle_streams:
            lang = sub.language or "und"
            print(
                f"  [Subtitle #{sub.index}] {sub.codec_name} ({sub.category.value}) "
                f"| lang={lang} | default={sub.is_default}"
            )

    @staticmethod
    def _print_compatibility_matrix(report: CompatibilityMatrixReport) -> None:
        print(
            f"  [Web Compatibility] level={report.compatibility_level.value.upper()} "
            f"| score={report.score_percent:.1f}% "
            f"({report.passed_count}/{report.total_count} PASS, "
            f"{report.warn_count} WARN, {report.failed_count} FAIL)"
        )
        for check in report.checks:
            badge = check.status.value.upper()
            line = (
                f"    [{badge:<4}] ({check.category}) {check.label}: "
                f"actual={check.actual_value} | expected={check.expected_value}"
            )
            if check.reason:
                line += f" -> {check.reason}"
            print(line)

    @staticmethod
    def _print_normalization_plan(plan: NormalizationPlan) -> None:
        v_transforms = [t.value for t in plan.video_transforms] or ["none"]
        a_transforms = [t.value for t in plan.audio_transforms] or ["none"]
        print(
            f"  [Decision] action={plan.action.value.upper()} "
            f"| video={','.join(v_transforms)} | audio={','.join(a_transforms)} "
            f"| faststart={'yes' if plan.apply_faststart else 'no'}"
        )
        for reason in plan.reasons:
            print(f"    -> {reason}")

    @staticmethod
    def _serialize_inspection(
        result: InspectionResult,
        compatibility_reports: list[CompatibilityMatrixReport | None] | None = None,
        decision_plans: list[NormalizationPlan | None] | None = None,
    ) -> str:
        serialized_segments = []
        for idx, item in enumerate(result.segments):
            entry: dict[str, object] = {
                "index": item.segment.index,
                "path": str(item.segment.path),
                "duration_seconds": item.segment.duration_seconds,
                "is_temporary": item.segment.is_temporary,
                "health": asdict(item.health),
                "profile": asdict(item.profile) if item.profile is not None else None,
            }
            if compatibility_reports is not None:
                compat = compatibility_reports[idx]
                entry["compatibility"] = (
                    {
                        "level": compat.compatibility_level.value,
                        "score_percent": compat.score_percent,
                        "required_passed": compat.required_passed,
                        "passed_count": compat.passed_count,
                        "warn_count": compat.warn_count,
                        "failed_count": compat.failed_count,
                        "checks": [asdict(c) for c in compat.checks],
                    }
                    if compat is not None
                    else None
                )
            if decision_plans is not None:
                plan = decision_plans[idx]
                entry["decision"] = asdict(plan) if plan is not None else None
            serialized_segments.append(entry)

        payload = {
            "source_path": str(result.source_path),
            "segments": serialized_segments,
        }
        return json.dumps(payload, indent=2, ensure_ascii=False, default=str)

    def _handle_split(self, args: argparse.Namespace) -> int:
        try:
            config, part_selection = self._parse_segment_config(args)
        except ValueError as exc:
            print(f"Parameter error: {exc}", file=sys.stderr)
            return 1

        self._setup_logging(config)
        input_path = self._resolve_input_path(args.video, config)
        runner = self._create_runner(config)
        workspace = Workspace.for_video(config, input_path, job_id=args.job_id)
        source = SourceVideo(path=input_path, config=config, runner=runner)

        try:
            segments = source.split(workspace, parts=part_selection)
        except TranscodeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        print(f"Analyzed video: {source.path}")
        print(f"Kept parts: {len(segments)}")

        all_healthy = True
        for segment in segments:
            tag = "temporary" if segment.is_temporary else "direct source (unsplit)"
            print(
                f"  - Part {segment.index + 1} (index {segment.index}): "
                f"{segment.path} ({segment.duration_seconds:.2f}s) [{tag}]"
            )
            if args.check:
                report = segment.check_health()
                self._print_health_report(f"Part {segment.index + 1}", report)
                if not report.is_healthy:
                    all_healthy = False

        if args.cleanup:
            workspace.cleanup()
            print(f"Temporary segments cleaned up ({workspace.job_dir}).")
        elif any(seg.is_temporary for seg in segments):
            print(f"Segments directory: {workspace.job_dir}")

        return 0 if all_healthy else 1

    def _handle_check(self, args: argparse.Namespace) -> int:
        if args.timeout <= 0:
            print("Parameter error: timeout must be strictly positive", file=sys.stderr)
            return 1

        config = PipelineConfig(
            health_timeout_seconds=args.timeout,
            health_check_mode="full" if args.full else "sample",
            log_level=args.log_level,
            log_to_file=not args.no_log_file,
        )
        self._setup_logging(config)
        input_path = self._resolve_input_path(args.video, config)
        runner = self._create_runner(config)
        video = SourceVideo(path=input_path, config=config, runner=runner)

        report = video.check_health()
        print(f"Health check: {video.path}")
        self._print_health_report(video.path.name, report)
        return 0 if report.is_healthy else 1

    def _run_inspection_flow(
        self,
        args: argparse.Namespace,
        *,
        evaluate_web: bool,
    ) -> int:
        try:
            config, part_selection = self._parse_segment_config(args)
        except ValueError as exc:
            print(f"Parameter error: {exc}", file=sys.stderr)
            return 1

        self._setup_logging(config)
        input_path = self._resolve_input_path(args.video, config)
        runner = self._create_runner(config)
        pipeline = InspectionPipeline(config=config, runner=runner)

        try:
            result = pipeline.inspect(
                input_path=input_path,
                parts=part_selection,
                job_id=args.job_id,
                cleanup=args.cleanup,
            )
        except TranscodeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        compat_reports: list[CompatibilityMatrixReport | None] | None = None
        decision_plans: list[NormalizationPlan | None] | None = None
        if evaluate_web:
            compat_reports = []
            decision_plans = []
            for item in result.segments:
                compat = (
                    item.segment.evaluate_compatibility(profile=item.profile)
                    if item.health.is_healthy and item.profile is not None
                    else None
                )
                compat_reports.append(compat)
                decision_plans.append(
                    item.segment.plan_normalization(
                        health=item.health,
                        profile=item.profile,
                        matrix=compat,
                    )
                )

        if args.as_json:
            print(
                self._serialize_inspection(
                    result,
                    compatibility_reports=compat_reports,
                    decision_plans=decision_plans,
                )
            )
        else:
            title = "Web compatibility evaluation" if evaluate_web else "Full inspection"
            print(f"{title}: {result.source_path}")
            print(f"Analyzed segments: {len(result.segments)}")
            for idx, item in enumerate(result.segments):
                seg = item.segment
                print(
                    f"\n--- Part {seg.index + 1} (index {seg.index}): "
                    f"{seg.path} ({seg.duration_seconds:.2f}s) ---"
                )
                self._print_health_report(f"Part {seg.index + 1}", item.health)
                if item.profile is not None:
                    self._print_media_profile(item.profile)
                if compat_reports is not None and compat_reports[idx] is not None:
                    self._print_compatibility_matrix(compat_reports[idx])
                if decision_plans is not None and decision_plans[idx] is not None:
                    self._print_normalization_plan(decision_plans[idx])

        all_healthy = all(item.health.is_healthy for item in result.segments)
        return 0 if all_healthy else 1

    def _handle_inspect(self, args: argparse.Namespace) -> int:
        return self._run_inspection_flow(args, evaluate_web=False)

    def _handle_check_web(self, args: argparse.Namespace) -> int:
        return self._run_inspection_flow(args, evaluate_web=True)

    @staticmethod
    def _serialize_normalization(result: NormalizationResult) -> str:
        payload = {
            "source_path": str(result.source_path),
            "output_path": str(result.output_path),
            "action": result.action.value,
            "input_size_bytes": result.input_size_bytes,
            "output_size_bytes": result.output_size_bytes,
            "compression_ratio_percent": result.compression_ratio_percent,
            "elapsed_seconds": round(result.elapsed_seconds, 2),
            "plan": asdict(result.plan),
            "output_health": asdict(result.output_health),
            "output_compatibility": {
                "level": result.output_compatibility.compatibility_level.value,
                "score_percent": result.output_compatibility.score_percent,
                "required_passed": result.output_compatibility.required_passed,
                "passed_count": result.output_compatibility.passed_count,
                "warn_count": result.output_compatibility.warn_count,
                "failed_count": result.output_compatibility.failed_count,
            },
        }
        return json.dumps(payload, indent=2, ensure_ascii=False, default=str)

    def _handle_normalize(self, args: argparse.Namespace) -> int:
        try:
            config, part_selection = self._parse_segment_config(args)
        except ValueError as exc:
            print(f"Parameter error: {exc}", file=sys.stderr)
            return 1

        self._setup_logging(config)
        input_path = self._resolve_input_path(args.video, config)
        output_path = Path(args.output) if args.output is not None else None
        runner = self._create_runner(config)
        pipeline = NormalizationPipeline(config=config, runner=runner)

        try:
            result = pipeline.normalize(
                input_path=input_path,
                output_path=output_path,
                parts=part_selection,
                job_id=args.job_id,
                cleanup=not args.keep_segments,
                split=args.split,
            )
        except TranscodeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        if args.as_json:
            print(self._serialize_normalization(result))
        else:
            print(f"Normalization complete: {result.output_path}")
            print(f"  Source: {result.source_path}")
            print(f"  Applied decision: {result.action.value.upper()}")
            print(
                f"  Size: {result.input_size_bytes} -> {result.output_size_bytes} bytes "
                f"(saving {result.compression_ratio_percent:.1f}%)"
            )
            print(f"  Processing time: {result.elapsed_seconds:.2f}s")
            self._print_health_report("Output", result.output_health)
            print(
                f"  [Final compatibility] {result.output_compatibility.compatibility_level.value.upper()} "
                f"| score={result.output_compatibility.score_percent:.1f}%"
            )

        return 0


def main(argv: list[str] | None = None) -> int:
    try:
        return TranscodeCLI().run(argv)
    finally:
        LoggingConfigurator.reset()


if __name__ == "__main__":
    raise SystemExit(main())
