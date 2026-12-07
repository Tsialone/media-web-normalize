from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from transcodage import (  # noqa: E402
    AudioStreamInfo,
    BaseVideo,
    CommandTimeoutError,
    ContainerInfo,
    CorruptedMediaError,
    HealthReport,
    InspectionPipeline,
    InvalidMediaError,
    MediaProfile,
    MediaSplitError,
    PipelineConfig,
    ResourceLimitError,
    SourceVideo,
    SubprocessMediaRunner,
    SubtitleCategory,
    SubtitleStreamInfo,
    TranscodeError,
    VideoSegment,
    VideoStreamInfo,
    Workspace,
)


class SkeletonArchitectureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = PipelineConfig()
        self.runner = SubprocessMediaRunner()

    def test_video_inheritance_hierarchy(self) -> None:
        self.assertTrue(issubclass(SourceVideo, BaseVideo))
        self.assertTrue(issubclass(VideoSegment, BaseVideo))

    def test_exception_hierarchy(self) -> None:
        for exc_cls in (
            InvalidMediaError,
            CorruptedMediaError,
            MediaSplitError,
            CommandTimeoutError,
            ResourceLimitError,
        ):
            self.assertTrue(issubclass(exc_cls, TranscodeError))

    def test_config_derived_properties_and_validation(self) -> None:
        self.assertEqual(self.config.segment_seconds, self.config.segment_minutes * 60)
        self.assertEqual(self.config.max_file_size_bytes, self.config.max_file_size_mb * 1024 * 1024)
        self.assertEqual(self.config.default_source_dir, Path("storage/inputs"))
        self.assertEqual(self.config.default_segments_dir, Path("storage/segments"))
        with self.assertRaises(ValueError):
            PipelineConfig(segment_minutes=0)

    def test_domain_models_and_properties(self) -> None:
        container = ContainerInfo(format_name="mp4", duration_seconds=12.5, size_bytes=1024)
        portrait_rotated = VideoStreamInfo(
            index=0,
            codec_name="h264",
            width=1920,
            height=1080,
            fps=30.0,
            is_vfr=False,
            rotation=90,
        )
        self.assertTrue(portrait_rotated.is_portrait)

        profile = MediaProfile(
            container=container,
            video=portrait_rotated,
            audio_streams=(),
            subtitle_streams=(
                SubtitleStreamInfo(
                    index=2,
                    codec_name="subrip",
                    category=SubtitleCategory.TEXT,
                    language="fra",
                ),
            ),
        )
        self.assertTrue(profile.is_muted)

        audio = AudioStreamInfo(index=1, codec_name="aac", sample_rate=48000, channels=2)
        profile_with_audio = MediaProfile(container=container, video=portrait_rotated, audio_streams=(audio,))
        self.assertFalse(profile_with_audio.is_muted)

        report = HealthReport(is_healthy=True, has_video_stream=True)
        self.assertTrue(report.is_healthy)

    def test_skeleton_objects_instantiate_and_expose_contracts(self) -> None:
        workspace = Workspace.for_segments(self.config, job_id="job-1")
        source = SourceVideo(path=Path("sample.mp4"), config=self.config, runner=self.runner)
        segment = VideoSegment(
            path=workspace.path_for("segment_0000.mp4"),
            config=self.config,
            runner=self.runner,
            index=0,
            duration_seconds=30.0,
            is_temporary=True,
            parent_path=source.path,
        )
        pipeline = InspectionPipeline(config=self.config, runner=self.runner)

        self.assertEqual(workspace.job_dir, Path("storage/segments/job-1"))
        self.assertEqual(segment.index, 0)
        self.assertEqual(segment.parent_path, source.path)
        self.assertTrue(str(workspace.segment_pattern()).endswith("segment_%04d.mp4"))

        with self.assertRaises(InvalidMediaError):
            source.split(workspace)
        health_report = segment.check_health()
        self.assertFalse(health_report.is_healthy)
        with self.assertRaises(NotImplementedError):
            segment.extract_profile()
        with self.assertRaises(NotImplementedError):
            pipeline.inspect(source.path)


if __name__ == "__main__":
    unittest.main()
