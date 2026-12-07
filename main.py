from __future__ import annotations

import argparse
from pathlib import Path
import sys

_SRC_DIR = Path(__file__).resolve().parent / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from transcodage import (  # noqa: E402
    PartSelection,
    PipelineConfig,
    SourceVideo,
    SubprocessMediaRunner,
    TranscodeError,
    Workspace,
)


def _resolve_input_path(raw_input: str, config: PipelineConfig) -> Path:
    candidate = Path(raw_input)
    if candidate.is_file():
        return candidate
    in_default_dir = config.default_source_dir / raw_input
    if in_default_dir.is_file():
        return in_default_dir
    return candidate


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Découpe une vidéo en segments de X minutes (Sprint 1-2)."
    )
    parser.add_argument(
        "video",
        help="Nom du fichier dans storage/inputs/ ou chemin complet vers la vidéo",
    )
    parser.add_argument(
        "--minutes",
        type=int,
        default=PipelineConfig().segment_minutes,
        help="Durée maximale d'un segment en minutes (défaut: 5)",
    )
    parser.add_argument(
        "--parts",
        default=None,
        help="Parties à conserver (1-indexé), ex: '[1:2]', '1:2', '2:', ':2', '2', '1,3'",
    )
    parser.add_argument(
        "--job-id",
        default=None,
        help="Nom personnalisé du dossier dans storage/segments/ (défaut: nom du fichier)",
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Supprimer les segments temporaires juste après le découpage",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        config = PipelineConfig(segment_minutes=args.minutes)
        part_selection = PartSelection.parse(args.parts) if args.parts is not None else None
    except ValueError as exc:
        print(f"Erreur de paramètre : {exc}", file=sys.stderr)
        return 1

    input_path = _resolve_input_path(args.video, config)
    runner = SubprocessMediaRunner(
        ffmpeg_binary=config.ffmpeg_binary,
        ffprobe_binary=config.ffprobe_binary,
    )
    workspace = Workspace.for_video(config, input_path, job_id=args.job_id)
    source = SourceVideo(path=input_path, config=config, runner=runner)

    try:
        segments = source.split(workspace, parts=part_selection)
    except TranscodeError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1

    print(f"Vidéo analysée : {source.path}")
    print(f"Parties conservées : {len(segments)}")
    for segment in segments:
        tag = "temporaire" if segment.is_temporary else "source directe (non découpée)"
        print(
            f"  - Partie {segment.index + 1} (index {segment.index}) : "
            f"{segment.path} ({segment.duration_seconds:.2f}s) [{tag}]"
        )

    if args.cleanup:
        workspace.cleanup()
        print(f"Segments temporaires nettoyés ({workspace.job_dir}).")
    elif any(seg.is_temporary for seg in segments):
        print(f"Dossier des segments : {workspace.job_dir}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
