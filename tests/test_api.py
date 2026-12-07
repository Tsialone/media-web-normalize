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
            res = client.get(f"/jobs/transcodes/{job_id}", headers=headers)
            self.assertEqual(res.status_code, 200, msg=res.text)
            body = res.json()
            if body["status"] in {"completed", "failed", "rejected"}:
                return body
            time.sleep(0.05)
        self.fail(f"Job {job_id} did not finish within {timeout}s")

    def _upload_via_chunked_api(
        self,
        client: TestClient,
        headers: dict[str, str],
        *,
        filename: str,
        payload: bytes,
        lang: str | None = None,
        device: str = "cpu",
        preset: str = "veryfast",
        crf: int = 23,
    ) -> str:
        init_res = client.post(
            "/jobs/transcodes",
            headers=headers,
            json={
                "filename": filename,
                "lang": lang,
                "device": device,
                "preset": preset,
                "crf": crf,
            },
        )
        self.assertEqual(init_res.status_code, 201, msg=init_res.text)
        job_id = init_res.json()["job_id"]

        chunk_res = client.put(
            f"/jobs/transcodes/{job_id}/chunks?offset=0",
            headers={**headers, "Content-Type": "application/octet-stream"},
            content=payload,
        )
        self.assertEqual(chunk_res.status_code, 200, msg=chunk_res.text)

        commit_res = client.post(f"/jobs/transcodes/{job_id}/commit", headers=headers)
        self.assertEqual(commit_res.status_code, 202, msg=commit_res.text)
        return job_id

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
            self.assertEqual(client.get("/jobs/transcodes").status_code, 401)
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

            # Rejet options invalides / commit vide / taille > 1 Mo
            bad_device = client.post(
                "/jobs/transcodes",
                headers=headers_a,
                json={"filename": "clip.mkv", "device": "tpu"},
            )
            self.assertEqual(bad_device.status_code, 400)

            empty_init = client.post(
                "/jobs/transcodes",
                headers=headers_a,
                json={"filename": "empty.mkv"},
            )
            self.assertEqual(empty_init.status_code, 201)
            empty_commit = client.post(
                f"/jobs/transcodes/{empty_init.json()['job_id']}/commit",
                headers=headers_a,
            )
            self.assertEqual(empty_commit.status_code, 400)

            big_init = client.post(
                "/jobs/transcodes",
                headers=headers_a,
                json={"filename": "big.mkv"},
            )
            self.assertEqual(big_init.status_code, 201)
            oversize = client.put(
                f"/jobs/transcodes/{big_init.json()['job_id']}/chunks",
                headers=headers_a,
                content=b"x" * (1024 * 1024 + 32),
            )
            self.assertEqual(oversize.status_code, 413)

            # Upload valide utilisateur A
            job_id = self._upload_via_chunked_api(
                client,
                headers_a,
                filename="demo_clip.mkv",
                payload=b"raw-mkv-stream" * 20,
                lang="fra",
                device="cpu",
                preset="ultrafast",
                crf=23,
            )

            finished = self._wait_job_terminal(client, headers_a, job_id)
            self.assertEqual(finished["status"], "completed")
            self.assertEqual(finished["progress_percent"], 100.0)
            self.assertEqual(finished["download_url"], f"/jobs/transcodes/{job_id}/download")

            # Isolation utilisateur B
            list_b = client.get("/jobs/transcodes", headers=headers_b)
            self.assertEqual(list_b.status_code, 200)
            self.assertEqual(list_b.json()["total"], 0)
            self.assertEqual(client.get(f"/jobs/transcodes/{job_id}", headers=headers_b).status_code, 403)
            self.assertEqual(client.get(f"/jobs/transcodes/{job_id}/download", headers=headers_b).status_code, 403)
            self.assertEqual(client.delete(f"/jobs/transcodes/{job_id}", headers=headers_b).status_code, 403)
            self.assertEqual(client.get("/jobs/transcodes/missing-id", headers=headers_a).status_code, 404)

            # Téléchargement complet & HTTP Range pour A
            full_dl = client.get(f"/jobs/transcodes/{job_id}/download", headers=headers_a)
            self.assertEqual(full_dl.status_code, 200)
            self.assertEqual(full_dl.content, b"0123456789MP4DATA")

            range_dl = client.get(
                f"/jobs/transcodes/{job_id}/download",
                headers={**headers_a, "Range": "bytes=0-9"},
            )
            self.assertEqual(range_dl.status_code, 206)
            self.assertEqual(range_dl.content, b"0123456789")

            # Suppression par propriétaire A
            del_res = client.delete(f"/jobs/transcodes/{job_id}", headers=headers_a)
            self.assertEqual(del_res.status_code, 204)
            self.assertEqual(client.get(f"/jobs/transcodes/{job_id}", headers=headers_a).status_code, 404)

    def test_httponly_cookie_auth_logout_and_cors_for_react(self) -> None:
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
            # Préflight CORS React Vite autorisé vs origine non autorisée
            preflight_ok = client.options(
                "/jobs/transcodes",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": "POST",
                },
            )
            self.assertEqual(preflight_ok.status_code, 200)
            self.assertEqual(
                preflight_ok.headers.get("access-control-allow-origin"),
                "http://localhost:5173",
            )
            self.assertEqual(
                preflight_ok.headers.get("access-control-allow-credentials"),
                "true",
            )

            preflight_bad = client.options(
                "/jobs/transcodes",
                headers={
                    "Origin": "https://evil.example",
                    "Access-Control-Request-Method": "POST",
                },
            )
            self.assertIsNone(preflight_bad.headers.get("access-control-allow-origin"))

            # Register + login pose le cookie HttpOnly dans le client
            reg = client.post(
                "/auth/register",
                json={
                    "email": "react@example.com",
                    "username": "reactdev",
                    "password": "react-password",
                },
            )
            self.assertEqual(reg.status_code, 201)

            login = client.post(
                "/auth/login",
                json={"email": "react@example.com", "password": "react-password"},
            )
            self.assertEqual(login.status_code, 200)
            set_cookie = login.headers.get("set-cookie", "")
            self.assertIn("transcodage_access_token=", set_cookie)
            self.assertIn("HttpOnly", set_cookie)

            # Aucun header Authorization : fonctionne uniquement via le cookie HttpOnly
            me = client.get("/auth/me")
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["email"], "react@example.com")

            job_id = self._upload_via_chunked_api(
                client,
                {},
                filename="react_clip.mkv",
                payload=b"video-bytes" * 10,
            )

            finished = self._wait_job_terminal(client, {}, job_id)
            self.assertEqual(finished["status"], "completed")

            stream_range = client.get(
                f"/jobs/transcodes/{job_id}/download",
                headers={"Range": "bytes=0-4"},
            )
            self.assertEqual(stream_range.status_code, 206)
            self.assertEqual(stream_range.content, b"01234")

            self.assertEqual(client.delete(f"/jobs/transcodes/{job_id}").status_code, 204)

            # Déconnexion supprime le cookie HttpOnly
            logout = client.post("/auth/logout")
            self.assertEqual(logout.status_code, 200)
            self.assertTrue(logout.json()["logged_out"])
            self.assertEqual(client.get("/auth/me").status_code, 401)

    def test_chunked_streaming_upload_init_chunks_commit_and_overflow(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = create_app(
            self._create_config(Path(tmp.name), max_file_size_mb=1),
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
            headers = self._register_and_login(
                client,
                email="chunk@example.com",
                username="chunkuser",
                password="chunk-password",
            )

            init_res = client.post(
                "/jobs/transcodes",
                headers=headers,
                json={"filename": "huge_movie.mkv", "lang": "fra", "device": "cpu"},
            )
            self.assertEqual(init_res.status_code, 201, msg=init_res.text)
            job_id = init_res.json()["job_id"]
            self.assertEqual(init_res.json()["status"], "uploading")

            # Commit vide refusé (400)
            empty_commit = client.post(f"/jobs/transcodes/{job_id}/commit", headers=headers)
            self.assertEqual(empty_commit.status_code, 400)

            # Envoi par morceaux binaires directs
            c1 = client.put(
                f"/jobs/transcodes/{job_id}/chunks?offset=0",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"chunk-one-",
            )
            self.assertEqual(c1.status_code, 200, msg=c1.text)
            self.assertEqual(c1.json()["received_bytes"], 10)

            bad_offset = client.put(
                f"/jobs/transcodes/{job_id}/chunks?offset=999",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"ignored",
            )
            self.assertEqual(bad_offset.status_code, 409)

            c2 = client.put(
                f"/jobs/transcodes/{job_id}/chunks?offset=10",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"chunk-two",
            )
            self.assertEqual(c2.status_code, 200)
            self.assertEqual(c2.json()["received_bytes"], 19)

            commit_res = client.post(f"/jobs/transcodes/{job_id}/commit", headers=headers)
            self.assertEqual(commit_res.status_code, 202, msg=commit_res.text)
            self.assertEqual(commit_res.json()["status"], "pending")
            self.assertEqual(commit_res.json()["input_size_bytes"], 19)

            # Rejet si on essaie d'ajouter un chunk après commit (409)
            after_commit = client.put(
                f"/jobs/transcodes/{job_id}/chunks",
                headers=headers,
                content=b"extra",
            )
            self.assertEqual(after_commit.status_code, 409)

            done = self._wait_job_terminal(client, headers, job_id)
            self.assertEqual(done["status"], "completed")

            # Dépassement taille max (1 Mo) sur un nouvel upload chunké -> 413
            init_big = client.post(
                "/jobs/transcodes",
                headers=headers,
                json={"filename": "too_big.mkv"},
            )
            big_id = init_big.json()["job_id"]
            overflow = client.put(
                f"/jobs/transcodes/{big_id}/chunks",
                headers=headers,
                content=b"x" * (1024 * 1024 + 64),
            )
            self.assertEqual(overflow.status_code, 413)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe are required for media inspection API tests",
    )
    def test_media_inspections_health_matrix_plan_and_job_inspect(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = self._create_config(root, max_file_size_mb=5)
        runner = SubprocessMediaRunner()

        src_mkv = root / "inspect_src.mkv"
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
        mkv_bytes = src_mkv.read_bytes()

        app = create_app(config, runner=runner)
        with TestClient(app) as client:
            # Accès non authentifié refusé
            self.assertEqual(
                client.post(
                    "/media/inspections/health",
                    files={"file": ("clip.mkv", io.BytesIO(mkv_bytes), "video/x-matroska")},
                ).status_code,
                401,
            )

            headers = self._register_and_login(
                client,
                email="inspect@example.com",
                username="inspectuser",
                password="inspect-password",
            )
            headers_other = self._register_and_login(
                client,
                email="other_inspect@example.com",
                username="otherinspect",
                password="other-password",
            )

            # 1. Check health rapide sur média sain et corrompu
            ok_health = client.post(
                "/media/inspections/health",
                headers=headers,
                files={"file": ("clip.mkv", io.BytesIO(mkv_bytes), "video/x-matroska")},
            )
            self.assertEqual(ok_health.status_code, 200, msg=ok_health.text)
            self.assertTrue(ok_health.json()["is_healthy"])
            self.assertTrue(ok_health.json()["has_video_stream"])

            bad_inspect = client.post(
                "/media/inspections",
                headers=headers,
                files={"file": ("fake.mp4", io.BytesIO(b"not-a-real-mp4-header"), "video/mp4")},
            )
            self.assertEqual(bad_inspect.status_code, 200, msg=bad_inspect.text)
            bad_body = bad_inspect.json()
            self.assertFalse(bad_body["health"]["is_healthy"])
            self.assertIsNone(bad_body["compatibility_matrix"])
            self.assertEqual(bad_body["normalization_plan"]["action"], "reject")

            # 2. Inspection complète (santé + profil + matrice Web + décision) sur upload MKV
            full_inspect = client.post(
                "/media/inspections",
                headers=headers,
                data={"lang": "fra"},
                files={"file": ("clip.mkv", io.BytesIO(mkv_bytes), "video/x-matroska")},
            )
            self.assertEqual(full_inspect.status_code, 200, msg=full_inspect.text)
            body = full_inspect.json()
            self.assertTrue(body["health"]["is_healthy"])
            self.assertEqual(body["profile"]["video"]["codec_name"], "h264")
            self.assertIn("checks", body["compatibility_matrix"])
            self.assertGreater(len(body["compatibility_matrix"]["checks"]), 5)
            self.assertEqual(body["normalization_plan"]["action"], "transcode_video")

            # Tous les dossiers temporaires d'inspection doivent être purgés
            self.assertEqual(list(config.default_api_inputs_dir.glob("health-*")), [])
            self.assertEqual(list(config.default_api_inputs_dir.glob("inspect-*")), [])

            # 3. Inspection d'un job existant AVANT commit (source) puis APRÈS completion (output)
            init_res = client.post(
                "/jobs/transcodes",
                headers=headers,
                json={"filename": "clip.mkv", "lang": "fra", "preset": "ultrafast"},
            )
            self.assertEqual(init_res.status_code, 201)
            job_id = init_res.json()["job_id"]

            chunk_res = client.put(
                f"/jobs/transcodes/{job_id}/chunks?offset=0",
                headers=headers,
                content=mkv_bytes,
            )
            self.assertEqual(chunk_res.status_code, 200)

            # Autre utilisateur -> 403 ; cible invalide -> 400
            self.assertEqual(
                client.post(f"/media/inspections/jobs/{job_id}", headers=headers_other).status_code,
                403,
            )
            self.assertEqual(
                client.post(
                    f"/media/inspections/jobs/{job_id}?target=invalid",
                    headers=headers,
                ).status_code,
                400,
            )

            pre_commit = client.post(f"/media/inspections/jobs/{job_id}", headers=headers)
            self.assertEqual(pre_commit.status_code, 200, msg=pre_commit.text)
            self.assertEqual(pre_commit.json()["target_kind"], "job_source")
            self.assertEqual(pre_commit.json()["normalization_plan"]["action"], "transcode_video")

            self.assertEqual(
                client.post(f"/jobs/transcodes/{job_id}/commit", headers=headers).status_code,
                202,
            )
            done = self._wait_job_terminal(client, headers, job_id, timeout=15.0)
            self.assertEqual(done["status"], "completed")

            post_complete = client.post(f"/media/inspections/jobs/{job_id}", headers=headers)
            self.assertEqual(post_complete.status_code, 200, msg=post_complete.text)
            post_body = post_complete.json()
            self.assertEqual(post_body["target_kind"], "job_output")
            self.assertEqual(post_body["compatibility_matrix"]["score_percent"], 100.0)
            self.assertEqual(post_body["normalization_plan"]["action"], "copy_as_is")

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
            job_id = self._upload_via_chunked_api(
                client,
                headers,
                filename="real_api.mkv",
                payload=src_mkv.read_bytes(),
                lang="fra",
                device="cpu",
                preset="ultrafast",
            )

            done = self._wait_job_terminal(client, headers, job_id, timeout=15.0)
            self.assertEqual(done["status"], "completed", msg=done)
            self.assertEqual(done["web_score_percent"], 100.0)

            dl = client.get(f"/jobs/transcodes/{job_id}/download", headers=headers)
            self.assertEqual(dl.status_code, 200)
            self.assertGreater(len(dl.content), 1000)
            self.assertIn(b"ftyp", dl.content[:64])

            self.assertEqual(client.delete(f"/jobs/transcodes/{job_id}", headers=headers).status_code, 204)


if __name__ == "__main__":
    unittest.main()
