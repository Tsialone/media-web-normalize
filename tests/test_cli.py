from __future__ import annotations

from collections.abc import Sequence
from contextlib import redirect_stdout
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
from transcodage import CommandResult  # noqa: E402


class FakeCLIRunner:
    def __init__(self, probe_responses: dict[str, CommandResult], ffmpeg_returncode: int = 0) -> None:
        self.probe_responses = probe_responses
        self.ffmpeg_returncode = ffmpeg_returncode

    def run_ffprobe(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del timeout_seconds
        target = args[-1]
        if target in self.probe_responses:
            return self.probe_responses[target]
        return CommandResult(returncode=1, stdout="", stderr="not found")

    def run_ffmpeg(
        self,
        args: Sequence[str],
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        del args, timeout_seconds
        return CommandResult(
            returncode=self.ffmpeg_returncode,
            stdout="",
            stderr="decode error" if self.ffmpeg_returncode != 0 else "",
        )


class TranscodeCLITests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)
        self.video_path = self.root / "clip.mp4"
        self.video_path.write_bytes(b"video-bytes")

        self.healthy_probe = CommandResult(
            returncode=0,
            stdout=json.dumps(
                {
                    "format": {"format_name": "mp4", "duration": "20.0", "start_time": "0.0"},
                    "streams": [
                        {
                            "index": 0,
                            "codec_type": "video",
                            "codec_name": "h264",
                            "width": 1280,
                            "height": 720,
                            "duration": "20.0",
                        }
                    ],
                }
            ),
            stderr="",
        )

    def test_cli_check_command_healthy_and_unhealthy(self) -> None:
        healthy_cli = TranscodeCLI(runner=FakeCLIRunner({str(self.video_path): self.healthy_probe}))
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            exit_code = healthy_cli.run(["check", str(self.video_path)])

        self.assertEqual(exit_code, 0)
        self.assertIn("SAINE", stdout.getvalue())

        unhealthy_cli = TranscodeCLI(
            runner=FakeCLIRunner({str(self.video_path): self.healthy_probe}, ffmpeg_returncode=1)
        )
        stdout_bad = io.StringIO()
        with redirect_stdout(stdout_bad):
            bad_code = unhealthy_cli.run(["check", str(self.video_path)])

        self.assertEqual(bad_code, 1)
        self.assertIn("NON SAINE", stdout_bad.getvalue())

    def test_cli_split_with_check_flag(self) -> None:
        cli = TranscodeCLI(runner=FakeCLIRunner({str(self.video_path): self.healthy_probe}))
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            exit_code = cli.run(["split", str(self.video_path), "--minutes", "1", "--check"])

        self.assertEqual(exit_code, 0)
        output = stdout.getvalue()
        self.assertIn("Parties conservées : 1", output)
        self.assertIn("[Santé - Partie 1] SAINE", output)


if __name__ == "__main__":
    unittest.main()
