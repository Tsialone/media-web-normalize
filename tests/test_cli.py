from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from collections.abc import Sequence
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

_ROOT_DIR = Path(__file__).resolve().parents[1]
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))
if str(_ROOT_DIR / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR / "src"))

from main import TranscodeCLI
from transcodage import (
    CommandResult,
    InspectionPipeline,
    PipelineConfig,
    SubprocessMediaRunner,
)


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
        healthy_cli = TranscodeCLI(
            runner=FakeCLIRunner({str(self.video_path): self.healthy_probe}),
            configure_logging=False,
        )
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            exit_code = healthy_cli.run(["check", str(self.video_path)])

        self.assertEqual(exit_code, 0)
        self.assertIn("SAINE", stdout.getvalue())

        unhealthy_cli = TranscodeCLI(
            runner=FakeCLIRunner({str(self.video_path): self.healthy_probe}, ffmpeg_returncode=1),
            configure_logging=False,
        )
        stdout_bad = io.StringIO()
        with redirect_stdout(stdout_bad):
            bad_code = unhealthy_cli.run(["check", str(self.video_path)])

        self.assertEqual(bad_code, 1)
        self.assertIn("NON SAINE", stdout_bad.getvalue())

    def test_cli_split_with_check_flag(self) -> None:
        cli = TranscodeCLI(
            runner=FakeCLIRunner({str(self.video_path): self.healthy_probe}),
            configure_logging=False,
        )
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            exit_code = cli.run(["split", str(self.video_path), "--minutes", "1", "--check"])

        self.assertEqual(exit_code, 0)
        output = stdout.getvalue()
        self.assertIn("Parties conservées : 1", output)
        self.assertIn("[Santé - Partie 1] SAINE", output)

    def test_cli_inspect_human_and_json_and_pipeline(self) -> None:
        cli = TranscodeCLI(
            runner=FakeCLIRunner({str(self.video_path): self.healthy_probe}),
            configure_logging=False,
        )

        stdout_human = io.StringIO()
        with redirect_stdout(stdout_human):
            code_human = cli.run(["inspect", str(self.video_path), "--minutes", "1"])

        self.assertEqual(code_human, 0)
        human_out = stdout_human.getvalue()
        self.assertIn("Inspection complète", human_out)
        self.assertIn("[Conteneur] mp4", human_out)
        self.assertIn("[Vidéo] h264 1280x720", human_out)

        stdout_json = io.StringIO()
        with redirect_stdout(stdout_json):
            code_json = cli.run(["inspect", str(self.video_path), "--minutes", "1", "--json"])

        self.assertEqual(code_json, 0)
        parsed = json.loads(stdout_json.getvalue())
        self.assertEqual(len(parsed["segments"]), 1)
        self.assertTrue(parsed["segments"][0]["health"]["is_healthy"])
        self.assertEqual(parsed["segments"][0]["profile"]["video"]["codec_name"], "h264")

        pipeline = InspectionPipeline(
            config=PipelineConfig(default_segments_dir=self.root / "segments"),
            runner=FakeCLIRunner({str(self.video_path): self.healthy_probe}),
        )
        result = pipeline.inspect(self.video_path, job_id="pipe-test")
        self.assertEqual(len(result.segments), 1)
        self.assertIsNotNone(result.segments[0].profile)
        self.assertFalse((self.root / "segments" / "pipe-test").exists())

    def test_cli_check_web_human_and_json_with_lang(self) -> None:
        multi_mkv = self.root / "movie.mkv"
        multi_mkv.write_bytes(b"mkv-bytes")
        mkv_probe = CommandResult(
            returncode=0,
            stdout=json.dumps(
                {
                    "format": {"format_name": "matroska,webm", "duration": "25.0"},
                    "streams": [
                        {
                            "index": 0,
                            "codec_type": "video",
                            "codec_name": "hevc",
                            "width": 1920,
                            "height": 1080,
                            "pix_fmt": "yuv420p10le",
                            "r_frame_rate": "24/1",
                            "avg_frame_rate": "24/1",
                            "duration": "25.0",
                        },
                        {
                            "index": 1,
                            "codec_type": "audio",
                            "codec_name": "ac3",
                            "sample_rate": "48000",
                            "channels": 6,
                            "tags": {"language": "eng"},
                        },
                        {
                            "index": 2,
                            "codec_type": "audio",
                            "codec_name": "aac",
                            "sample_rate": "48000",
                            "channels": 2,
                            "tags": {"language": "fra"},
                        },
                    ],
                }
            ),
            stderr="",
        )
        cli = TranscodeCLI(
            runner=FakeCLIRunner({str(multi_mkv): mkv_probe}),
            configure_logging=False,
        )

        stdout_human = io.StringIO()
        with redirect_stdout(stdout_human):
            code_human = cli.run(["check-web", str(multi_mkv), "--lang", "fra"])

        self.assertEqual(code_human, 0)
        human_out = stdout_human.getvalue()
        self.assertIn("[Compatibilité Web] niveau=INCOMPATIBLE", human_out)
        self.assertIn("[FAIL]", human_out)
        self.assertIn("[Décision] action=TRANSCODE_VIDEO", human_out)

        stdout_json = io.StringIO()
        with redirect_stdout(stdout_json):
            code_json = cli.run(["check-web", str(multi_mkv), "--lang", "fra", "--json"])

        self.assertEqual(code_json, 0)
        parsed = json.loads(stdout_json.getvalue())
        compat = parsed["segments"][0]["compatibility"]
        self.assertEqual(compat["level"], "incompatible")
        self.assertGreater(compat["failed_count"], 0)
        lang_check = next(c for c in compat["checks"] if c["key"] == "audio.preferred_lang")
        self.assertEqual(lang_check["status"], "pass")
        decision = parsed["segments"][0]["decision"]
        self.assertEqual(decision["action"], "transcode_video")
        self.assertEqual(decision["selected_audio_language"], "fra")

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe are required for CLI normalize test",
    )
    def test_cli_normalize_end_to_end_human_and_json(self) -> None:
        runner = SubprocessMediaRunner()
        src_mkv = self.root / "input_cli.mkv"
        gen = runner.run_ffmpeg(
            [
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1:size=320x240:rate=25",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-c:a",
                "aac",
                "-metadata:s:a:0",
                "language=fra",
                str(src_mkv),
            ],
            timeout_seconds=30,
        )
        self.assertEqual(gen.returncode, 0, msg=gen.stderr)

        out_mp4 = self.root / "out_cli.mp4"
        cli = TranscodeCLI(configure_logging=False)

        stdout_human = io.StringIO()
        with redirect_stdout(stdout_human):
            code = cli.run(
                [
                    "normalize",
                    str(src_mkv),
                    "--output",
                    str(out_mp4),
                    "--lang",
                    "fra",
                    "--preset",
                    "ultrafast",
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue(out_mp4.is_file())
        self.assertIn("Normalisation terminée", stdout_human.getvalue())
        self.assertIn("[Compatibilité finale] FULL", stdout_human.getvalue())

        out_json_mp4 = self.root / "out_cli_json.mp4"
        stdout_json = io.StringIO()
        with redirect_stdout(stdout_json):
            code_json = cli.run(
                [
                    "normalize",
                    str(src_mkv),
                    "--output",
                    str(out_json_mp4),
                    "--lang",
                    "fra",
                    "--preset",
                    "ultrafast",
                    "--json",
                ]
            )
        self.assertEqual(code_json, 0)
        parsed = json.loads(stdout_json.getvalue())
        self.assertEqual(parsed["output_compatibility"]["level"], "full")
        self.assertEqual(parsed["plan"]["selected_audio_language"], "fra")

    def test_cli_migrate_creates_tables_and_serve_uses_env_config(self) -> None:
        db_file = self.root / "cli_migrate.db"
        db_url = f"sqlite:///{db_file.as_posix()}"
        cli = TranscodeCLI(configure_logging=False)

        stdout_mig = io.StringIO()
        with redirect_stdout(stdout_mig):
            code = cli.run(["migrate", "--database-url", db_url, "--no-log-file"])
        self.assertEqual(code, 0)
        self.assertTrue(db_file.is_file())
        self.assertIn("Migrations Alembic appliquées", stdout_mig.getvalue())

        con = sqlite3.connect(db_file)
        try:
            tables = {
                row[0]
                for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        finally:
            con.close()
        self.assertEqual(
            tables,
            {
                "alembic_version",
                "file_specifications",
                "file_statuses",
                "file_types",
                "files",
                "job_statuses",
                "job_types",
                "jobs",
                "statuses",
                "transcode_jobs",
                "users",
            },
        )

        captured: list[tuple[PipelineConfig, str, int, bool]] = []
        serve_cli = TranscodeCLI(
            configure_logging=False,
            server_runner=lambda cfg, host, port, reload_flag: captured.append(
                (cfg, host, port, reload_flag)
            ),
        )
        with patch.dict(
            os.environ,
            {
                "TRANSCODAGE_STORAGE_DIR": str(self.root / "custom_storage"),
                "TRANSCODAGE_JWT_SECRET_KEY": "cli-env-secret",
                "TRANSCODAGE_FFMPEG_PRESET": "faster",
                "TRANSCODAGE_JOB_RETENTION_HOURS": "48",
            },
            clear=False,
        ):
            bad_port_code = serve_cli.run(["serve", "--port", "99999", "--no-log-file"])
            self.assertEqual(bad_port_code, 1)

            serve_code = serve_cli.run(
                [
                    "serve",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "8088",
                    "--database-url",
                    db_url,
                    "--no-log-file",
                ]
            )
        self.assertEqual(serve_code, 0)
        self.assertEqual(len(captured), 1)
        cfg, host, port, reload_flag = captured[0]
        self.assertEqual(host, "127.0.0.1")
        self.assertEqual(port, 8088)
        self.assertFalse(reload_flag)
        self.assertEqual(cfg.database_url, db_url)
        self.assertEqual(cfg.jwt_secret_key, "cli-env-secret")
        self.assertEqual(cfg.ffmpeg_preset, "faster")
        self.assertEqual(cfg.job_retention_hours, 48)
        self.assertEqual(cfg.default_output_dir, self.root / "custom_storage" / "outputs")

    def test_cli_check_web_accepts_long_video_with_max_duration(self) -> None:
        long_mkv = self.root / "long_movie.mkv"
        long_mkv.write_bytes(b"fake-mkv")
        probe_payload = CommandResult(
            returncode=0,
            stdout=json.dumps(
                {
                    "format": {
                        "format_name": "matroska,webm",
                        "duration": "9300.0",
                        "size": "3000000000",
                    },
                    "streams": [
                        {
                            "index": 0,
                            "codec_type": "video",
                            "codec_name": "hevc",
                            "width": 1920,
                            "height": 1080,
                            "pix_fmt": "yuv420p",
                            "r_frame_rate": "24/1",
                            "avg_frame_rate": "24/1",
                        }
                    ],
                }
            ),
            stderr="",
        )
        cli = TranscodeCLI(
            runner=FakeCLIRunner({str(long_mkv): probe_payload}),
            configure_logging=False,
        )

        # Défaut 7200s -> rejeté (exit code 1)
        out_default = io.StringIO()
        with redirect_stdout(out_default):
            code_default = cli.run(["check-web", str(long_mkv), "--minutes", "200", "--json"])
        self.assertEqual(code_default, 1)

        # Avec --max-duration 18000 -> accepté pour transcodage
        out_long = io.StringIO()
        with redirect_stdout(out_long):
            code_long = cli.run(
                ["check-web", str(long_mkv), "--minutes", "200", "--max-duration", "18000", "--json"]
            )
        self.assertEqual(code_long, 0)
        parsed_long = json.loads(out_long.getvalue())
        self.assertEqual(parsed_long["segments"][0]["decision"]["action"], "transcode_video")


if __name__ == "__main__":
    unittest.main()
