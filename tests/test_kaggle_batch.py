from __future__ import annotations

import base64
import configparser
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

_ROOT_DIR = Path(__file__).resolve().parents[1]
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from scripts.kaggle_batch import (
    BatchConfig,
    BatchRunnerError,
    CommandOutput,
    DriveVideoEntry,
    KaggleDriveBatchRunner,
    _default_executor,
    default_batch_log_path,
    normalize_rclone_conf_text,
    parse_batch_log,
    resolve_rclone_config,
)


class _FakeExecutor:
    """Simule rclone et main.py normalize sans exécuter de processus externe."""

    def __init__(
        self,
        *,
        source_items: list[dict[str, object]],
        dest_items: list[dict[str, object]] | None = None,
        remote_state_lines: list[str] | None = None,
        fail_normalize_for: set[str] | None = None,
    ) -> None:
        self.source_items = source_items
        self.dest_items = dest_items or []
        self.remote_state_lines = remote_state_lines or []
        self.fail_normalize_for = fail_normalize_for or set()
        self.commands: list[list[str]] = []
        self.uploaded_files: dict[str, bytes] = {}

    def __call__(self, cmd: Sequence[str]) -> CommandOutput:
        cmd_list = list(cmd)
        self.commands.append(cmd_list)

        if cmd_list[0] == "rclone":
            # rclone --config <path> <subcommand> ...
            sub = cmd_list[3]
            if sub == "lsd":
                return CommandOutput(returncode=0)
            if sub == "mkdir":
                return CommandOutput(returncode=0)
            if sub == "lsjson":
                target = cmd_list[-1]
                if target.endswith(":src"):
                    return CommandOutput(returncode=0, stdout=json.dumps(self.source_items))
                return CommandOutput(returncode=0, stdout=json.dumps(self.dest_items))
            if sub == "copyto":
                src, dst = cmd_list[4], cmd_list[5]
                if src.startswith("gdrive:dst/.log_") and not Path(src).is_file():
                    return CommandOutput(returncode=1, stderr="not found")
                if src.endswith("_batch_status.jsonl") and not Path(src).is_file():
                    if not self.remote_state_lines:
                        return CommandOutput(returncode=1, stderr="not found")
                    Path(dst).parent.mkdir(parents=True, exist_ok=True)
                    Path(dst).write_text("\n".join(self.remote_state_lines) + "\n", encoding="utf-8")
                    return CommandOutput(returncode=0)
                if src.startswith("gdrive:src/"):
                    Path(dst).parent.mkdir(parents=True, exist_ok=True)
                    Path(dst).write_bytes(b"source-video-bytes")
                    return CommandOutput(returncode=0)
                if dst.startswith("gdrive:dst/"):
                    self.uploaded_files[dst] = Path(src).read_bytes()
                    return CommandOutput(returncode=0)
            return CommandOutput(returncode=1, stderr=f"unexpected rclone call: {cmd_list}")

        # Appel CLI main.py normalize
        input_path = Path(cmd_list[3])
        out_idx = cmd_list.index("-o") + 1
        output_path = Path(cmd_list[out_idx])
        if input_path.name in self.fail_normalize_for:
            return CommandOutput(returncode=1, stderr="corrupted media")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"normalized-mp4-bytes")
        return CommandOutput(returncode=0, stdout='{"action": "transcode_full"}')


class KaggleBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.root = Path(self.tmp_dir.name)
        self.work_dir = self.root / "work"
        self.log_file = self.root / ".log_src"
        self.conf_file = self.root / "rclone.conf"
        self.conf_file.write_text("[gdrive]\ntype = drive\n", encoding="utf-8")

    def test_default_batch_log_path_lives_in_scripts(self) -> None:
        log_path = default_batch_log_path("Mes/Videos 2026")
        self.assertEqual(log_path.parent, _ROOT_DIR / "scripts")
        self.assertEqual(log_path.name, ".log_Mes_Videos_2026")
        self.assertEqual(default_batch_log_path("./autre/animations").name, ".log_autre_animations")

    def test_missing_section_error_includes_available_remotes_hint(self) -> None:
        def fake_exec(cmd: Sequence[str]) -> CommandOutput:
            cmd_list = list(cmd)
            if cmd_list[3] == "lsd":
                return CommandOutput(
                    returncode=1,
                    stderr="CRITICAL: didn't find section in config file (\"gdrive\")",
                )
            if cmd_list[3] == "listremotes":
                return CommandOutput(returncode=0, stdout="mon_drive:\n")
            return CommandOutput(returncode=0)

        config = BatchConfig(
            remote="gdrive",
            source_dir="./autre/animations",
            upload_dir="out_anim",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
        )
        runner = KaggleDriveBatchRunner(config, executor=fake_exec, log_fn=lambda _: None)
        with self.assertRaises(BatchRunnerError) as ctx:
            runner.connect()
        self.assertIn("mon_drive", str(ctx.exception))
        self.assertIn("gdrive:autre/animations", str(ctx.exception))

    def test_output_rel_path_avoids_double_extension_by_default(self) -> None:
        mkv = DriveVideoEntry(rel_path="sub/film.mkv", size_bytes=1024)
        mp4 = DriveVideoEntry(rel_path="sub/David.mp4", size_bytes=1024)
        self.assertEqual(mkv.output_rel_path, "sub/film.mp4")
        self.assertEqual(mp4.output_rel_path, "sub/David.mp4")
        self.assertEqual(mkv.legacy_output_rel_path, "sub/film.mkv.mp4")

    def test_resolve_rclone_config_supports_kaggle_secret(self) -> None:
        resolved = resolve_rclone_config(
            None,
            self.work_dir,
            secret_reader=lambda name: "[gdrive]\ntype = drive\n" if name == "RCLONE_CONF" else None,
        )
        self.assertTrue(resolved.is_file())
        self.assertIn("[gdrive]", resolved.read_text(encoding="utf-8"))

    def test_normalize_rclone_conf_repairs_flattened_single_line_and_base64(self) -> None:
        flattened = (
            '[gdrive_jellyfin] type = drive client_id = dummy-id '
            'client_secret = dummy-secret scope = drive '
            'token = {"access_token":"tok123","token_type":"Bearer","expires_in":3599} '
            'team_drive ='
        )
        repaired = normalize_rclone_conf_text(flattened)
        parser = configparser.ConfigParser()
        parser.read_string(repaired)
        self.assertIn("gdrive_jellyfin", parser.sections())
        self.assertEqual(parser["gdrive_jellyfin"]["type"], "drive")
        self.assertEqual(parser["gdrive_jellyfin"]["client_id"], "dummy-id")
        self.assertIn('"access_token":"tok123"', parser["gdrive_jellyfin"]["token"])
        self.assertEqual(parser["gdrive_jellyfin"]["team_drive"], "")

        encoded = base64.b64encode(repaired.encode("utf-8")).decode("ascii")
        self.assertEqual(normalize_rclone_conf_text(encoded), repaired)

    def test_resolve_rclone_config_missing_explicit_raises(self) -> None:
        with self.assertRaises(BatchRunnerError):
            resolve_rclone_config(self.root / "missing.conf", self.work_dir)

    def test_full_batch_flow_and_local_cleanup(self) -> None:
        executor = _FakeExecutor(
            source_items=[
                {"Path": "sub/film.mkv", "Size": 1000, "ID": "1"},
                {"Path": "sub/film.avi", "Size": 2000, "ID": "2"},
                {"Path": "solo.mkv", "Size": 1200, "ID": "2b"},
                {"Path": "done.mov", "Size": 1500, "ID": "3"},
                {"Path": "huge.mp4", "Size": 9 * 1024 * 1024 * 1024, "ID": "4"},
                {"Path": "notes.txt", "Size": 100, "ID": "5"},
            ],
            dest_items=[
                {"Path": "done.mov.mp4", "Size": 800},
            ],
        )
        config = BatchConfig(
            remote="gdrive",
            source_dir="src",
            upload_dir="dst",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        summary = runner.run()

        self.assertEqual(summary.total_found, 5)
        self.assertEqual(summary.skipped_existing, 1)
        self.assertEqual(summary.skipped_too_large, 1)
        self.assertEqual(summary.succeeded, 3)
        self.assertEqual(summary.failed, 0)

        self.assertIn("gdrive:dst/sub/film [avi].mp4", executor.uploaded_files)
        self.assertIn("gdrive:dst/sub/film [mkv].mp4", executor.uploaded_files)
        self.assertIn("gdrive:dst/solo.mp4", executor.uploaded_files)

        # Vérifie que les options CLI demandées (--device auto, --lang fra, --threads 4) sont passées
        cli_calls = [c for c in executor.commands if "normalize" in c]
        self.assertEqual(len(cli_calls), 3)
        for call in cli_calls:
            self.assertIn("--device", call)
            self.assertEqual(call[call.index("--device") + 1], "auto")
            self.assertIn("--lang", call)
            self.assertEqual(call[call.index("--lang") + 1], "fra")
            self.assertIn("--threads", call)
            self.assertEqual(call[call.index("--threads") + 1], "4")
            self.assertIn("--max-duration", call)
            self.assertEqual(call[call.index("--max-duration") + 1], "18000")
            self.assertIn("--timeout", call)
            self.assertEqual(call[call.index("--timeout") + 1], "14400")
            self.assertIn("--no-log-file", call)

        # Aucun fichier temporaire restant dans in/ et out/, et aucun delete sur Drive
        self.assertEqual(list((self.work_dir / "in").rglob("*")), [])
        self.assertEqual(list((self.work_dir / "out").rglob("*")), [])
        rclone_subs = [c[3] for c in executor.commands if c[0] == "rclone"]
        self.assertNotIn("delete", rclone_subs)
        self.assertNotIn("deletefile", rclone_subs)

    def test_failed_video_is_recorded_cleaned_and_skipped_on_resume(self) -> None:
        executor = _FakeExecutor(
            source_items=[
                {"Path": "bad.mkv", "Size": 1000},
                {"Path": "good.mkv", "Size": 1000},
            ],
            remote_state_lines=[
                json.dumps({"rel_path": "already_bad.mkv", "status": "failed"}),
            ],
            fail_normalize_for={"bad.mkv"},
        )
        # Ajoute already_bad.mkv à la source pour vérifier qu'il est sauté via _batch_status.jsonl
        executor.source_items.append({"Path": "already_bad.mkv", "Size": 1000})

        config = BatchConfig(
            remote="gdrive",
            source_dir="src",
            upload_dir="dst",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        summary = runner.run()

        self.assertEqual(summary.skipped_failed, 1)
        self.assertEqual(summary.failed, 1)
        self.assertEqual(summary.succeeded, 1)
        self.assertEqual(list((self.work_dir / "in").rglob("*")), [])
        self.assertEqual(list((self.work_dir / "out").rglob("*")), [])

        log_text = self.log_file.read_text(encoding="utf-8")
        self.assertIn("[success]", log_text)
        self.assertIn("[error]", log_text)
        succ, err = parse_batch_log(log_text)
        self.assertIn("good.mkv", succ)
        self.assertIn("bad.mkv", err)
        self.assertIn("already_bad.mkv", err)
        self.assertIn("gdrive:dst/.log_src", executor.uploaded_files)

    def test_only_errors_filter_retries_error_entries_and_moves_to_success(self) -> None:
        self.log_file.write_text(
            "[success]\n"
            "done.mkv | output=done.mkv.mp4 | size=1000\n\n"
            "[error]\n"
            "retry_me.mkv | reason=network timeout\n",
            encoding="utf-8",
        )
        executor = _FakeExecutor(
            source_items=[
                {"Path": "done.mkv", "Size": 1000},
                {"Path": "retry_me.mkv", "Size": 1000},
                {"Path": "new_unseen.mkv", "Size": 1000},
            ],
        )
        config = BatchConfig(
            remote="gdrive",
            source_dir="src",
            upload_dir="dst",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
            only_errors=True,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        summary = runner.run()

        self.assertEqual(summary.succeeded, 1)
        self.assertEqual(summary.failed, 0)
        self.assertIn("gdrive:dst/retry_me.mp4", executor.uploaded_files)
        self.assertNotIn("gdrive:dst/new_unseen.mp4", executor.uploaded_files)

        succ, err = parse_batch_log(self.log_file.read_text(encoding="utf-8"))
        self.assertIn("retry_me.mkv", succ)
        self.assertNotIn("retry_me.mkv", err)

    def test_skips_entries_listed_in_success_log_even_if_moved_from_drive(self) -> None:
        self.log_file.write_text(
            "[success]\n"
            "moved_away.mkv | output=moved_away.mp4 | size=1000\n\n"
            "[error]\n",
            encoding="utf-8",
        )
        executor = _FakeExecutor(
            source_items=[
                {"Path": "moved_away.mkv", "Size": 1000},
                {"Path": "fresh.mkv", "Size": 1000},
            ],
            dest_items=[],  # absent de --upload-dir car déplacé ailleurs
        )
        config = BatchConfig(
            remote="gdrive",
            source_dir="src",
            upload_dir="dst",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        summary = runner.run()

        self.assertEqual(summary.skipped_existing, 1)
        self.assertEqual(summary.succeeded, 1)
        self.assertNotIn("gdrive:dst/moved_away.mp4", executor.uploaded_files)
        self.assertIn("gdrive:dst/fresh.mp4", executor.uploaded_files)

    def test_stops_gracefully_on_time_budget(self) -> None:
        ticks = iter([0.0, 40000.0])  # dépasse max_session_seconds dès la 1ère vidéo
        executor = _FakeExecutor(source_items=[{"Path": "a.mkv", "Size": 1000}])
        config = BatchConfig(
            remote="gdrive",
            source_dir="src",
            upload_dir="dst",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
            max_session_seconds=36000.0,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            clock=lambda: next(ticks),
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        summary = runner.run()
        self.assertTrue(summary.stopped_for_time_budget)
        self.assertEqual(summary.succeeded, 0)

    def test_default_executor_streams_stderr_and_captures_stdout(self) -> None:
        streamed: list[str] = []
        out = _default_executor(
            [
                sys.executable,
                "-c",
                "import sys; sys.stdout.write('ok-json'); sys.stderr.write('step-1\\nstep-2\\n')",
            ],
            stream_stderr=True,
            stderr_writer=streamed.append,
        )
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout, "ok-json")
        self.assertIn("step-1", "".join(streamed))
        self.assertIn("step-2", out.stderr)

    def test_rclone_transfer_includes_stats_flags(self) -> None:
        executor = _FakeExecutor(source_items=[{"Path": "clip.mkv", "Size": 1000}])
        config = BatchConfig(
            remote="gdrive",
            source_dir="src",
            upload_dir="dst",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        runner.run()
        copyto_calls = [
            c
            for c in executor.commands
            if c[0] == "rclone" and c[3] == "copyto" and "clip." in " ".join(c)
        ]
        self.assertEqual(len(copyto_calls), 2)
        for call in copyto_calls:
            self.assertIn("--stats", call)
            self.assertIn("--stats-one-line", call)

    def test_error_log_keeps_tail_when_stderr_exceeds_500_chars(self) -> None:
        long_info = "2026-12-09 08:47:55 | INFO | " + ("x" * 600)
        tail_error = "Erreur : Normalized output did not satisfy required web criteria: ['video.cfr']"

        class _LongFailExecutor(_FakeExecutor):
            def __call__(self, cmd):
                if len(cmd) >= 3 and cmd[2] == "normalize":
                    self.commands.append(list(cmd))
                    return CommandOutput(returncode=1, stdout="", stderr=f"{long_info}\n{tail_error}")
                return super().__call__(cmd)

        executor = _LongFailExecutor(source_items=[{"Path": "film.mkv", "Size": 1000}])
        config = BatchConfig(
            remote="gdrive",
            source_dir="src",
            upload_dir="dst",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        summary = runner.run()
        self.assertEqual(summary.failed, 1)
        log_text = self.log_file.read_text(encoding="utf-8")
        self.assertIn(tail_error, log_text)

    def test_excludes_upload_subdir_and_cleans_output_names(self) -> None:
        from scripts.kaggle_batch import clean_video_output_rel_path

        self.assertEqual(
            clean_video_output_rel_path("sub/movie.mkv.mp4"),
            "sub/movie.mp4",
        )
        self.assertEqual(
            clean_video_output_rel_path("movie_weboptimized.mkv"),
            "movie.mp4",
        )
        self.assertEqual(
            clean_video_output_rel_path("movie.optimized.2026.mp4"),
            "movie.2026.mp4",
        )

        class _SubdirExecutor(_FakeExecutor):
            def __call__(self, cmd):
                cmd_list = list(cmd)
                if cmd_list[0] == "rclone" and cmd_list[3] == "lsjson":
                    if cmd_list[-1].endswith(":autre/film/brutes"):
                        return CommandOutput(returncode=0, stdout=json.dumps(self.source_items))
                    return CommandOutput(returncode=0, stdout=json.dumps(self.dest_items))
                if cmd_list[0] == "rclone" and cmd_list[3] == "copyto":
                    src, dst = cmd_list[4], cmd_list[5]
                    if src.startswith("gdrive:autre/film/brutes/") and not src.endswith((".log_autre_film_brutes", "_batch_status.jsonl")):
                        Path(dst).parent.mkdir(parents=True, exist_ok=True)
                        Path(dst).write_bytes(b"source-video-bytes")
                        return CommandOutput(returncode=0)
                    if dst.startswith("gdrive:autre/film/brutes/transcoded/"):
                        self.uploaded_files[dst] = Path(src).read_bytes()
                        return CommandOutput(returncode=0)
                    if src.endswith((".log_autre_film_brutes", "_batch_status.jsonl")) and not Path(src).is_file():
                        return CommandOutput(returncode=1, stderr="not found")
                return super().__call__(cmd)

        executor = _SubdirExecutor(
            source_items=[
                {"Path": "film_weboptimized.mkv", "Size": 1000},
                {"Path": "transcoded/already.mp4", "Size": 1000},
            ],
            dest_items=[],
        )
        config = BatchConfig(
            remote="gdrive",
            source_dir="autre/film/brutes",
            upload_dir="autre/film/brutes/transcoded",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        summary = runner.run()
        self.assertEqual(summary.total_found, 1)
        self.assertEqual(summary.succeeded, 1)
        self.assertIn("gdrive:autre/film/brutes/transcoded/film.mp4", executor.uploaded_files)
        self.assertNotIn(
            "gdrive:autre/film/brutes/transcoded/transcoded/already.mp4",
            executor.uploaded_files,
        )

    def test_skips_variant_extension_when_same_movie_in_success_log(self) -> None:
        self.log_file.write_text(
            "[success]\n"
            "After.The.Sunset.2004.mkv | output=After.The.Sunset.2004.mp4 | size=3000\n\n"
            "[error]\n",
            encoding="utf-8",
        )
        executor = _FakeExecutor(
            source_items=[
                {"Path": "After.The.Sunset.2004.mkv", "Size": 3000},
                {"Path": "After.The.Sunset.2004.mp4", "Size": 2200},
            ],
            dest_items=[],
        )
        config = BatchConfig(
            remote="gdrive",
            source_dir="src",
            upload_dir="dst",
            work_dir=self.work_dir,
            log_file=self.log_file,
            rclone_conf=self.conf_file,
        )
        runner = KaggleDriveBatchRunner(
            config,
            executor=executor,
            disk_free_fn=lambda _: 50 * 1024 * 1024 * 1024,
            log_fn=lambda _: None,
        )
        summary = runner.run()
        self.assertEqual(summary.skipped_existing, 2)
        self.assertEqual(summary.succeeded, 0)
        self.assertEqual(executor.uploaded_files, {})


if __name__ == "__main__":
    unittest.main()
