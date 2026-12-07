from __future__ import annotations

import argparse
from pathlib import Path
import sys

_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from transcodage import (  # noqa: E402
    CommandRunner,
    HealthReport,
    PartSelection,
    PipelineConfig,
    SourceVideo,
    SubprocessMediaRunner,
    TranscodeError,
    Workspace,
)


class TranscodeCLI:
    """Interface ligne de commande modulaire pour piloter les actions vidéo."""

    def __init__(self, runner: CommandRunner | None = None) -> None:
        self._custom_runner = runner

    def run(self, argv: list[str] | None = None) -> int:
        """Point d'entrée principal de la CLI."""
        parser = self._build_parser()
        args = parser.parse_args(argv)

        handlers = {
            "split": self._handle_split,
            "check": self._handle_check,
        }
        handler = handlers[args.command]
        return handler(args)

    def _build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog="main.py",
            description="Outil CLI de normalisation et d'analyse vidéo.",
        )
        subparsers = parser.add_subparsers(dest="command", required=True)

        split_parser = subparsers.add_parser(
            "split",
            help="Découper une vidéo en segments de X minutes",
        )
        split_parser.add_argument(
            "video",
            help="Nom du fichier dans storage/inputs/ ou chemin complet",
        )
        split_parser.add_argument(
            "--minutes",
            type=int,
            default=PipelineConfig().segment_minutes,
            help="Durée maximale d'un segment en minutes (défaut: 5)",
        )
        split_parser.add_argument(
            "--parts",
            default=None,
            help="Parties à conserver (1-indexé), ex: '[1:2]', '1:2', '2:', ':2', '2', '1,3'",
        )
        split_parser.add_argument(
            "--job-id",
            default=None,
            help="Nom personnalisé du dossier dans storage/segments/ (défaut: nom du fichier)",
        )
        split_parser.add_argument(
            "--check",
            action="store_true",
            help="Vérifier aussi la santé de chaque segment conservé",
        )
        split_parser.add_argument(
            "--cleanup",
            action="store_true",
            help="Supprimer les segments temporaires après exécution",
        )

        check_parser = subparsers.add_parser(
            "check",
            help="Vérifier la santé d'une vidéo ou d'un segment",
        )
        check_parser.add_argument(
            "video",
            help="Nom dans storage/inputs/ ou storage/segments/, ou chemin complet",
        )
        check_parser.add_argument(
            "--timeout",
            type=int,
            default=PipelineConfig().health_timeout_seconds,
            help="Timeout de vérification ffmpeg en secondes (défaut: 120)",
        )

        return parser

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
    def _print_health_report(label: str, report: HealthReport) -> None:
        status = "SAINE" if report.is_healthy else "NON SAINE"
        video_flag = "oui" if report.has_video_stream else "non"
        print(
            f"  [Santé - {label}] {status} | flux vidéo={video_flag} "
            f"| erreurs décodage={report.decode_errors_count}"
        )
        for warning in report.warnings:
            print(f"    ! Avertissement : {warning}")
        for error in report.errors:
            print(f"    x Erreur : {error}")

    def _handle_split(self, args: argparse.Namespace) -> int:
        try:
            config = PipelineConfig(segment_minutes=args.minutes)
            part_selection = PartSelection.parse(args.parts) if args.parts is not None else None
        except ValueError as exc:
            print(f"Erreur de paramètre : {exc}", file=sys.stderr)
            return 1

        input_path = self._resolve_input_path(args.video, config)
        runner = self._create_runner(config)
        workspace = Workspace.for_video(config, input_path, job_id=args.job_id)
        source = SourceVideo(path=input_path, config=config, runner=runner)

        try:
            segments = source.split(workspace, parts=part_selection)
        except TranscodeError as exc:
            print(f"Erreur : {exc}", file=sys.stderr)
            return 1

        print(f"Vidéo analysée : {source.path}")
        print(f"Parties conservées : {len(segments)}")

        all_healthy = True
        for segment in segments:
            tag = "temporaire" if segment.is_temporary else "source directe (non découpée)"
            print(
                f"  - Partie {segment.index + 1} (index {segment.index}) : "
                f"{segment.path} ({segment.duration_seconds:.2f}s) [{tag}]"
            )
            if args.check:
                report = segment.check_health()
                self._print_health_report(f"Partie {segment.index + 1}", report)
                if not report.is_healthy:
                    all_healthy = False

        if args.cleanup:
            workspace.cleanup()
            print(f"Segments temporaires nettoyés ({workspace.job_dir}).")
        elif any(seg.is_temporary for seg in segments):
            print(f"Dossier des segments : {workspace.job_dir}")

        return 0 if all_healthy else 1

    def _handle_check(self, args: argparse.Namespace) -> int:
        if args.timeout <= 0:
            print("Erreur de paramètre : timeout must be strictly positive", file=sys.stderr)
            return 1

        config = PipelineConfig(health_timeout_seconds=args.timeout)
        input_path = self._resolve_input_path(args.video, config)
        runner = self._create_runner(config)
        video = SourceVideo(path=input_path, config=config, runner=runner)

        report = video.check_health()
        print(f"Vérification : {video.path}")
        self._print_health_report(video.path.name, report)
        return 0 if report.is_healthy else 1


def main(argv: list[str] | None = None) -> int:
    return TranscodeCLI().run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
