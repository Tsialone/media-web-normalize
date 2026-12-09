from __future__ import annotations

from pathlib import Path
import json
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from transcodage import (  # noqa: E402
    AudioStreamInfo,
    AudioTransform,
    CommandResult,
    CompatibilityLevel,
    ContainerInfo,
    CorruptedMediaError,
    FFmpegCommandBuilder,
    HealthReport,
    MediaProfile,
    NormalizationAction,
    NormalizationPipeline,
    NormalizationPlan,
    PipelineConfig,
    ResourceLimitError,
    SourceVideo,
    SubprocessMediaRunner,
    SubtitleCategory,
    SubtitleStreamInfo,
    VideoStreamInfo,
    VideoTransform,
)


class FFmpegCommandBuilderUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = PipelineConfig()
        self.builder = FFmpegCommandBuilder(self.config)

    @staticmethod
    def _profile(
        *,
        width: int = 1920,
        height: int = 1080,
        rotation: int = 0,
        sar: str | None = "1:1",
        fps: float = 30.0,
        is_hdr: bool = False,
        has_alpha: bool = False,
    ) -> MediaProfile:
        return MediaProfile(
            container=ContainerInfo(format_name="mkv", duration_seconds=20.0, size_bytes=1_000_000),
            video=VideoStreamInfo(
                index=0,
                codec_name="hevc",
                width=width,
                height=height,
                fps=fps,
                is_vfr=False,
                pix_fmt="yuv420p10le" if is_hdr else "yuv420p",
                bit_depth=10 if is_hdr else 8,
                has_alpha=has_alpha,
                rotation=rotation,
                sample_aspect_ratio=sar,
                is_hdr=is_hdr,
            ),
            audio_streams=(
                AudioStreamInfo(index=1, codec_name="ac3", sample_rate=96000, channels=6, language="fra"),
            ),
        )

    def test_compute_target_dimensions_respects_orientation_sar_and_even_rule(self) -> None:
        self.assertEqual(
            self.builder.compute_target_dimensions(self._profile(width=3840, height=2160)),
            (1920, 1080),
        )
        self.assertEqual(
            self.builder.compute_target_dimensions(self._profile(width=2160, height=3840)),
            (1080, 1920),
        )
        self.assertEqual(
            self.builder.compute_target_dimensions(self._profile(width=1920, height=1080, rotation=90)),
            (1080, 1920),
        )
        # Pas d'upscale, arrondi pair
        self.assertEqual(
            self.builder.compute_target_dimensions(self._profile(width=641, height=361)),
            (640, 360),
        )
        # SAR 4:3 anamorphique
        self.assertEqual(
            self.builder.compute_target_dimensions(self._profile(width=720, height=576, sar="4:3")),
            (960, 576),
        )

    def test_build_args_remux_uses_stream_copy_and_faststart(self) -> None:
        profile = self._profile()
        plan = NormalizationPlan(
            action=NormalizationAction.REMUX,
            reasons=("faststart manquant",),
            selected_video_index=0,
            selected_audio_index=1,
            selected_audio_language="fra",
            audio_transforms=(AudioTransform.COPY_STREAM,),
            strip_metadata=True,
            drop_extra_streams=True,
            drop_subtitles=True,
            apply_faststart=True,
        )
        args = self.builder.build_args(
            input_path=Path("in.mov"),
            output_path=Path("out.mp4"),
            profile=profile,
            plan=plan,
        )
        self.assertIn("-c:v", args)
        self.assertEqual(args[args.index("-c:v") + 1], "copy")
        self.assertEqual(args[args.index("-c:a") + 1], "copy")
        self.assertIn("-sn", args)
        self.assertIn("-dn", args)
        self.assertIn("-map_chapters", args)
        self.assertEqual(args[args.index("-map_chapters") + 1], "-1")
        self.assertIn("-map_metadata", args)
        self.assertIn("+faststart", args)

    def test_build_args_hdr_4k_downscales_before_tonemap_and_caps_resources(self) -> None:
        profile = self._profile(width=3840, height=2160, fps=60.0, is_hdr=True)
        plan = NormalizationPlan(
            action=NormalizationAction.TRANSCODE_FULL,
            reasons=("4K HDR 60fps AC3",),
            selected_video_index=0,
            selected_audio_index=1,
            selected_audio_language="fra",
            video_transforms=(
                VideoTransform.HDR_TONEMAP_TO_SDR,
                VideoTransform.DOWNSCALE_1080P,
                VideoTransform.CFR_CAP_30FPS,
                VideoTransform.YUV420P_BT709,
            ),
            audio_transforms=(
                AudioTransform.AAC_ENCODE,
                AudioTransform.DOWNMIX_STEREO,
                AudioTransform.RESAMPLE_48K,
            ),
            strip_metadata=True,
            apply_faststart=True,
        )
        args = self.builder.build_args(
            input_path=Path("hdr4k.mkv"),
            output_path=Path("out.mp4"),
            profile=profile,
            plan=plan,
        )
        vf = args[args.index("-vf") + 1]
        self.assertLess(vf.index("scale=1920:1080"), vf.index("tonemap=tonemap=hable"))
        self.assertIn("fps=fps=30", vf)
        self.assertTrue(vf.endswith("format=yuv420p"))

        self.assertEqual(args[args.index("-preset") + 1], "veryfast")
        self.assertEqual(args[args.index("-crf") + 1], "23")
        self.assertEqual(args[args.index("-maxrate") + 1], "4000k")
        self.assertEqual(args[args.index("-threads") + 1], "2")
        self.assertEqual(args[args.index("-c:a") + 1], "aac")
        self.assertEqual(args[args.index("-b:a") + 1], "128k")
        self.assertEqual(args[args.index("-ac") + 1], "2")
        self.assertEqual(args[args.index("-ar") + 1], "48000")
        self.assertIn("language=fra", args)

    def test_normalize_raises_on_rejected_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            bad = Path(tmp_dir) / "missing.mp4"
            video = SourceVideo(bad, self.config, SubprocessMediaRunner())
            with self.assertRaises(CorruptedMediaError):
                video.normalize(
                    Path(tmp_dir) / "out.mp4",
                    plan=NormalizationPlan(
                        action=NormalizationAction.REJECT,
                        reasons=("missing file",),
                    ),
                )

    def test_gpu_encoder_args_and_device_resolution(self) -> None:
        profile = self._profile(width=1920, height=1080)
        plan = NormalizationPlan(
            action=NormalizationAction.TRANSCODE_VIDEO,
            reasons=("codec",),
            selected_video_index=0,
            video_transforms=(VideoTransform.YUV420P_BT709,),
            audio_transforms=(AudioTransform.MUTE_AN,),
            apply_faststart=False,
        )

        nvenc_args = self.builder.build_args(
            input_path=Path("in.mkv"),
            output_path=Path("out.mp4"),
            profile=profile,
            plan=plan,
            video_encoder="h264_nvenc",
            apply_faststart=False,
        )
        self.assertEqual(nvenc_args[nvenc_args.index("-c:v") + 1], "h264_nvenc")
        self.assertIn("-cq", nvenc_args)
        self.assertNotIn("-crf", nvenc_args)
        self.assertNotIn("+faststart", nvenc_args)
        self.assertIn("fps=fps=30", nvenc_args[nvenc_args.index("-vf") + 1])

        qsv_args = self.builder.build_args(
            input_path=Path("in.mkv"),
            output_path=Path("out.mp4"),
            profile=profile,
            plan=plan,
            video_encoder="h264_qsv",
        )
        self.assertEqual(qsv_args[qsv_args.index("-c:v") + 1], "h264_qsv")
        self.assertIn("-global_quality", qsv_args)

        class AlwaysFailRunner:
            def run_ffprobe(self, args, timeout_seconds=None):
                del args, timeout_seconds
                return CommandResult(1, "", "")

            def run_ffmpeg(self, args, timeout_seconds=None):
                del args, timeout_seconds
                return CommandResult(1, "", "no gpu")

        gpu_cfg = PipelineConfig(processing_device="gpu")
        with self.assertRaises(ResourceLimitError):
            FFmpegCommandBuilder(gpu_cfg).resolve_video_encoder(AlwaysFailRunner())

        auto_cfg = PipelineConfig(processing_device="auto")
        self.assertEqual(
            FFmpegCommandBuilder(auto_cfg).resolve_video_encoder(AlwaysFailRunner()),
            "libx264",
        )


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg and ffprobe are required for integration tests",
)
class NormalizationIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)
        self.runner = SubprocessMediaRunner()

    def _run_ok(self, args: list[str]) -> None:
        res = self.runner.run_ffmpeg(args, timeout_seconds=45)
        self.assertEqual(res.returncode, 0, msg=res.stderr)

    def test_integration_remux_adds_faststart_without_reencoding(self) -> None:
        raw_mp4 = self.root / "no_faststart.mp4"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=640x360:rate=25",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2",
                "-vf",
                "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv,format=yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-ac",
                "2",
                "-ar",
                "48000",
                str(raw_mp4),
            ]
        )

        config = PipelineConfig(
            default_segments_dir=self.root / "segments",
            default_output_dir=self.root / "outputs",
        )
        out_mp4 = self.root / "outputs" / "remuxed.mp4"
        result = NormalizationPipeline(config, self.runner).normalize(raw_mp4, output_path=out_mp4)

        self.assertEqual(result.action, NormalizationAction.REMUX)
        self.assertTrue(result.output_health.is_healthy)
        self.assertEqual(result.output_compatibility.compatibility_level, CompatibilityLevel.FULL)
        self.assertEqual(result.output_compatibility.score_percent, 100.0)

    def test_integration_full_transcode_mkv_multi_audio_subs_rotation_high_fps(self) -> None:
        srt_path = self.root / "subs.srt"
        srt_path.write_text("1\n00:00:00,000 --> 00:00:01,500\nSalut\n", encoding="utf-8")

        raw_mp4 = self.root / "rotated_src.mp4"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2:size=640x360:rate=60",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(raw_mp4),
            ]
        )

        source_mkv = self.root / "complex_input.mkv"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-display_rotation",
                "90",
                "-i",
                str(raw_mp4),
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
                "copy",
                "-c:a:0",
                "ac3",
                "-ac:a:0",
                "6",
                "-c:a:1",
                "ac3",
                "-ac:a:1",
                "6",
                "-c:s",
                "subrip",
                "-metadata:s:a:0",
                "language=eng",
                "-metadata:s:a:1",
                "language=fra",
                str(source_mkv),
            ]
        )

        config = PipelineConfig(
            default_segments_dir=self.root / "segments",
            default_output_dir=self.root / "outputs",
            preferred_audio_lang="fra",
            ffmpeg_preset="ultrafast",
        )
        result = NormalizationPipeline(config, self.runner).normalize(source_mkv)

        self.assertEqual(result.action, NormalizationAction.TRANSCODE_FULL)
        self.assertTrue(result.output_path.is_file())
        self.assertTrue(result.output_health.is_healthy)
        self.assertEqual(result.output_compatibility.compatibility_level, CompatibilityLevel.FULL)

        out_profile = SourceVideo(result.output_path, config, self.runner).extract_profile()
        self.assertEqual(out_profile.video.codec_name, "h264")
        self.assertEqual(out_profile.video.rotation, 0)
        self.assertTrue(out_profile.video.is_portrait)
        self.assertLessEqual(out_profile.video.fps, 30.05)
        self.assertFalse(out_profile.video.is_vfr)
        self.assertTrue(out_profile.container.has_faststart)
        self.assertEqual(len(out_profile.audio_streams), 1)
        self.assertEqual(out_profile.audio_streams[0].language, "fra")
        self.assertEqual(out_profile.audio_streams[0].channels, 2)
        self.assertEqual(len(out_profile.subtitle_streams), 0)

    def test_integration_multi_segment_normalization_and_concat(self) -> None:
        long_mkv = self.root / "long_multi.mkv"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=65:size=160x120:rate=15",
                "-c:v",
                "mpeg4",
                "-g",
                "15",
                str(long_mkv),
            ]
        )

        config = PipelineConfig(
            segment_minutes=1,
            default_segments_dir=self.root / "segments",
            default_output_dir=self.root / "outputs",
            ffmpeg_preset="ultrafast",
        )
        result = NormalizationPipeline(config, self.runner).normalize(
            long_mkv,
            job_id="multi-norm",
            split=True,
        )

        self.assertEqual(result.action, NormalizationAction.TRANSCODE_VIDEO)
        self.assertTrue(result.output_health.is_healthy)
        self.assertEqual(result.output_compatibility.compatibility_level, CompatibilityLevel.FULL)
        self.assertFalse((self.root / "segments" / "multi-norm").exists())

        out_profile = SourceVideo(result.output_path, config, self.runner).extract_profile()
        self.assertAlmostEqual(out_profile.container.duration_seconds, 65.0, delta=3.0)
        self.assertTrue(out_profile.is_muted)
        self.assertTrue(out_profile.container.has_faststart)

    def test_integration_option_a_direct_stream_avoids_segments_dir(self) -> None:
        src_mkv = self.root / "long_direct.mkv"
        self._run_ok(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=65:size=320x240:rate=15",
                "-c:v",
                "mpeg4",
                str(src_mkv),
            ]
        )

        segments_root = self.root / "segments_direct"
        config = PipelineConfig(
            segment_minutes=1,
            default_segments_dir=segments_root,
            default_output_dir=self.root / "outputs",
            ffmpeg_preset="ultrafast",
        )
        result = NormalizationPipeline(config, self.runner).normalize(src_mkv)

        self.assertTrue(result.output_path.is_file())
        self.assertEqual(result.output_compatibility.compatibility_level, CompatibilityLevel.FULL)
        self.assertFalse(segments_root.exists())

    def test_integration_gpu_nvenc_when_available(self) -> None:
        gpu_cfg = PipelineConfig(
            processing_device="gpu",
            gpu_encoder="h264_nvenc",
            default_output_dir=self.root / "outputs",
        )
        builder = FFmpegCommandBuilder(gpu_cfg)
        try:
            encoder = builder.resolve_video_encoder(self.runner)
        except ResourceLimitError:
            self.skipTest("No usable GPU h264_nvenc device on this host")

        self.assertEqual(encoder, "h264_nvenc")
        src_mkv = self.root / "gpu_input.mkv"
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
                "mpeg4",
                str(src_mkv),
            ]
        )
        result = NormalizationPipeline(gpu_cfg, self.runner).normalize(src_mkv)
        self.assertTrue(result.output_health.is_healthy)
        self.assertEqual(result.output_compatibility.compatibility_level, CompatibilityLevel.FULL)

    def test_integration_mkv_with_chapters_produces_healthy_mp4_without_qt_chapter_error(self) -> None:
        meta = self.root / "chapters.txt"
        meta.write_text(
            ";FFMETADATA1\n"
            "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Intro\n"
            "[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Main\n",
            encoding="utf-8",
        )
        src_mkv = self.root / "chaptered_movie.mkv"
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
                "-i",
                str(meta),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-map_chapters",
                "2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "ultrafast",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-colorspace",
                "bt709",
                "-color_range",
                "tv",
                "-c:a",
                "ac3",
                str(src_mkv),
            ]
        )

        config = PipelineConfig(
            default_output_dir=self.root / "outputs",
            ffmpeg_preset="ultrafast",
        )
        result = NormalizationPipeline(config, self.runner).normalize(src_mkv)
        self.assertEqual(result.action, NormalizationAction.TRANSCODE_AUDIO)
        self.assertTrue(result.output_health.is_healthy)
        self.assertEqual(result.output_health.errors, ())
        self.assertTrue(result.output_compatibility.required_passed)

    def test_normalize_falls_back_to_video_encode_when_copy_fails_cfr(self) -> None:
        src_mkv = self.root / "copy_vfr.mkv"
        src_mkv.write_bytes(b"fake-mkv")
        out_mp4 = self.root / "copy_vfr.mp4"

        class _FakeCopyToCfrRunner:
            def __init__(self) -> None:
                self.ffmpeg_calls: list[list[str]] = []
                self._out_probe_calls = 0

            def run_ffprobe(self, args: list[str], timeout_seconds: int = 30) -> CommandResult:
                target = args[-1]
                if target == str(out_mp4):
                    self._out_probe_calls += 1
                    # 1er passage (health + profile après -c:v copy): VFR; 2e passage: CFR
                    is_first_out = self._out_probe_calls <= 2
                    r_fps = "1000/1" if is_first_out else "24/1"
                    payload = {
                        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "2.0", "size": "1000"},
                        "streams": [
                            {
                                "index": 0,
                                "codec_type": "video",
                                "codec_name": "h264",
                                "width": 1920,
                                "height": 1080,
                                "pix_fmt": "yuv420p",
                                "r_frame_rate": r_fps,
                                "avg_frame_rate": "24/1",
                                "color_primaries": "bt709",
                                "color_range": "tv",
                            },
                            {
                                "index": 1,
                                "codec_type": "audio",
                                "codec_name": "aac",
                                "sample_rate": "48000",
                                "channels": 2,
                                "tags": {"language": "fra"},
                            },
                        ],
                    }
                    return CommandResult(returncode=0, stdout=json.dumps(payload), stderr="")

                in_payload = {
                    "format": {"format_name": "matroska,webm", "duration": "2.0", "size": "1000"},
                    "streams": [
                        {
                            "index": 0,
                            "codec_type": "video",
                            "codec_name": "h264",
                            "width": 1920,
                            "height": 1080,
                            "pix_fmt": "yuv420p",
                            "r_frame_rate": "24/1",
                            "avg_frame_rate": "24/1",
                        },
                        {
                            "index": 1,
                            "codec_type": "audio",
                            "codec_name": "ac3",
                            "sample_rate": "48000",
                            "channels": 6,
                            "tags": {"language": "fra"},
                        },
                    ],
                }
                return CommandResult(returncode=0, stdout=json.dumps(in_payload), stderr="")

            def run_ffmpeg(self, args: list[str], timeout_seconds: int = 120) -> CommandResult:
                if args[-2:] == ["-", "-"] or args[-3:] == ["-f", "null", "-"]:
                    return CommandResult(returncode=0, stdout="", stderr="")
                self.ffmpeg_calls.append(list(args))
                Path(args[-1]).write_bytes(b"\x00\x00\x00\x18ftypmp42moovmdat")
                return CommandResult(returncode=0, stdout="", stderr="")

        runner = _FakeCopyToCfrRunner()
        config = PipelineConfig(default_output_dir=self.root / "outputs", processing_device="cpu")
        plan = NormalizationPlan(
            action=NormalizationAction.TRANSCODE_AUDIO,
            reasons=("AC3 5.1",),
            selected_video_index=0,
            selected_audio_index=1,
            selected_audio_language="fra",
            audio_transforms=(AudioTransform.AAC_ENCODE, AudioTransform.DOWNMIX_STEREO),
            apply_faststart=True,
        )
        profile = SourceVideo(src_mkv, config, runner).extract_profile()
        result = SourceVideo(src_mkv, config, runner).normalize(out_mp4, plan=plan, profile=profile)

        self.assertEqual(len(runner.ffmpeg_calls), 2)
        self.assertIn("-c:v", runner.ffmpeg_calls[0])
        self.assertEqual(runner.ffmpeg_calls[0][runner.ffmpeg_calls[0].index("-c:v") + 1], "copy")
        self.assertEqual(runner.ffmpeg_calls[1][runner.ffmpeg_calls[1].index("-c:v") + 1], "libx264")
        self.assertIn("fps=fps=24", runner.ffmpeg_calls[1][runner.ffmpeg_calls[1].index("-vf") + 1])
        self.assertEqual(result.action, NormalizationAction.TRANSCODE_FULL)
        self.assertTrue(result.output_compatibility.required_passed)


if __name__ == "__main__":
    unittest.main()
