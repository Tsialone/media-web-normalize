from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

_ROOT_DIR = Path(__file__).resolve().parents[1]
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))
if str(_ROOT_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR / "src"))

from transcodage import (  # noqa: E402
    FFmpegProgress,
    LogProgressReporter,
    LoggingConfigurator,
    NormalizationPipeline,
    PipelineConfig,
    SubprocessMediaRunner,
)


class LogProgressUnitTests(unittest.TestCase):
    def test_progress_bar_formatting_throttling_and_completion(self) -> None:
        lines: list[str] = []

        class MemoryLogger:
            def info(self, msg: str, *args) -> None:
                lines.append(msg % args)

        reporter = LogProgressReporter(
            total_duration_seconds=100.0,
            label="Segment 1/2",
            bar_width=10,
            min_percent_step=25.0,
            min_interval_seconds=60.0,
            target_logger=MemoryLogger(),  # type: ignore[arg-type]
        )

        # 1er événement -> loggué
        reporter.on_progress(FFmpegProgress(out_time_seconds=10.0, speed=2.0, progress_state="continue"))
        # Delta < 25% -> ignoré (pas de spam)
        reporter.on_progress(FFmpegProgress(out_time_seconds=20.0, speed=2.0, progress_state="continue"))
        # Delta >= 25% -> loggué
        reporter.on_progress(FFmpegProgress(out_time_seconds=50.0, speed=2.0, progress_state="continue"))
        # Fin -> toujours loggué à 100%
        reporter.on_progress(FFmpegProgress(out_time_seconds=100.0, speed=2.0, progress_state="end"))

        self.assertEqual(len(lines), 3)
        self.assertIn("Segment 1/2 [█░░░░░░░░░]  10.0%", lines[0])
        self.assertIn("ETA=45s", lines[0])
        self.assertIn("Segment 1/2 [█████░░░░░]  50.0%", lines[1])
        self.assertIn("Segment 1/2 [██████████] 100.0%", lines[2])

    def test_parse_progress_block(self) -> None:
        parsed = SubprocessMediaRunner._parse_progress_block(
            {
                "frame": "120",
                "bitrate": "350.2kbits/s",
                "out_time_us": "4500000",
                "speed": "1.75x",
                "progress": "continue",
            }
        )
        self.assertEqual(parsed.frame, 120)
        self.assertAlmostEqual(parsed.out_time_seconds, 4.5)
        self.assertAlmostEqual(parsed.speed or 0.0, 1.75)
        self.assertEqual(parsed.progress_state, "continue")

        na_speed = SubprocessMediaRunner._parse_progress_block(
            {"out_time_ms": "2000000", "speed": "N/A", "progress": "end"}
        )
        self.assertAlmostEqual(na_speed.out_time_seconds, 2.0)
        self.assertIsNone(na_speed.speed)
        self.assertEqual(na_speed.progress_state, "end")


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "ffmpeg and ffprobe are required for progress integration tests",
)
class LogProgressIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.addCleanup(LoggingConfigurator.reset)
        self.root = Path(self.tmp_dir.name)
        self.runner = SubprocessMediaRunner()

    def test_integration_progress_bar_appears_in_log_file_and_stderr(self) -> None:
        src_mkv = self.root / "src_prog.mkv"
        gen = self.runner.run_ffmpeg(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=3:size=320x240:rate=25",
                "-c:v",
                "mpeg4",
                str(src_mkv),
            ],
            timeout_seconds=30,
        )
        self.assertEqual(gen.returncode, 0, msg=gen.stderr)

        logs_dir = self.root / "logs"
        config = PipelineConfig(
            default_segments_dir=self.root / "segments",
            default_output_dir=self.root / "outputs",
            default_logs_dir=logs_dir,
            log_level="INFO",
            log_to_file=True,
            log_to_console=True,
            ffmpeg_preset="ultrafast",
        )

        stderr_capture = io.StringIO()
        stdout_capture = io.StringIO()
        with redirect_stderr(stderr_capture), redirect_stdout(stdout_capture):
            LoggingConfigurator.configure(config)
            result = NormalizationPipeline(config, self.runner).normalize(src_mkv)

        LoggingConfigurator.reset()

        self.assertTrue(result.output_path.is_file())
        self.assertEqual(stdout_capture.getvalue(), "")

        log_text = (logs_dir / "transcodage.log").read_text(encoding="utf-8")
        stderr_text = stderr_capture.getvalue()

        for text in (log_text, stderr_text):
            self.assertIn("Progression (src_prog.mkv)", text)
            self.assertIn("100.0%", text)
            self.assertIn("████████████████████", text)

    def test_integration_json_stdout_remains_clean_with_progress_bars(self) -> None:
        from main import TranscodeCLI  # noqa: E402

        src_mkv = self.root / "json_prog.mkv"
        gen = self.runner.run_ffmpeg(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1:size=160x120:rate=25",
                "-c:v",
                "mpeg4",
                str(src_mkv),
            ],
            timeout_seconds=30,
        )
        self.assertEqual(gen.returncode, 0, msg=gen.stderr)

        out_mp4 = self.root / "json_out.mp4"
        cli = TranscodeCLI(configure_logging=True)
        stdout_capture = io.StringIO()
        stderr_capture = io.StringIO()
        try:
            with redirect_stdout(stdout_capture), redirect_stderr(stderr_capture):
                code = cli.run(
                    [
                        "normalize",
                        str(src_mkv),
                        "--output",
                        str(out_mp4),
                        "--preset",
                        "ultrafast",
                        "--no-log-file",
                        "--json",
                    ]
                )
        finally:
            LoggingConfigurator.reset()

        self.assertEqual(code, 0)
        parsed = json.loads(stdout_capture.getvalue())
        self.assertEqual(parsed["output_compatibility"]["level"], "full")
        self.assertIn("100.0%", stderr_capture.getvalue())


if __name__ == "__main__":
    unittest.main()
