from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from transcodage import (  # noqa: E402
    AudioStreamInfo,
    CommandResult,
    CompatibilityLevel,
    ContainerInfo,
    MediaProfile,
    PipelineConfig,
    RequirementStatus,
    SourceVideo,
    SubtitleCategory,
    SubtitleStreamInfo,
    VideoSegment,
    VideoStreamInfo,
    WebCompatibilityCriteria,
    WebCompatibilityEvaluator,
)


class FakeCompatRunner:
    def __init__(self, probe_payload: str) -> None:
        self.probe_payload = probe_payload

    def run_ffprobe(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del args, timeout_seconds
        return CommandResult(returncode=0, stdout=self.probe_payload, stderr="")

    def run_ffmpeg(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del args, timeout_seconds
        return CommandResult(returncode=0, stdout="", stderr="")


class WebCompatibilityMatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.criteria = WebCompatibilityCriteria()
        self.evaluator = WebCompatibilityEvaluator(self.criteria)

    @staticmethod
    def _compliant_profile() -> MediaProfile:
        return MediaProfile(
            container=ContainerInfo(
                format_name="mov,mp4,m4a,3gp,3g2,mj2",
                duration_seconds=30.0,
                size_bytes=2_000_000,
                bit_rate=533_000,
                has_faststart=True,
                has_attached_pic=False,
                extra_stream_types=(),
                has_sensitive_metadata=False,
            ),
            video=VideoStreamInfo(
                index=0,
                codec_name="h264",
                width=1920,
                height=1080,
                fps=30.0,
                is_vfr=False,
                pix_fmt="yuv420p",
                bit_depth=8,
                has_alpha=False,
                rotation=0,
                sample_aspect_ratio="1:1",
                display_aspect_ratio="16:9",
                bit_rate=1_800_000,
                color_primaries="bt709",
                color_range="tv",
                is_hdr=False,
            ),
            audio_streams=(
                AudioStreamInfo(
                    index=1,
                    codec_name="aac",
                    sample_rate=48000,
                    channels=2,
                    language="fra",
                    is_default=True,
                ),
            ),
            subtitle_streams=(),
        )

    def test_fully_compliant_mp4_scores_100_percent(self) -> None:
        report = self.evaluator.evaluate(
            self._compliant_profile(),
            source_path=Path("ready.mp4"),
        )
        self.assertEqual(report.compatibility_level, CompatibilityLevel.FULL)
        self.assertTrue(report.required_passed)
        self.assertEqual(report.failed_count, 0)
        self.assertEqual(report.warn_count, 0)
        self.assertEqual(report.score_percent, 100.0)

    def test_partial_compatibility_when_only_faststart_and_metadata_warn(self) -> None:
        profile = self._compliant_profile()
        partial = MediaProfile(
            container=ContainerInfo(
                format_name="mov,mp4,m4a,3gp,3g2,mj2",
                duration_seconds=30.0,
                size_bytes=2_000_000,
                has_faststart=False,
                has_sensitive_metadata=True,
                extra_stream_types=("data",),
            ),
            video=profile.video,
            audio_streams=profile.audio_streams,
            subtitle_streams=(),
        )
        report = self.evaluator.evaluate(partial, source_path=Path("needs_remux.mp4"))
        self.assertEqual(report.compatibility_level, CompatibilityLevel.PARTIAL)
        self.assertTrue(report.required_passed)
        self.assertEqual(report.failed_count, 0)
        self.assertGreaterEqual(report.warn_count, 3)
        warn_keys = {c.key for c in report.warning_checks}
        self.assertEqual(
            warn_keys,
            {"container.faststart", "container.metadata", "container.extra_streams"},
        )

    def test_incompatible_hdr_portrait_vfr_and_multi_audio_mkv(self) -> None:
        bad_profile = MediaProfile(
            container=ContainerInfo(
                format_name="matroska,webm",
                duration_seconds=120.0,
                size_bytes=50_000_000,
                has_faststart=None,
            ),
            video=VideoStreamInfo(
                index=0,
                codec_name="hevc",
                width=3840,
                height=2160,
                fps=59.94,
                is_vfr=True,
                pix_fmt="yuv420p10le",
                bit_depth=10,
                has_alpha=False,
                rotation=90,
                sample_aspect_ratio="4:3",
                bit_rate=12_000_000,
                color_primaries="bt2020",
                color_range="pc",
                is_hdr=True,
            ),
            audio_streams=(
                AudioStreamInfo(index=1, codec_name="ac3", sample_rate=96000, channels=6, language="eng"),
                AudioStreamInfo(index=2, codec_name="aac", sample_rate=48000, channels=2, language="fra"),
            ),
            subtitle_streams=(
                SubtitleStreamInfo(
                    index=3,
                    codec_name="subrip",
                    category=SubtitleCategory.TEXT,
                    language="fra",
                ),
            ),
        )

        evaluator = WebCompatibilityEvaluator(self.criteria, preferred_audio_lang="fra")
        report = evaluator.evaluate(bad_profile, source_path=Path("movie.mkv"))

        self.assertEqual(report.compatibility_level, CompatibilityLevel.INCOMPATIBLE)
        self.assertFalse(report.required_passed)
        fail_keys = {c.key for c in report.failed_checks}
        self.assertTrue(
            {
                "container.format",
                "video.codec",
                "video.pix_fmt",
                "video.bit_depth",
                "video.hdr",
                "video.resolution",
                "video.rotation",
                "video.sar",
                "video.fps",
                "video.cfr",
                "audio.single_track",
            }.issubset(fail_keys)
        )
        # Avec --lang fra, la piste AAC 48k stéréo 'fra' a été sélectionnée et passe les checks audio
        audio_codec_check = next(c for c in report.checks if c.key == "audio.codec")
        self.assertEqual(audio_codec_check.status, RequirementStatus.PASS)

    def test_preferred_language_missing_emits_warning_and_falls_back(self) -> None:
        profile = self._compliant_profile()
        evaluator = WebCompatibilityEvaluator(self.criteria, preferred_audio_lang="jpn")
        report = evaluator.evaluate(profile, source_path=Path("clip.mp4"))

        lang_check = next(c for c in report.checks if c.key == "audio.preferred_lang")
        self.assertEqual(lang_check.status, RequirementStatus.WARN)
        self.assertEqual(lang_check.actual_value, "fra")
        self.assertEqual(lang_check.expected_value, "jpn")

    def test_portrait_1080x1920_passes_resolution_requirement(self) -> None:
        base = self._compliant_profile()
        portrait = MediaProfile(
            container=base.container,
            video=VideoStreamInfo(
                index=0,
                codec_name="h264",
                width=1080,
                height=1920,
                fps=30.0,
                is_vfr=False,
                pix_fmt="yuv420p",
                bit_depth=8,
                rotation=0,
                color_primaries="bt709",
                color_range="tv",
            ),
            audio_streams=(),
        )
        report = self.evaluator.evaluate(portrait, source_path=Path("vertical.mp4"))
        self.assertEqual(report.compatibility_level, CompatibilityLevel.FULL)

    def test_base_video_and_segment_inherit_evaluate_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            mp4_path = Path(tmp_dir) / "ready.mp4"
            mp4_path.write_bytes(
                struct.pack(">I4s", 12, b"ftyp")
                + b"isom"
                + struct.pack(">I4s", 12, b"moov")
                + b"head"
            )
            payload = json.dumps(
                {
                    "format": {
                        "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
                        "duration": "10.0",
                        "size": "24",
                    },
                    "streams": [
                        {
                            "index": 0,
                            "codec_type": "video",
                            "codec_name": "h264",
                            "width": 1280,
                            "height": 720,
                            "pix_fmt": "yuv420p",
                            "r_frame_rate": "30/1",
                            "avg_frame_rate": "30/1",
                            "color_primaries": "bt709",
                            "color_range": "tv",
                        }
                    ],
                }
            )
            config = PipelineConfig()
            runner = FakeCompatRunner(payload)

            src_report = SourceVideo(mp4_path, config, runner).evaluate_compatibility()
            seg_report = VideoSegment(
                path=mp4_path,
                config=config,
                runner=runner,
                index=0,
                duration_seconds=10.0,
                is_temporary=False,
            ).evaluate_compatibility()

            self.assertEqual(src_report.compatibility_level, CompatibilityLevel.FULL)
            self.assertEqual(seg_report.compatibility_level, CompatibilityLevel.FULL)


if __name__ == "__main__":
    unittest.main()
