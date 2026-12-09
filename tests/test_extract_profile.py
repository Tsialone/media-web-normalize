from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from transcodage import (  # noqa: E402
    CommandResult,
    PipelineConfig,
    SourceVideo,
    SubprocessMediaRunner,
    SubtitleCategory,
    VideoSegment,
)


class FakeExtractRunner:
    """Faux CommandRunner en mémoire pour tester BaseVideo.extract_profile."""

    def __init__(self, probe_responses: dict[str, CommandResult]) -> None:
        self.probe_responses = probe_responses

    def run_ffprobe(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del timeout_seconds
        target = args[-1]
        if target in self.probe_responses:
            return self.probe_responses[target]
        return CommandResult(returncode=1, stdout="", stderr="not mocked")

    def run_ffmpeg(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del args, timeout_seconds
        return CommandResult(returncode=0, stdout="", stderr="")


def _mp4_box(box_type: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), box_type) + payload


class BaseVideoExtractProfileUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)
        self.config = PipelineConfig(max_duration_seconds=3600, max_file_size_mb=500)

    def test_standard_mp4_h264_aac_and_faststart_detection(self) -> None:
        fast_mp4 = self.root / "fast.mp4"
        fast_mp4.write_bytes(_mp4_box(b"ftyp", b"isom") + _mp4_box(b"moov", b"head") + _mp4_box(b"mdat", b"data"))

        slow_mp4 = self.root / "slow.mp4"
        slow_mp4.write_bytes(_mp4_box(b"ftyp", b"isom") + _mp4_box(b"mdat", b"data") + _mp4_box(b"moov", b"tail"))

        payload = json.dumps(
            {
                "format": {
                    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
                    "duration": "120.5",
                    "size": "15000000",
                    "bit_rate": "995850",
                },
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "h264",
                        "profile": "High",
                        "level": 41,
                        "width": 1920,
                        "height": 1080,
                        "pix_fmt": "yuv420p",
                        "sample_aspect_ratio": "1:1",
                        "display_aspect_ratio": "16:9",
                        "r_frame_rate": "30/1",
                        "avg_frame_rate": "30/1",
                        "color_space": "bt709",
                        "color_transfer": "bt709",
                        "color_primaries": "bt709",
                        "color_range": "tv",
                        "bit_rate": "850000",
                    },
                    {
                        "index": 1,
                        "codec_type": "audio",
                        "codec_name": "aac",
                        "sample_rate": "48000",
                        "channels": 2,
                        "channel_layout": "stereo",
                        "bit_rate": "128000",
                        "tags": {"language": "fra"},
                        "disposition": {"default": 1},
                    },
                ],
            }
        )

        runner = FakeExtractRunner(
            {
                str(fast_mp4): CommandResult(returncode=0, stdout=payload, stderr=""),
                str(slow_mp4): CommandResult(returncode=0, stdout=payload, stderr=""),
            }
        )

        fast_profile = SourceVideo(fast_mp4, self.config, runner).extract_profile()
        slow_profile = VideoSegment(
            path=slow_mp4,
            config=self.config,
            runner=runner,
            index=0,
            duration_seconds=120.5,
            is_temporary=True,
        ).extract_profile()

        self.assertTrue(fast_profile.container.has_faststart)
        self.assertFalse(slow_profile.container.has_faststart)
        self.assertEqual(fast_profile.video.codec_name, "h264")
        self.assertEqual(fast_profile.video.profile, "High")
        self.assertEqual(fast_profile.video.level, 41)
        self.assertEqual(fast_profile.video.bit_depth, 8)
        self.assertFalse(fast_profile.video.is_vfr)
        self.assertFalse(fast_profile.video.is_hdr)
        self.assertFalse(fast_profile.video.is_portrait)
        self.assertFalse(fast_profile.is_muted)
        self.assertEqual(fast_profile.audio_streams[0].language, "fra")
        self.assertTrue(fast_profile.audio_streams[0].is_default)

    def test_mobile_portrait_rotated_hdr_10bit_and_sensitive_metadata(self) -> None:
        iphone_mov = self.root / "iphone.mov"
        iphone_mov.write_bytes(_mp4_box(b"ftyp", b"qt  ") + _mp4_box(b"mdat", b"video"))

        sdr_10bit = self.root / "sdr10.mp4"
        sdr_10bit.write_bytes(_mp4_box(b"ftyp", b"isom") + _mp4_box(b"moov", b"m"))

        hdr_payload = json.dumps(
            {
                "format": {
                    "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
                    "duration": "18.2",
                    "size": "42000000",
                    "tags": {
                        "com.apple.quicktime.location.ISO6709": "+48.8566+002.3522/",
                        "com.apple.quicktime.model": "iPhone 15 Pro",
                    },
                },
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "hevc",
                        "profile": "Main 10",
                        "width": 3840,
                        "height": 2160,
                        "pix_fmt": "yuv420p10le",
                        "r_frame_rate": "30000/1001",
                        "avg_frame_rate": "30000/1001",
                        "color_space": "bt2020nc",
                        "color_transfer": "arib-std-b67",
                        "color_primaries": "bt2020",
                        "color_range": "tv",
                        "side_data_list": [
                            {"side_data_type": "Display Matrix", "rotation": -90},
                            {"side_data_type": "DOVI configuration record"},
                        ],
                    },
                    {"index": 1, "codec_type": "data", "codec_name": "bin_data"},
                ],
            }
        )

        sdr_10bit_payload = json.dumps(
            {
                "format": {"format_name": "mp4", "duration": "10.0", "size": "1000"},
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "hevc",
                        "profile": "Main 10",
                        "width": 1920,
                        "height": 1080,
                        "pix_fmt": "yuv420p10le",
                        "r_frame_rate": "25/1",
                        "avg_frame_rate": "25/1",
                        "color_space": "bt709",
                        "color_transfer": "bt709",
                        "color_primaries": "bt709",
                    }
                ],
            }
        )

        runner = FakeExtractRunner(
            {
                str(iphone_mov): CommandResult(returncode=0, stdout=hdr_payload, stderr=""),
                str(sdr_10bit): CommandResult(returncode=0, stdout=sdr_10bit_payload, stderr=""),
            }
        )

        hdr_profile = SourceVideo(iphone_mov, self.config, runner).extract_profile()
        self.assertTrue(hdr_profile.container.has_sensitive_metadata)
        self.assertEqual(hdr_profile.container.extra_stream_types, ("data",))
        self.assertEqual(hdr_profile.video.rotation, 270)
        self.assertTrue(hdr_profile.video.is_portrait)
        self.assertEqual(hdr_profile.video.bit_depth, 10)
        self.assertTrue(hdr_profile.video.is_hdr)
        self.assertAlmostEqual(hdr_profile.video.fps, 29.97, places=2)
        self.assertFalse(hdr_profile.video.is_vfr)

        sdr10_profile = SourceVideo(sdr_10bit, self.config, runner).extract_profile()
        self.assertEqual(sdr10_profile.video.bit_depth, 10)
        self.assertFalse(sdr10_profile.video.is_hdr)

    def test_muted_vfr_alpha_and_multi_audio_subtitles(self) -> None:
        vfr_muted = self.root / "vfr_alpha.webm"
        vfr_muted.write_bytes(b"webm-data")

        multi_mkv = self.root / "multi.mkv"
        multi_mkv.write_bytes(b"mkv-data")

        vfr_payload = json.dumps(
            {
                "format": {"format_name": "matroska,webm", "duration": "8.0", "size": "500000"},
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "vp9",
                        "width": 1280,
                        "height": 720,
                        "pix_fmt": "yuva420p",
                        "r_frame_rate": "1000/1",
                        "avg_frame_rate": "24/1",
                    }
                ],
            }
        )

        multi_payload = json.dumps(
            {
                "format": {"format_name": "matroska,webm", "duration": "120.0", "size": "5000000"},
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "mjpeg",
                        "width": 500,
                        "height": 500,
                        "disposition": {"attached_pic": 1},
                    },
                    {
                        "index": 1,
                        "codec_type": "video",
                        "codec_name": "h264",
                        "width": 1920,
                        "height": 1080,
                        "pix_fmt": "yuv420p",
                        "r_frame_rate": "24/1",
                        "avg_frame_rate": "24/1",
                    },
                    {
                        "index": 2,
                        "codec_type": "audio",
                        "codec_name": "aac",
                        "sample_rate": "48000",
                        "channels": 2,
                        "tags": {"language": "fra"},
                        "disposition": {"default": 1},
                    },
                    {
                        "index": 3,
                        "codec_type": "audio",
                        "codec_name": "ac3",
                        "sample_rate": "48000",
                        "channels": 6,
                        "channel_layout": "5.1(side)",
                        "tags": {"language": "eng", "title": "Director Commentary"},
                        "disposition": {"comment": 1},
                    },
                    {
                        "index": 4,
                        "codec_type": "subtitle",
                        "codec_name": "subrip",
                        "tags": {"language": "fra"},
                        "disposition": {"default": 1},
                    },
                    {
                        "index": 5,
                        "codec_type": "subtitle",
                        "codec_name": "hdmv_pgs_subtitle",
                        "tags": {"language": "eng"},
                        "disposition": {"forced": 1},
                    },
                ],
            }
        )

        runner = FakeExtractRunner(
            {
                str(vfr_muted): CommandResult(returncode=0, stdout=vfr_payload, stderr=""),
                str(multi_mkv): CommandResult(returncode=0, stdout=multi_payload, stderr=""),
            }
        )

        vfr_profile = SourceVideo(vfr_muted, self.config, runner).extract_profile()
        self.assertTrue(vfr_profile.is_muted)
        self.assertTrue(vfr_profile.video.is_vfr)
        self.assertTrue(vfr_profile.video.has_alpha)
        self.assertIsNone(vfr_profile.container.has_faststart)

        multi_profile = SourceVideo(multi_mkv, self.config, runner).extract_profile()
        self.assertTrue(multi_profile.container.has_attached_pic)
        self.assertIn("attached_pic", multi_profile.container.extra_stream_types)
        self.assertEqual(multi_profile.video.index, 1)
        self.assertEqual(len(multi_profile.audio_streams), 2)
        self.assertEqual(multi_profile.audio_streams[0].language, "fra")
        self.assertTrue(multi_profile.audio_streams[0].is_default)
        self.assertEqual(multi_profile.audio_streams[1].channels, 6)
        self.assertTrue(multi_profile.audio_streams[1].is_commentary)

        self.assertEqual(len(multi_profile.subtitle_streams), 2)
        self.assertEqual(multi_profile.subtitle_streams[0].category, SubtitleCategory.TEXT)
        self.assertEqual(multi_profile.subtitle_streams[1].category, SubtitleCategory.BITMAP)
        self.assertTrue(multi_profile.subtitle_streams[1].is_forced)

    def test_detect_vfr_ignores_double_r_frame_rate_from_h264_timing(self) -> None:
        mp4_path = self.root / "double_r_fps.mp4"
        mp4_path.write_bytes(b"mp4-data")
        payload = json.dumps(
            {
                "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "120.0", "size": "1000"},
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "h264",
                        "width": 1920,
                        "height": 804,
                        "pix_fmt": "yuv420p",
                        "r_frame_rate": "48/1",
                        "avg_frame_rate": "17616250/734013",
                    }
                ],
            }
        )
        runner = FakeExtractRunner({str(mp4_path): CommandResult(returncode=0, stdout=payload, stderr="")})
        profile = SourceVideo(mp4_path, self.config, runner).extract_profile()
        self.assertFalse(profile.video.is_vfr)
        self.assertAlmostEqual(profile.video.fps, 24.0, places=3)


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg and ffprobe are required for integration tests",
)
class BaseVideoExtractProfileIntegrationTests(unittest.TestCase):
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

    def test_integration_mp4_faststart_vs_non_faststart_and_rotation(self) -> None:
        fast_mp4 = self.root / "real_fast.mp4"
        slow_mp4 = self.root / "real_slow.mp4"

        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=320x240:rate=25",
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
                "-movflags",
                "+faststart",
                str(fast_mp4),
            ]
        )

        raw_slow = self.root / "raw_slow.mp4"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=320x240:rate=25",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(raw_slow),
            ]
        )
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-display_rotation",
                "90",
                "-i",
                str(raw_slow),
                "-c",
                "copy",
                str(slow_mp4),
            ]
        )

        fast_profile = SourceVideo(fast_mp4, self.config, self.runner).extract_profile()
        self.assertTrue(fast_profile.container.has_faststart)
        self.assertEqual(fast_profile.video.codec_name, "h264")
        self.assertEqual(fast_profile.video.width, 320)
        self.assertEqual(fast_profile.video.height, 240)
        self.assertFalse(fast_profile.video.is_portrait)
        self.assertFalse(fast_profile.is_muted)
        self.assertEqual(fast_profile.audio_streams[0].codec_name, "aac")

        slow_profile = SourceVideo(slow_mp4, self.config, self.runner).extract_profile()
        self.assertFalse(slow_profile.container.has_faststart)
        self.assertTrue(slow_profile.is_muted)
        self.assertIn(slow_profile.video.rotation, (90, 270))
        self.assertTrue(slow_profile.video.is_portrait)

    def test_integration_mkv_multi_audio_and_srt_subtitle(self) -> None:
        srt_path = self.root / "subs.srt"
        srt_path.write_text("1\n00:00:00,000 --> 00:00:01,500\nBonjour\n", encoding="utf-8")

        mkv_path = self.root / "multi_real.mkv"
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
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=660:duration=2",
                "-i",
                str(srt_path),
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-map",
                "2:a",
                "-map",
                "3:s",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-c:a",
                "aac",
                "-c:s",
                "subrip",
                "-metadata:s:a:0",
                "language=fra",
                "-metadata:s:a:1",
                "language=eng",
                "-metadata:s:s:0",
                "language=fra",
                str(mkv_path),
            ]
        )

        profile = SourceVideo(mkv_path, self.config, self.runner).extract_profile()
        self.assertIsNone(profile.container.has_faststart)
        self.assertEqual(len(profile.audio_streams), 2)
        self.assertEqual([a.language for a in profile.audio_streams], ["fra", "eng"])
        self.assertEqual(len(profile.subtitle_streams), 1)
        self.assertEqual(profile.subtitle_streams[0].category, SubtitleCategory.TEXT)
        self.assertEqual(profile.subtitle_streams[0].language, "fra")


if __name__ == "__main__":
    unittest.main()
