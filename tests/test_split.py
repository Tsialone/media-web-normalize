from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from transcodage import (  # noqa: E402
    CommandResult,
    CommandTimeoutError,
    InvalidMediaError,
    MediaSplitError,
    PartSelection,
    PipelineConfig,
    ResourceLimitError,
    SourceVideo,
    SubprocessMediaRunner,
    Workspace,
)


class FakeMediaRunner:
    """Faux CommandRunner en mémoire pour tester SourceVideo.split de façon isolée."""

    def __init__(
        self,
        probe_responses: dict[str, CommandResult] | None = None,
        ffmpeg_handler=None,
    ) -> None:
        self.probe_responses = probe_responses or {}
        self.ffmpeg_handler = ffmpeg_handler
        self.ffprobe_calls: list[list[str]] = []
        self.ffmpeg_calls: list[list[str]] = []

    def run_ffprobe(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del timeout_seconds
        arg_list = list(args)
        self.ffprobe_calls.append(arg_list)
        target = arg_list[-1]
        if target in self.probe_responses:
            return self.probe_responses[target]
        return CommandResult(returncode=1, stdout="", stderr="not mocked")

    def run_ffmpeg(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        arg_list = list(args)
        self.ffmpeg_calls.append(arg_list)
        if self.ffmpeg_handler is not None:
            return self.ffmpeg_handler(arg_list, timeout_seconds)
        return CommandResult(returncode=0, stdout="", stderr="")


def _make_probe_json(
    format_name: str,
    duration: float,
    streams: list[dict] | None = None,
) -> str:
    default_streams = [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "disposition": {"attached_pic": 0}},
        {"index": 1, "codec_type": "audio", "codec_name": "aac"},
    ]
    return json.dumps(
        {
            "format": {"format_name": format_name, "duration": str(duration)},
            "streams": streams if streams is not None else default_streams,
        }
    )


class SourceVideoSplitUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)
        self.config = PipelineConfig(
            segment_minutes=1,
            max_file_size_mb=10,
            max_duration_seconds=300,
            default_segments_dir=self.root / "segments",
        )

    def _create_dummy_file(self, name: str, size_bytes: int = 1024) -> Path:
        path = self.root / name
        path.write_bytes(b"x" * size_bytes)
        return path

    def test_split_rejects_missing_empty_or_oversized_file(self) -> None:
        runner = FakeMediaRunner()
        missing = SourceVideo(self.root / "missing.mp4", self.config, runner)
        with self.assertRaises(InvalidMediaError):
            missing.split(Workspace.for_segments(self.config, job_id="missing"))

        empty_path = self._create_dummy_file("empty.mp4", size_bytes=0)
        empty = SourceVideo(empty_path, self.config, runner)
        with self.assertRaises(InvalidMediaError):
            empty.split(Workspace.for_segments(self.config, job_id="empty"))

        tiny_limit_config = PipelineConfig(
            segment_minutes=1,
            max_file_size_mb=1,
            default_segments_dir=self.root / "segments",
        )
        big_path = self._create_dummy_file("big.mp4", size_bytes=(1024 * 1024) + 1)
        big = SourceVideo(big_path, tiny_limit_config, runner)
        with self.assertRaises(ResourceLimitError):
            big.split(Workspace.for_segments(tiny_limit_config, job_id="big"))

    def test_split_rejects_attached_pic_only_and_excessive_duration(self) -> None:
        cover_only_path = self._create_dummy_file("audio_with_cover.mp3")
        long_path = self._create_dummy_file("too_long.mp4")

        runner = FakeMediaRunner(
            probe_responses={
                str(cover_only_path): CommandResult(
                    returncode=0,
                    stdout=_make_probe_json(
                        "mp3",
                        15.0,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "mjpeg",
                                "disposition": {"attached_pic": 1},
                            },
                            {"index": 1, "codec_type": "audio", "codec_name": "mp3"},
                        ],
                    ),
                    stderr="",
                ),
                str(long_path): CommandResult(
                    returncode=0,
                    stdout=_make_probe_json("mp4", 400.0),
                    stderr="",
                ),
            }
        )

        with self.assertRaises(InvalidMediaError):
            SourceVideo(cover_only_path, self.config, runner).split(
                Workspace.for_segments(self.config, job_id="cover")
            )

        with self.assertRaises(ResourceLimitError):
            SourceVideo(long_path, self.config, runner).split(
                Workspace.for_segments(self.config, job_id="long")
            )

    def test_split_short_video_returns_single_non_temporary_segment(self) -> None:
        source_path = self._create_dummy_file("short.mp4")
        runner = FakeMediaRunner(
            probe_responses={
                str(source_path): CommandResult(
                    returncode=0,
                    stdout=_make_probe_json("mov,mp4,m4a,3gp,3g2,mj2", 45.0),
                    stderr="",
                )
            }
        )
        workspace = Workspace.for_segments(self.config, job_id="short")

        segments = SourceVideo(source_path, self.config, runner).split(workspace)

        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].index, 0)
        self.assertEqual(segments[0].path, source_path)
        self.assertAlmostEqual(segments[0].duration_seconds, 45.0)
        self.assertFalse(segments[0].is_temporary)
        self.assertEqual(segments[0].parent_path, source_path)
        self.assertEqual(len(runner.ffmpeg_calls), 0)
        self.assertFalse(workspace.job_dir.exists())

    def test_split_long_video_maps_safely_and_returns_ordered_segments(self) -> None:
        source_path = self._create_dummy_file("long.mp4")
        workspace = Workspace.for_segments(self.config, job_id="long-split")

        streams = [
            {"index": 0, "codec_type": "video", "codec_name": "h264", "disposition": {"attached_pic": 0}},
            {"index": 1, "codec_type": "audio", "codec_name": "aac"},
            {"index": 2, "codec_type": "data", "codec_name": "bin_data"},
            {"index": 3, "codec_type": "subtitle", "codec_name": "subrip"},
            {"index": 4, "codec_type": "subtitle", "codec_name": "mov_text"},
            {"index": 5, "codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
        ]

        probe_responses: dict[str, CommandResult] = {
            str(source_path): CommandResult(
                returncode=0,
                stdout=_make_probe_json("mov,mp4,m4a,3gp,3g2,mj2", 130.0, streams=streams),
                stderr="",
            )
        }

        def fake_ffmpeg(args: list[str], timeout_seconds: int | None) -> CommandResult:
            self.assertEqual(timeout_seconds, self.config.split_timeout_seconds)
            self.assertIn("-c", args)
            self.assertIn("copy", args)
            self.assertIn("-f", args)
            self.assertIn("segment", args)
            self.assertIn("-reset_timestamps", args)

            # Vérifie que les flux parasites (data=2, subrip=3, attached_pic=5) sont exclus
            map_pairs = [
                args[idx + 1] for idx, token in enumerate(args) if token == "-map"
            ]
            self.assertEqual(map_pairs, ["0:0", "0:1", "0:4"])

            seg0 = workspace.path_for("segment_0000.mp4")
            seg1 = workspace.path_for("segment_0001.mp4")
            seg2 = workspace.path_for("segment_0002.mp4")
            for seg_path, dur in ((seg0, 60.0), (seg1, 60.0), (seg2, 10.0)):
                seg_path.write_bytes(b"segment-data")
                probe_responses[str(seg_path)] = CommandResult(
                    returncode=0,
                    stdout=_make_probe_json("mp4", dur),
                    stderr="",
                )
            return CommandResult(returncode=0, stdout="", stderr="")

        runner = FakeMediaRunner(probe_responses=probe_responses, ffmpeg_handler=fake_ffmpeg)
        segments = SourceVideo(source_path, self.config, runner).split(workspace)

        self.assertEqual([seg.index for seg in segments], [0, 1, 2])
        self.assertTrue(all(seg.is_temporary for seg in segments))
        self.assertTrue(all(seg.parent_path == source_path for seg in segments))
        self.assertAlmostEqual(sum(seg.duration_seconds for seg in segments), 130.0)

    def test_split_rejects_non_copy_segmentable_gif_when_longer_than_threshold(self) -> None:
        gif_path = self._create_dummy_file("anim.gif")
        runner = FakeMediaRunner(
            probe_responses={
                str(gif_path): CommandResult(
                    returncode=0,
                    stdout=_make_probe_json(
                        "gif",
                        90.0,
                        streams=[{"index": 0, "codec_type": "video", "codec_name": "gif"}],
                    ),
                    stderr="",
                )
            }
        )
        workspace = Workspace.for_segments(self.config, job_id="gif-fail")

        with self.assertRaises(MediaSplitError):
            SourceVideo(gif_path, self.config, runner).split(workspace)
        self.assertEqual(len(runner.ffmpeg_calls), 0)

    def test_split_cleans_partial_files_on_failure_and_workspace_cleans_on_timeout(self) -> None:
        source_path = self._create_dummy_file("broken.mp4")
        probe_responses = {
            str(source_path): CommandResult(
                returncode=0,
                stdout=_make_probe_json("mp4", 120.0),
                stderr="",
            )
        }

        def failing_ffmpeg(args: list[str], timeout_seconds: int | None) -> CommandResult:
            del args, timeout_seconds
            workspace.path_for("segment_0000.mp4").write_bytes(b"partial")
            return CommandResult(returncode=1, stdout="", stderr="muxer error")

        workspace = Workspace.for_segments(self.config, job_id="fail-job")
        runner = FakeMediaRunner(probe_responses=probe_responses, ffmpeg_handler=failing_ffmpeg)

        with self.assertRaises(MediaSplitError):
            SourceVideo(source_path, self.config, runner).split(workspace)
        self.assertFalse(workspace.path_for("segment_0000.mp4").exists())
        workspace.cleanup()
        self.assertFalse(workspace.job_dir.exists())

        def timeout_ffmpeg(args: list[str], timeout_seconds: int | None) -> CommandResult:
            del args, timeout_seconds
            raise CommandTimeoutError("ffmpeg timed out")

        timeout_runner = FakeMediaRunner(
            probe_responses=probe_responses,
            ffmpeg_handler=timeout_ffmpeg,
        )
        with self.assertRaises(CommandTimeoutError):
            with Workspace.for_segments(self.config, job_id="timeout-job") as ctx_ws:
                SourceVideo(source_path, self.config, timeout_runner).split(ctx_ws)
        self.assertFalse((self.config.default_segments_dir / "timeout-job").exists())

    def test_workspace_for_video_uses_sanitized_filename(self) -> None:
        ws = Workspace.for_video(self.config, Path("Ma Super Vidéo (1).mp4"))
        self.assertEqual(ws.job_id, "Ma_Super_Vid_o_1")
        self.assertEqual(ws.job_dir, self.config.default_segments_dir / "Ma_Super_Vid_o_1")

    def test_part_selection_parsing_and_filtering_on_split(self) -> None:
        self.assertEqual(PartSelection.parse("[1:2]").select_indices(4), [0, 1])
        self.assertEqual(PartSelection.parse("2:").select_indices(4), [1, 2, 3])
        self.assertEqual(PartSelection.parse(":2").select_indices(4), [0, 1])
        self.assertEqual(PartSelection.parse("1,3").select_indices(4), [0, 2])
        with self.assertRaises(ValueError):
            PartSelection.parse("0:2")
        with self.assertRaises(ValueError):
            PartSelection.parse("3:1")

        source_path = self._create_dummy_file("film_demo.mp4")
        workspace = Workspace.for_video(self.config, source_path)
        probe_responses: dict[str, CommandResult] = {
            str(source_path): CommandResult(
                returncode=0,
                stdout=_make_probe_json("mp4", 190.0),
                stderr="",
            )
        }

        def fake_ffmpeg(args: list[str], timeout_seconds: int | None) -> CommandResult:
            del args, timeout_seconds
            for idx, dur in ((0, 60.0), (1, 60.0), (2, 60.0), (3, 10.0)):
                seg_path = workspace.path_for(f"segment_{idx:04d}.mp4")
                seg_path.write_bytes(b"ok")
                probe_responses[str(seg_path)] = CommandResult(
                    returncode=0,
                    stdout=_make_probe_json("mp4", dur),
                    stderr="",
                )
            return CommandResult(returncode=0, stdout="", stderr="")

        runner = FakeMediaRunner(probe_responses=probe_responses, ffmpeg_handler=fake_ffmpeg)
        kept = SourceVideo(source_path, self.config, runner).split(
            workspace,
            parts=PartSelection.parse("[1:2]"),
        )

        self.assertEqual([seg.index for seg in kept], [0, 1])
        self.assertTrue(workspace.path_for("segment_0000.mp4").exists())
        self.assertTrue(workspace.path_for("segment_0001.mp4").exists())
        self.assertFalse(workspace.path_for("segment_0002.mp4").exists())
        self.assertFalse(workspace.path_for("segment_0003.mp4").exists())

        with self.assertRaises(MediaSplitError):
            SourceVideo(source_path, self.config, runner).split(
                workspace,
                parts=PartSelection.parse("10:12"),
            )


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg and ffprobe are required for integration tests",
)
class SourceVideoSplitIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)
        self.config = PipelineConfig(
            segment_minutes=1,
            max_file_size_mb=50,
            max_duration_seconds=300,
            default_segments_dir=self.root / "segments",
        )
        self.runner = SubprocessMediaRunner(
            ffmpeg_binary=self.config.ffmpeg_binary,
            ffprobe_binary=self.config.ffprobe_binary,
        )

    def _generate_synthetic_mp4(self, filename: str, duration_seconds: int) -> Path:
        output_path = self.root / filename
        result = self.runner.run_ffmpeg(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"testsrc=duration={duration_seconds}:size=160x120:rate=10",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={duration_seconds}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-g",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                str(output_path),
            ],
            timeout_seconds=30,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return output_path

    def test_integration_short_video_no_split(self) -> None:
        video_path = self._generate_synthetic_mp4("short_real.mp4", duration_seconds=3)
        with Workspace.for_segments(self.config, job_id="int-short") as workspace:
            segments = SourceVideo(video_path, self.config, self.runner).split(workspace)
            self.assertEqual(len(segments), 1)
            self.assertFalse(segments[0].is_temporary)
            self.assertEqual(segments[0].path, video_path)
            self.assertGreater(segments[0].duration_seconds, 2.5)

    def test_integration_long_video_splits_into_segments_and_cleans_up(self) -> None:
        video_path = self._generate_synthetic_mp4("long_real.mp4", duration_seconds=65)
        workspace = Workspace.for_segments(self.config, job_id="int-long")
        try:
            segments = SourceVideo(video_path, self.config, self.runner).split(workspace)
            self.assertGreaterEqual(len(segments), 2)
            self.assertEqual([seg.index for seg in segments], list(range(len(segments))))
            for segment in segments:
                self.assertTrue(segment.is_temporary)
                self.assertTrue(segment.exists)
                self.assertGreater(segment.size_bytes, 0)
                self.assertEqual(segment.parent_path, video_path)
            total_duration = sum(seg.duration_seconds for seg in segments)
            self.assertAlmostEqual(total_duration, 65.0, delta=3.0)
        finally:
            workspace.cleanup()
        self.assertFalse(workspace.job_dir.exists())

    def test_integration_corrupted_file_raises_invalid_media(self) -> None:
        fake_mp4 = self.root / "corrupted.mp4"
        fake_mp4.write_text("<html>not a video</html>", encoding="utf-8")
        with Workspace.for_segments(self.config, job_id="int-bad") as workspace:
            with self.assertRaises(InvalidMediaError):
                SourceVideo(fake_mp4, self.config, self.runner).split(workspace)


if __name__ == "__main__":
    unittest.main()
