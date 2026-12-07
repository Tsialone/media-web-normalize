from __future__ import annotations

import io
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from transcodage.api import create_app
from transcodage.config.settings import PipelineConfig
from transcodage.domain.media import (
    AudioTransform,
    CompatibilityMatrixReport,
    HealthReport,
    NormalizationAction,
    NormalizationPlan,
    NormalizationResult,
    VideoTransform,
)
from transcodage.infrastructure.media import SubprocessMediaRunner
from transcodage.worker.transcode_worker import TranscodeWorker


class _FastFakePipeline:
    """Pipeline simulé rapide pour valider la couche HTTP FastAPI."""

    def __init__(self, config: PipelineConfig, runner: object) -> None:
        self.config = config
        self.runner = runner

    def normalize(
        self,
        input_path: Path,
        output_path: Path | None = None,
        parts=None,
        job_id: str | None = None,
        cleanup: bool = True,
        split: bool = False,
        on_progress=None,
    ) -> NormalizationResult:
        if on_progress is not None:
            on_progress(50.0, "Normalisation HTTP test")
        assert output_path is not None
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"0123456789MP4DATA")
        return NormalizationResult(
            source_path=input_path,
            output_path=output_path,
            action=NormalizationAction.TRANSCODE_FULL,
            plan=NormalizationPlan(
                action=NormalizationAction.TRANSCODE_FULL,
                reasons=("API test",),
                video_transforms=(VideoTransform.YUV420P_BT709,),
                audio_transforms=(AudioTransform.AAC_ENCODE,),
                apply_faststart=True,
            ),
            input_size_bytes=input_path.stat().st_size,
            output_size_bytes=output_path.stat().st_size,
            output_health=HealthReport(is_healthy=True, has_video_stream=True),
            output_compatibility=CompatibilityMatrixReport(checks=()),
            elapsed_seconds=0.02,
        )


class FastAPIServiceTests(unittest.TestCase):
    """Tests fonctionnels de l'API REST FastAPI (Auth JWT, isolation, upload/download)."""

    def _create_config(self, root: Path, *, max_file_size_mb: int = 10) -> PipelineConfig:
        return PipelineConfig(
            default_api_inputs_dir=root / "api_inputs",
            default_output_dir=root / "outputs",
            default_segments_dir=root / "segments",
            database_url=f"sqlite:///{(root / 'api.db').as_posix()}",
            jwt_secret_key="api-test-secret-key",
            max_file_size_mb=max_file_size_mb,
            ffmpeg_preset="ultrafast",
        )

    def _register_and_login(self, client: TestClient, *, email: str, username: str, password: str) -> dict[str, str]:
        reg = client.post(
            "/auth/register",
            json={"email": email, "username": username, "password": password},
        )
        self.assertEqual(reg.status_code, 201, msg=reg.text)

        login = client.post(
            "/auth/login",
            json={"email": email, "password": password},
        )
        self.assertEqual(login.status_code, 200, msg=login.text)
        token = login.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def _wait_job_terminal(self, client: TestClient, headers: dict[str, str], job_id: str, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            res = client.get(f"/jobs/{job_id}", headers=headers)
            self.assertEqual(res.status_code, 200, msg=res.text)
            body = res.json()
            if body["status"] in {"completed", "failed", "rejected"}:
                return body
            time.sleep(0.05)
        self.fail(f"Job {job_id} did not finish within {timeout}s")

    def test_auth_lifecycle_and_protected_endpoints(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = create_app(
            self._create_config(Path(tmp.name)),
            worker_factory=lambda cfg, jobs, storage, runner: TranscodeWorker(
                cfg,
                jobs,
                storage,
                runner,
                poll_interval_seconds=0.05,
                pipeline_factory=lambda c, r: _FastFakePipeline(c, r),
            ),
        )

        with TestClient(app) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertTrue(health.json()["worker_running"])

            self.assertEqual(client.get("/auth/me").status_code, 401)
            self.assertEqual(client.get("/jobs").status_code, 401)
            self.assertEqual(
                client.get("/auth/me", headers={"Authorization": "Bearer bad.token.here"}).status_code,
                401,
            )

            headers = self._register_and_login(
                client,
                email="alice@example.com",
                username="alice",
                password="password-123",
            )
            dup = client.post(
                "/auth/register",
                json={"email": "alice@example.com", "username": "alice2", "password": "password-123"},
            )
            self.assertEqual(dup.status_code, 409)

            bad_login = client.post(
                "/auth/login",
                json={"email": "alice@example.com", "password": "wrong-password"},
            )
            self.assertEqual(bad_login.status_code, 401)

            me = client.get("/auth/me", headers=headers)
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["email"], "alice@example.com")
            self.assertEqual(me.json()["username"], "alice")

    def test_upload_validation_and_strict_owner_isolation_and_range_download(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = self._create_config(root, max_file_size_mb=1)
        app = create_app(
            config,
            worker_factory=lambda cfg, jobs, storage, runner: TranscodeWorker(
                cfg,
                jobs,
                storage,
                runner,
                poll_interval_seconds=0.05,
                pipeline_factory=lambda c, r: _FastFakePipeline(c, r),
            ),
        )

        with TestClient(app) as client:
            headers_a = self._register_and_login(
                client,
                email="usera@example.com",
                username="usera",
                password="secret-a",
            )
            headers_b = self._register_and_login(
                client,
                email="userb@example.com",
                username="userb",
                password="secret-b",
            )

            # Rejet fichier vide / options invalides / taille > 1 Mo
            empty_res = client.post(
                "/jobs",
                headers=headers_a,
                files={"file": ("empty.mkv", io.BytesIO(b""), "video/x-matroska")},
            )
            self.assertEqual(empty_res.status_code, 400)

            bad_device = client.post(
                "/jobs",
                headers=headers_a,
                data={"device": "tpu"},
                files={"file": ("clip.mkv", io.BytesIO(b"abc"), "video/x-matroska")},
            )
            self.assertEqual(bad_device.status_code, 400)

            oversize = client.post(
                "/jobs",
                headers=headers_a,
                files={"file": ("big.mkv", io.BytesIO(b"x" * (1024 * 1024 + 32)), "video/x-matroska")},
            )
            self.assertEqual(oversize.status_code, 413)

            # Upload valide utilisateur A
            create_res = client.post(
                "/jobs",
                headers=headers_a,
                data={"lang": "fra", "device": "cpu", "preset": "ultrafast", "crf": "23"},
                files={"file": ("demo_clip.mkv", io.BytesIO(b"raw-mkv-stream" * 20), "video/x-matroska")},
            )
            self.assertEqual(create_res.status_code, 202, msg=create_res.text)
            job_id = create_res.json()["job_id"]

            finished = self._wait_job_terminal(client, headers_a, job_id)
            self.assertEqual(finished["status"], "completed")
            self.assertEqual(finished["progress_percent"], 100.0)
            self.assertEqual(finished["download_url"], f"/jobs/{job_id}/download")

            # Isolation utilisateur B
            list_b = client.get("/jobs", headers=headers_b)
            self.assertEqual(list_b.status_code, 200)
            self.assertEqual(list_b.json()["total"], 0)
            self.assertEqual(client.get(f"/jobs/{job_id}", headers=headers_b).status_code, 403)
            self.assertEqual(client.get(f"/jobs/{job_id}/download", headers=headers_b).status_code, 403)
            self.assertEqual(client.delete(f"/jobs/{job_id}", headers=headers_b).status_code, 403)
            self.assertEqual(client.get("/jobs/missing-id", headers=headers_a).status_code, 404)

            # Téléchargement complet & HTTP Range pour A
            full_dl = client.get(f"/jobs/{job_id}/download", headers=headers_a)
            self.assertEqual(full_dl.status_code, 200)
            self.assertEqual(full_dl.content, b"0123456789MP4DATA")

            range_dl = client.get(
                f"/jobs/{job_id}/download",
                headers={**headers_a, "Range": "bytes=0-9"},
            )
            self.assertEqual(range_dl.status_code, 206)
            self.assertEqual(range_dl.content, b"0123456789")

            # Suppression par propriétaire A
            del_res = client.delete(f"/jobs/{job_id}", headers=headers_a)
            self.assertEqual(del_res.status_code, 204)
            self.assertEqual(client.get(f"/jobs/{job_id}", headers=headers_a).status_code, 404)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe are required for real API integration test",
    )
    def test_end_to_end_real_ffmpeg_via_api(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        runner = SubprocessMediaRunner()

        src_mkv = root / "real_api.mkv"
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

        app = create_app(self._create_config(root), runner=runner)
        with TestClient(app) as client:
            headers = self._register_and_login(
                client,
                email="real@example.com",
                username="realuser",
                password="real-password",
            )
            with src_mkv.open("rb") as handle:
                up = client.post(
                    "/jobs",
                    headers=headers,
                    data={"lang": "fra", "device": "cpu", "preset": "ultrafast"},
                    files={"file": ("real_api.mkv", handle, "video/x-matroska")},
                )
            self.assertEqual(up.status_code, 202, msg=up.text)
            job_id = up.json()["job_id"]

            done = self._wait_job_terminal(client, headers, job_id, timeout=15.0)
            self.assertEqual(done["status"], "completed", msg=done)
            self.assertEqual(done["web_score_percent"], 100.0)

            dl = client.get(f"/jobs/{job_id}/download", headers=headers)
            self.assertEqual(dl.status_code, 200)
            self.assertGreater(len(dl.content), 1000)
            self.assertIn(b"ftyp", dl.content[:64])

            self.assertEqual(client.delete(f"/jobs/{job_id}", headers=headers).status_code, 204)


if __name__ == "__main__":
    unittest.main()
