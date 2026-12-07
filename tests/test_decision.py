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
    AudioTransform,
    CommandResult,
    ContainerInfo,
    HealthReport,
    MediaProfile,
    NormalizationAction,
    NormalizationPlanner,
    PipelineConfig,
    SourceVideo,
    SubtitleCategory,
    SubtitleStreamInfo,
    VideoSegment,
    VideoStreamInfo,
    VideoTransform,
    WebCompatibilityCriteria,
    WebCompatibilityEvaluator,
)


class FakeDecisionRunner:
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


class NormalizationDecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.criteria = WebCompatibilityCriteria()
        self.evaluator = WebCompatibilityEvaluator(self.criteria)
        self.planner = NormalizationPlanner(self.criteria)
        self.healthy = HealthReport(is_healthy=True, has_video_stream=True)

    @staticmethod
    def _base_profile(**overrides) -> MediaProfile:
        container = overrides.pop(
            "container",
            ContainerInfo(
                format_name="mov,mp4,m4a,3gp,3g2,mj2",
                duration_seconds=20.0,
                size_bytes=1_000_000,
                has_faststart=True,
                has_sensitive_metadata=False,
                extra_stream_types=(),
            ),
        )
        video = overrides.pop(
            "video",
            VideoStreamInfo(
                index=0,
                codec_name="h264",
                width=1280,
                height=720,
                fps=30.0,
                is_vfr=False,
                pix_fmt="yuv420p",
                bit_depth=8,
                rotation=0,
                sample_aspect_ratio="1:1",
                color_primaries="bt709",
                color_range="tv",
            ),
        )
        audio_streams = overrides.pop(
            "audio_streams",
            (
                AudioStreamInfo(
                    index=1,
                    codec_name="aac",
                    sample_rate=48000,
                    channels=2,
                    language="fra",
                    is_default=True,
                ),
            ),
        )
        subtitle_streams = overrides.pop("subtitle_streams", ())
        return MediaProfile(
            container=container,
            video=video,
            audio_streams=audio_streams,
            subtitle_streams=subtitle_streams,
        )

    def test_reject_when_unhealthy(self) -> None:
        unhealthy = HealthReport(
            is_healthy=False,
            has_video_stream=False,
            errors=("moov atom not found",),
        )
        plan = self.planner.plan(unhealthy, None, None)
        self.assertEqual(plan.action, NormalizationAction.REJECT)
        self.assertFalse(plan.requires_processing)
        self.assertEqual(plan.reasons, ("moov atom not found",))

    def test_copy_as_is_when_100_percent_compliant(self) -> None:
        profile = self._base_profile()
        matrix = self.evaluator.evaluate(profile, source_path=Path("ok.mp4"))
        plan = self.planner.plan(self.healthy, profile, matrix)

        self.assertEqual(plan.action, NormalizationAction.COPY_AS_IS)
        self.assertFalse(plan.requires_processing)
        self.assertEqual(plan.video_transforms, ())
        self.assertEqual(plan.audio_transforms, (AudioTransform.COPY_STREAM,))
        self.assertFalse(plan.strip_metadata)
        self.assertFalse(plan.apply_faststart)

    def test_remux_when_only_faststart_metadata_subs_or_multi_audio_differ(self) -> None:
        profile = self._base_profile(
            container=ContainerInfo(
                format_name="mov,mp4,m4a,3gp,3g2,mj2",
                duration_seconds=20.0,
                size_bytes=1_000_000,
                has_faststart=False,
                has_sensitive_metadata=True,
                extra_stream_types=("data",),
            ),
            audio_streams=(
                AudioStreamInfo(index=1, codec_name="aac", sample_rate=48000, channels=2, language="eng"),
                AudioStreamInfo(index=2, codec_name="aac", sample_rate=48000, channels=2, language="fra"),
            ),
            subtitle_streams=(
                SubtitleStreamInfo(index=3, codec_name="mov_text", category=SubtitleCategory.TEXT),
            ),
        )
        evaluator = WebCompatibilityEvaluator(self.criteria, preferred_audio_lang="fra")
        planner = NormalizationPlanner(self.criteria, preferred_audio_lang="fra")
        matrix = evaluator.evaluate(profile, source_path=Path("remux.mov"))
        plan = planner.plan(self.healthy, profile, matrix)

        self.assertEqual(plan.action, NormalizationAction.REMUX)
        self.assertTrue(plan.requires_processing)
        self.assertFalse(plan.requires_video_encode)
        self.assertFalse(plan.requires_audio_encode)
        self.assertEqual(plan.selected_audio_index, 2)
        self.assertEqual(plan.selected_audio_language, "fra")
        self.assertEqual(plan.audio_transforms, (AudioTransform.COPY_STREAM,))
        self.assertTrue(plan.apply_faststart)
        self.assertTrue(plan.strip_metadata)
        self.assertTrue(plan.drop_extra_streams)
        self.assertTrue(plan.drop_subtitles)

    def test_transcode_audio_only_when_video_compliant_and_audio_ac3_51(self) -> None:
        profile = self._base_profile(
            audio_streams=(
                AudioStreamInfo(
                    index=1,
                    codec_name="ac3",
                    sample_rate=96000,
                    channels=6,
                    language="fra",
                ),
            )
        )
        matrix = self.evaluator.evaluate(profile, source_path=Path("ac3.mp4"))
        plan = self.planner.plan(self.healthy, profile, matrix)

        self.assertEqual(plan.action, NormalizationAction.TRANSCODE_AUDIO)
        self.assertFalse(plan.requires_video_encode)
        self.assertTrue(plan.requires_audio_encode)
        self.assertEqual(plan.video_transforms, ())
        self.assertEqual(
            set(plan.audio_transforms),
            {
                AudioTransform.AAC_ENCODE,
                AudioTransform.DOWNMIX_STEREO,
                AudioTransform.RESAMPLE_48K,
            },
        )

    def test_transcode_video_only_when_muted_or_aac_ok_and_video_needs_filters(self) -> None:
        profile = self._base_profile(
            video=VideoStreamInfo(
                index=0,
                codec_name="vp9",
                width=1921,
                height=1081,
                fps=60.0,
                is_vfr=True,
                pix_fmt="yuva420p",
                bit_depth=8,
                has_alpha=True,
                rotation=90,
                sample_aspect_ratio="4:3",
                bit_rate=7_000_000,
                color_primaries="bt2020",
                color_range="pc",
                is_hdr=True,
            ),
            audio_streams=(),
        )
        matrix = self.evaluator.evaluate(profile, source_path=Path("weird.webm"))
        plan = self.planner.plan(self.healthy, profile, matrix)

        self.assertEqual(plan.action, NormalizationAction.TRANSCODE_VIDEO)
        self.assertTrue(plan.requires_video_encode)
        self.assertFalse(plan.requires_audio_encode)
        self.assertEqual(plan.audio_transforms, (AudioTransform.MUTE_AN,))
        self.assertEqual(
            set(plan.video_transforms),
            {
                VideoTransform.AUTOROTATE,
                VideoTransform.HDR_TONEMAP_TO_SDR,
                VideoTransform.ALPHA_COMPOSITE,
                VideoTransform.DOWNSCALE_1080P,
                VideoTransform.EVEN_DIMENSIONS,
                VideoTransform.SQUARE_SAR,
                VideoTransform.CFR_CAP_30FPS,
                VideoTransform.BITRATE_CAP,
                VideoTransform.YUV420P_BT709,
            },
        )

    def test_transcode_full_and_base_video_inheritance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            mkv_path = Path(tmp_dir) / "full.mkv"
            mkv_path.write_bytes(b"mkv-bytes")
            payload = json.dumps(
                {
                    "format": {
                        "format_name": "matroska,webm",
                        "duration": "15.0",
                        "size": "9",
                    },
                    "streams": [
                        {
                            "index": 0,
                            "codec_type": "video",
                            "codec_name": "hevc",
                            "width": 3840,
                            "height": 2160,
                            "pix_fmt": "yuv420p10le",
                            "r_frame_rate": "24/1",
                            "avg_frame_rate": "24/1",
                            "color_transfer": "smpte2084",
                            "color_primaries": "bt2020",
                            "duration": "15.0",
                        },
                        {
                            "index": 1,
                            "codec_type": "audio",
                            "codec_name": "opus",
                            "sample_rate": "48000",
                            "channels": 2,
                            "tags": {"language": "eng"},
                        },
                    ],
                }
            )
            config = PipelineConfig(preferred_audio_lang="eng")
            runner = FakeDecisionRunner(payload)

            src_plan = SourceVideo(mkv_path, config, runner).plan_normalization()
            seg_plan = VideoSegment(
                path=mkv_path,
                config=config,
                runner=runner,
                index=0,
                duration_seconds=15.0,
                is_temporary=False,
            ).plan_normalization()

            for plan in (src_plan, seg_plan):
                self.assertEqual(plan.action, NormalizationAction.TRANSCODE_FULL)
                self.assertTrue(plan.requires_video_encode)
                self.assertTrue(plan.requires_audio_encode)
                self.assertIn(VideoTransform.DOWNSCALE_1080P, plan.video_transforms)
                self.assertIn(VideoTransform.HDR_TONEMAP_TO_SDR, plan.video_transforms)
                self.assertEqual(plan.audio_transforms, (AudioTransform.AAC_ENCODE,))
                self.assertEqual(plan.selected_audio_language, "eng")


if __name__ == "__main__":
    unittest.main()
