from __future__ import annotations

from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT_DIR = Path(__file__).resolve().parents[1]
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))
if str(_ROOT_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR / "src"))

from main import TranscodeCLI  # noqa: E402
from transcodage import (  # noqa: E402
    CommandResult,
    InspectionPipeline,
    LoggingConfigurator,
    PipelineConfig,
    SourceVideo,
    SubprocessMediaRunner,
    Workspace,
)


class FakeLoggingRunner:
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


class LoggingSystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.addCleanup(LoggingConfigurator.reset)
        self.root = Path(self.tmp_dir.name)
        self.logs_dir = self.root / "logs"

    def test_config_validates_logging_parameters(self) -> None:
        with self.assertRaises(ValueError):
            PipelineConfig(log_level="VERBOSE")
        with self.assertRaises(ValueError):
            PipelineConfig(log_max_bytes=0)
        with self.assertRaises(ValueError):
            PipelineConfig(log_backup_count=-1)

    def test_logs_written_to_file_and_stderr_across_all_features(self) -> None:
        video_path = self.root / "sample.mp4"
        video_path.write_bytes(b"mp4-content")

        probe_payload = json.dumps(
            {
                "format": {"format_name": "mp4", "duration": "12.0", "size": "11"},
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
                        "duration": "12.0",
                    }
                ],
            }
        )
        runner = FakeLoggingRunner({str(video_path): CommandResult(returncode=0, stdout=probe_payload, stderr="")})
        config = PipelineConfig(
            segment_minutes=5,
            default_segments_dir=self.root / "segments",
            default_logs_dir=self.logs_dir,
            log_level="DEBUG",
            log_to_file=True,
            log_to_console=True,
        )

        stderr_capture = io.StringIO()
        with redirect_stderr(stderr_capture):
            LoggingConfigurator.configure(config)
            pipeline = InspectionPipeline(config=config, runner=runner)
            pipeline.inspect(video_path, job_id="log-job")
            with Workspace.for_segments(config, job_id="ws-log") as ws:
                self.assertTrue(ws.job_dir.exists())

            # Exerce aussi les logs d'erreur sur SubprocessMediaRunner avec un binaire inexistant
            bad_runner = SubprocessMediaRunner(ffmpeg_binary="nonexistent_ffmpeg_bin_xyz")
            try:
                bad_runner.run_ffmpeg(["-version"])
            except Exception:
                pass

            # Exerce aussi un échec health check
            SourceVideo(self.root / "missing.mp4", config, runner).check_health()

        LoggingConfigurator.reset()

        log_file = self.logs_dir / "transcodage.log"
        self.assertTrue(log_file.is_file())
        file_content = log_file.read_text(encoding="utf-8")
        stderr_content = stderr_capture.getvalue()

        for expected_snippet in (
            "Starting inspection pipeline",
            "Starting split",
            "Health check PASSED",
            "Extracted profile",
            "Prepared workspace directory",
            "Cleaned up workspace directory",
            "Failed to execute media binary",
            "Health check FAILED",
        ):
            self.assertIn(expected_snippet, file_content)
            self.assertIn(expected_snippet, stderr_content)

    def test_cli_json_stdout_stays_clean_when_debug_logs_enabled(self) -> None:
        video_path = self.root / "json_clip.mp4"
        video_path.write_bytes(b"mp4-content")

        probe_payload = json.dumps(
            {
                "format": {"format_name": "mp4", "duration": "8.0", "size": "11"},
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "codec_name": "h264",
                        "width": 640,
                        "height": 360,
                        "pix_fmt": "yuv420p",
                        "r_frame_rate": "25/1",
                        "avg_frame_rate": "25/1",
                        "duration": "8.0",
                    }
                ],
            }
        )
        runner = FakeLoggingRunner({str(video_path): CommandResult(returncode=0, stdout=probe_payload, stderr="")})
        cli = TranscodeCLI(runner=runner, configure_logging=True)

        stdout_capture = io.StringIO()
        stderr_capture = io.StringIO()
        try:
            with redirect_stdout(stdout_capture), redirect_stderr(stderr_capture):
                code = cli.run(
                    ["inspect", str(video_path), "--json", "--no-log-file", "--log-level", "DEBUG"]
                )
        finally:
            LoggingConfigurator.reset()

        self.assertEqual(code, 0)
        parsed = json.loads(stdout_capture.getvalue())
        self.assertEqual(parsed["segments"][0]["profile"]["video"]["codec_name"], "h264")
        self.assertIn("Starting inspection pipeline", stderr_capture.getvalue())


if __name__ == "__main__":
    unittest.main()
