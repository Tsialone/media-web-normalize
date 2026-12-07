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
    PipelineConfig,
    SourceVideo,
    SubprocessMediaRunner,
    VideoSegment,
)


class FakeHealthRunner:
    """Faux CommandRunner en mémoire pour tester BaseVideo.check_health."""

    def __init__(
        self,
        probe_responses: dict[str, CommandResult] | None = None,
        ffmpeg_handler=None,
    ) -> None:
        self.probe_responses = probe_responses or {}
        self.ffmpeg_handler = ffmpeg_handler
        self.ffmpeg_calls: list[list[str]] = []

    def run_ffprobe(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del timeout_seconds
        target = args[-1]
        if target in self.probe_responses:
            return self.probe_responses[target]
        return CommandResult(returncode=1, stdout="", stderr="Invalid data found")

    def run_ffmpeg(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del timeout_seconds
        arg_list = list(args)
        self.ffmpeg_calls.append(arg_list)
        if self.ffmpeg_handler is not None:
            return self.ffmpeg_handler(arg_list)
        return CommandResult(returncode=0, stdout="", stderr="")


def _probe_payload(
    format_name: str,
    duration: float | None,
    streams: list[dict],
    start_time: float | None = 0.0,
) -> str:
    fmt: dict[str, object] = {"format_name": format_name}
    if duration is not None:
        fmt["duration"] = str(duration)
    if start_time is not None:
        fmt["start_time"] = str(start_time)
    return json.dumps({"format": fmt, "streams": streams})


class BaseVideoHealthUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)
        self.config = PipelineConfig(max_duration_seconds=300, max_file_size_mb=50)

    def _dummy_file(self, name: str, content: bytes = b"media") -> Path:
        path = self.root / name
        path.write_bytes(content)
        return path

    def test_healthy_source_and_segment_with_and_without_audio(self) -> None:
        with_audio = self._dummy_file("with_audio.mp4")
        muted = self._dummy_file("muted.mp4")

        runner = FakeHealthRunner(
            probe_responses={
                str(with_audio): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "mp4",
                        20.0,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "h264",
                                "width": 1280,
                                "height": 720,
                                "duration": "20.0",
                                "disposition": {"attached_pic": 0},
                            },
                            {"index": 1, "codec_type": "audio", "codec_name": "aac"},
                        ],
                    ),
                    stderr="",
                ),
                str(muted): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "mp4",
                        15.0,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "h264",
                                "width": 640,
                                "height": 360,
                                "duration": "15.0",
                            }
                        ],
                    ),
                    stderr="",
                ),
            }
        )

        source_report = SourceVideo(with_audio, self.config, runner).check_health()
        self.assertTrue(source_report.is_healthy)
        self.assertTrue(source_report.has_video_stream)
        self.assertEqual(source_report.decode_errors_count, 0)
        self.assertEqual(source_report.errors, ())

        segment_report = VideoSegment(
            path=muted,
            config=self.config,
            runner=runner,
            index=0,
            duration_seconds=15.0,
            is_temporary=True,
        ).check_health()
        self.assertTrue(segment_report.is_healthy)
        self.assertTrue(segment_report.has_video_stream)
        self.assertEqual(segment_report.decode_errors_count, 0)
        self.assertIn("-xerror", runner.ffmpeg_calls[0])

    def test_rejects_audio_only_static_image_and_attached_pic_only(self) -> None:
        audio_only = self._dummy_file("audio.mp3")
        static_png = self._dummy_file("image.png")
        cover_only = self._dummy_file("cover.mp3")

        runner = FakeHealthRunner(
            probe_responses={
                str(audio_only): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "mp3",
                        10.0,
                        streams=[{"index": 0, "codec_type": "audio", "codec_name": "mp3"}],
                    ),
                    stderr="",
                ),
                str(static_png): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "png_pipe",
                        0.04,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "png",
                                "width": 800,
                                "height": 600,
                            }
                        ],
                    ),
                    stderr="",
                ),
                str(cover_only): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "mp3",
                        12.0,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "mjpeg",
                                "width": 500,
                                "height": 500,
                                "disposition": {"attached_pic": 1},
                            },
                            {"index": 1, "codec_type": "audio", "codec_name": "mp3"},
                        ],
                    ),
                    stderr="",
                ),
            }
        )

        for bad_path in (audio_only, static_png, cover_only):
            report = SourceVideo(bad_path, self.config, runner).check_health()
            self.assertFalse(report.is_healthy)
            self.assertFalse(report.has_video_stream)
            self.assertGreater(len(report.errors), 0)

        self.assertEqual(len(runner.ffmpeg_calls), 0)

    def test_reports_decode_errors_and_timestamp_warnings(self) -> None:
        corrupted = self._dummy_file("corrupt.mp4")
        offset_ok = self._dummy_file("offset.mp4")

        def corrupt_ffmpeg(args: list[str]) -> CommandResult:
            target = args[args.index("-i") + 1]
            if target == str(corrupted):
                return CommandResult(
                    returncode=1,
                    stdout="",
                    stderr="[h264 @ 0x1] Invalid NAL unit size\n[h264 @ 0x1] error while decoding MB",
                )
            return CommandResult(returncode=0, stdout="", stderr="")

        runner = FakeHealthRunner(
            probe_responses={
                str(corrupted): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "mp4",
                        10.0,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "h264",
                                "width": 1280,
                                "height": 720,
                                "duration": "10.0",
                            }
                        ],
                    ),
                    stderr="",
                ),
                str(offset_ok): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "mp4",
                        10.0,
                        start_time=25.0,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "h264",
                                "width": 1280,
                                "height": 720,
                                "duration": "10.0",
                            }
                        ],
                    ),
                    stderr="",
                ),
            },
            ffmpeg_handler=corrupt_ffmpeg,
        )

        bad_report = SourceVideo(corrupted, self.config, runner).check_health()
        self.assertFalse(bad_report.is_healthy)
        self.assertTrue(bad_report.has_video_stream)
        self.assertEqual(bad_report.decode_errors_count, 2)
        self.assertTrue(any("Invalid NAL unit" in err for err in bad_report.errors))

        warn_report = SourceVideo(offset_ok, self.config, runner).check_health()
        self.assertTrue(warn_report.is_healthy)
        self.assertGreater(len(warn_report.warnings), 0)

    def test_timeout_during_decode_returns_unhealthy_report(self) -> None:
        video_path = self._dummy_file("slow.mp4")

        def timeout_ffmpeg(args: list[str]) -> CommandResult:
            del args
            raise CommandTimeoutError("ffmpeg timed out after 120s")

        runner = FakeHealthRunner(
            probe_responses={
                str(video_path): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "mp4",
                        10.0,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "h264",
                                "width": 640,
                                "height": 360,
                            }
                        ],
                    ),
                    stderr="",
                )
            },
            ffmpeg_handler=timeout_ffmpeg,
        )

        report = SourceVideo(video_path, self.config, runner).check_health()
        self.assertFalse(report.is_healthy)
        self.assertTrue(report.has_video_stream)
        self.assertEqual(report.decode_errors_count, 1)

    def test_long_video_uses_three_point_sample_unless_full_decode_requested(self) -> None:
        long_video = self._dummy_file("movie_90min.mkv")
        config = PipelineConfig(max_duration_seconds=7200, max_file_size_mb=50)
        runner = FakeHealthRunner(
            probe_responses={
                str(long_video): CommandResult(
                    returncode=0,
                    stdout=_probe_payload(
                        "matroska,webm",
                        5400.0,
                        streams=[
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "hevc",
                                "width": 1920,
                                "height": 1080,
                                "duration": "5400.0",
                            }
                        ],
                    ),
                    stderr="",
                )
            }
        )

        video = SourceVideo(long_video, config, runner)
        sample_report = video.check_health()
        self.assertTrue(sample_report.is_healthy)
        self.assertEqual(len(runner.ffmpeg_calls), 3)
        seek_values = [call[call.index("-ss") + 1] for call in runner.ffmpeg_calls]
        self.assertEqual(seek_values, ["0.00", "2698.50", "5396.00"])

        runner.ffmpeg_calls.clear()
        full_report = video.check_health(full_decode=True)
        self.assertTrue(full_report.is_healthy)
        self.assertEqual(len(runner.ffmpeg_calls), 1)
        self.assertNotIn("-ss", runner.ffmpeg_calls[0])


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg and ffprobe are required for integration tests",
)
class BaseVideoHealthIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)
        self.config = PipelineConfig(max_duration_seconds=300, max_file_size_mb=50)
        self.runner = SubprocessMediaRunner(
            ffmpeg_binary=self.config.ffmpeg_binary,
            ffprobe_binary=self.config.ffprobe_binary,
        )

    def _run_ok(self, args: list[str]) -> None:
        result = self.runner.run_ffmpeg(args, timeout_seconds=30)
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_integration_healthy_with_and_without_audio(self) -> None:
        with_audio = self.root / "healthy_audio.mp4"
        muted = self.root / "healthy_muted.mp4"

        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=160x120:rate=15",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(with_audio),
            ]
        )
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=160x120:rate=15",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(muted),
            ]
        )

        report_audio = SourceVideo(with_audio, self.config, self.runner).check_health()
        report_muted = VideoSegment(
            path=muted,
            config=self.config,
            runner=self.runner,
            index=0,
            duration_seconds=2.0,
            is_temporary=False,
        ).check_health()

        self.assertTrue(report_audio.is_healthy, msg=report_audio.errors)
        self.assertTrue(report_muted.is_healthy, msg=report_muted.errors)

    def test_integration_fake_video_audio_only_static_image_and_truncated(self) -> None:
        fake_mp4 = self.root / "fake.mp4"
        fake_mp4.write_text("<html>not a video</html>", encoding="utf-8")

        audio_only = self.root / "only_audio.m4a"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2",
                "-c:a",
                "aac",
                str(audio_only),
            ]
        )

        static_img = self.root / "still_renamed.mp4"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:size=160x120:d=1",
                "-frames:v",
                "1",
                "-f",
                "image2",
                "-c:v",
                "png",
                str(static_img),
            ]
        )

        valid_mp4 = self.root / "valid_to_truncate.mp4"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=4:size=320x240:rate=25",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(valid_mp4),
            ]
        )
        truncated_mp4 = self.root / "truncated.mp4"
        raw_bytes = valid_mp4.read_bytes()
        truncated_mp4.write_bytes(raw_bytes[: max(256, len(raw_bytes) // 3)])

        for bad_file in (fake_mp4, audio_only, static_img, truncated_mp4):
            report = SourceVideo(bad_file, self.config, self.runner).check_health()
            self.assertFalse(report.is_healthy, msg=f"Expected unhealthy for {bad_file.name}")
            self.assertGreater(len(report.errors), 0)


if __name__ == "__main__":
    unittest.main()
