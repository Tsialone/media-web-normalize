from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import unittest

from fastapi.testclient import TestClient

from transcodage.api import create_app
from transcodage.config.settings import PipelineConfig
from transcodage.infrastructure.media import SubprocessMediaRunner


class _CountingMediaRunner(SubprocessMediaRunner):
    """Enveloppe SubprocessMediaRunner pour compter les invocations FFmpeg/FFprobe."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def run_ffprobe(self, args: list[str], *, timeout_seconds: int = 30):
        self.calls += 1
        return super().run_ffprobe(args, timeout_seconds=timeout_seconds)

    def run_ffmpeg(self, args: list[str], *, timeout_seconds: int = 120):
        self.calls += 1
        return super().run_ffmpeg(args, timeout_seconds=timeout_seconds)


class FastAPIServiceTests(unittest.TestCase):
    """Tests fonctionnels de l'API REST FastAPI (System, Auth JWT/Cookie, Files)."""

    def _create_config(self, root: Path, *, max_file_size_mb: int = 10) -> PipelineConfig:
        return PipelineConfig(
            default_api_inputs_dir=root / "api_inputs",
            default_files_dir=root / "files",
            default_output_dir=root / "outputs",
            default_segments_dir=root / "segments",
            database_url=f"sqlite:///{(root / 'api.db').as_posix()}",
            jwt_secret_key="api-test-secret-key",
            max_file_size_mb=max_file_size_mb,
            ffmpeg_preset="ultrafast",
        )

    def _register_and_login(
        self,
        client: TestClient,
        *,
        email: str,
        username: str,
        password: str,
    ) -> dict[str, str]:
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

    def _upload_file(
        self,
        client: TestClient,
        headers: dict[str, str],
        *,
        filename: str,
        payload: bytes,
        file_type: str | None = None,
        mime_type: str | None = None,
    ) -> dict:
        init_body: dict[str, object] = {"filename": filename}
        if file_type is not None:
            init_body["type"] = file_type
        if mime_type is not None:
            init_body["mime_type"] = mime_type

        init_res = client.post("/files", headers=headers, json=init_body)
        self.assertEqual(init_res.status_code, 201, msg=init_res.text)
        file_id = init_res.json()["file_id"]

        chunk_res = client.put(
            f"/files/{file_id}/chunks?offset=0",
            headers={**headers, "Content-Type": "application/octet-stream"},
            content=payload,
        )
        self.assertEqual(chunk_res.status_code, 200, msg=chunk_res.text)

        commit_res = client.post(f"/files/{file_id}/commit", headers=headers)
        self.assertEqual(commit_res.status_code, 200, msg=commit_res.text)
        return commit_res.json()

    def test_auth_lifecycle_and_removed_endpoints(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = create_app(self._create_config(Path(tmp.name)))

        with TestClient(app) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertTrue(health.json()["worker_running"])

            self.assertEqual(client.get("/auth/me").status_code, 401)
            self.assertEqual(client.get("/files").status_code, 401)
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

            # Les anciens endpoints transcode-jobs et media-inspections sont supprimés de l'API HTTP
            self.assertEqual(client.get("/jobs/transcodes", headers=headers).status_code, 404)
            self.assertEqual(client.post("/jobs/transcodes", headers=headers, json={"file_id": "x"}).status_code, 404)
            self.assertEqual(client.post("/files/x/inspections", headers=headers).status_code, 404)
            self.assertEqual(client.post("/files/x/inspections/health", headers=headers).status_code, 404)
            self.assertEqual(client.post("/media/inspections", headers=headers).status_code, 404)

    def test_file_upload_types_isolation_range_download_and_delete(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        app = create_app(self._create_config(root, max_file_size_mb=1))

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

            # Upload d'une image + d'une vidéo sans transcodage automatique
            image_file = self._upload_file(
                client,
                headers_a,
                filename="poster.png",
                payload=b"\x89PNG\r\n\x1a\nfake-png-bytes",
            )
            self.assertEqual(image_file["type"], "image")
            self.assertEqual(image_file["status"], "ready")
            self.assertEqual(image_file["mime_type"], "image/png")

            payload = b"0123456789MKVDATA" * 10
            video_file = self._upload_file(
                client,
                headers_a,
                filename="demo_clip.mkv",
                payload=payload,
            )
            file_id = video_file["file_id"]
            self.assertEqual(video_file["type"], "video")
            self.assertEqual(video_file["role"], "upload")
            self.assertEqual(video_file["status"], "ready")
            self.assertIsNotNone(video_file["expires_at"])
            self.assertEqual(video_file["download_url"], f"/files/{file_id}/download")

            # Filtrage par type
            vid_list = client.get("/files?type=video", headers=headers_a)
            self.assertEqual(vid_list.status_code, 200)
            self.assertEqual(vid_list.json()["total"], 1)
            self.assertEqual(vid_list.json()["files"][0]["file_id"], file_id)

            all_list = client.get("/files", headers=headers_a)
            self.assertEqual(all_list.status_code, 200)
            self.assertEqual(all_list.json()["total"], 2)

            # Isolation stricte utilisateur B
            self.assertEqual(client.get("/files", headers=headers_b).json()["total"], 0)
            self.assertEqual(client.get(f"/files/{file_id}", headers=headers_b).status_code, 403)
            self.assertEqual(client.get(f"/files/{file_id}/download", headers=headers_b).status_code, 403)
            self.assertEqual(client.delete(f"/files/{file_id}", headers=headers_b).status_code, 403)
            self.assertEqual(client.get("/files/missing-id", headers=headers_a).status_code, 404)

            # Téléchargement complet & HTTP Range pour A
            full_dl = client.get(f"/files/{file_id}/download", headers=headers_a)
            self.assertEqual(full_dl.status_code, 200)
            self.assertEqual(full_dl.content, payload)

            range_dl = client.get(
                f"/files/{file_id}/download",
                headers={**headers_a, "Range": "bytes=0-9"},
            )
            self.assertEqual(range_dl.status_code, 206)
            self.assertEqual(range_dl.content, b"0123456789")

            # Suppression par A
            self.assertEqual(client.delete(f"/files/{file_id}", headers=headers_a).status_code, 204)
            self.assertEqual(client.get(f"/files/{file_id}", headers=headers_a).status_code, 404)

    def test_httponly_cookie_auth_logout_and_cors_for_react(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = create_app(self._create_config(Path(tmp.name)))

        with TestClient(app) as client:
            preflight_ok = client.options(
                "/files",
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
                "/files",
                headers={
                    "Origin": "https://evil.example",
                    "Access-Control-Request-Method": "POST",
                },
            )
            self.assertIsNone(preflight_bad.headers.get("access-control-allow-origin"))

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

            me = client.get("/auth/me")
            self.assertEqual(me.status_code, 200)

            uploaded = self._upload_file(
                client,
                {},
                filename="react_clip.mkv",
                payload=b"0123456789" * 5,
            )

            stream_range = client.get(
                f"/files/{uploaded['file_id']}/download",
                headers={"Range": "bytes=0-4"},
            )
            self.assertEqual(stream_range.status_code, 206)
            self.assertEqual(stream_range.content, b"01234")

            logout = client.post("/auth/logout")
            self.assertEqual(logout.status_code, 200)
            self.assertTrue(logout.json()["logged_out"])
            self.assertEqual(client.get("/auth/me").status_code, 401)

    def test_chunked_streaming_upload_init_chunks_commit_and_overflow(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = create_app(self._create_config(Path(tmp.name), max_file_size_mb=1))

        with TestClient(app) as client:
            headers = self._register_and_login(
                client,
                email="chunk@example.com",
                username="chunkuser",
                password="chunk-password",
            )

            init_res = client.post(
                "/files",
                headers=headers,
                json={"filename": "huge_movie.mkv", "type": "video"},
            )
            self.assertEqual(init_res.status_code, 201, msg=init_res.text)
            file_id = init_res.json()["file_id"]
            self.assertEqual(init_res.json()["status"], "uploading")

            # Commit vide refusé (400) et téléchargement avant commit refusé (409)
            self.assertEqual(
                client.post(f"/files/{file_id}/commit", headers=headers).status_code,
                400,
            )
            self.assertEqual(
                client.get(f"/files/{file_id}/download", headers=headers).status_code,
                409,
            )

            # Envoi par morceaux binaires directs
            c1 = client.put(
                f"/files/{file_id}/chunks?offset=0",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"chunk-one-",
            )
            self.assertEqual(c1.status_code, 200, msg=c1.text)
            self.assertEqual(c1.json()["received_bytes"], 10)

            bad_offset = client.put(
                f"/files/{file_id}/chunks?offset=999",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"ignored",
            )
            self.assertEqual(bad_offset.status_code, 409)

            c2 = client.put(
                f"/files/{file_id}/chunks?offset=10",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"chunk-two",
            )
            self.assertEqual(c2.status_code, 200)
            self.assertEqual(c2.json()["received_bytes"], 19)

            commit_res = client.post(f"/files/{file_id}/commit", headers=headers)
            self.assertEqual(commit_res.status_code, 200, msg=commit_res.text)
            self.assertEqual(commit_res.json()["status"], "ready")
            self.assertEqual(commit_res.json()["size_bytes"], 19)

            # Aucun chunk autorisé après commit (409)
            after_commit = client.put(
                f"/files/{file_id}/chunks",
                headers=headers,
                content=b"extra",
            )
            self.assertEqual(after_commit.status_code, 409)

            # Dépassement taille max (1 Mo) sur un nouvel upload chunké -> 413
            init_big = client.post(
                "/files",
                headers=headers,
                json={"filename": "too_big.mkv"},
            )
            big_id = init_big.json()["file_id"]
            overflow = client.put(
                f"/files/{big_id}/chunks",
                headers=headers,
                content=b"x" * (1024 * 1024 + 64),
            )
            self.assertEqual(overflow.status_code, 413)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe are required for file specifications caching tests",
    )
    def test_file_specifications_lazy_compute_db_cache_lang_and_refresh(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = self._create_config(root, max_file_size_mb=5)
        runner = _CountingMediaRunner()

        src_mkv = root / "spec_src.mkv"
        gen = SubprocessMediaRunner().run_ffmpeg(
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
            self.assertEqual(client.get("/files/some-id/specifications").status_code, 401)

            headers = self._register_and_login(
                client,
                email="specs_api@example.com",
                username="specsapi",
                password="specs-password",
            )
            headers_other = self._register_and_login(
                client,
                email="specs_other@example.com",
                username="specsother",
                password="other-password",
            )

            # Image rejetée (400) & fichier non commité rejeté (409)
            image = self._upload_file(
                client,
                headers,
                filename="cover.png",
                payload=b"\x89PNG\r\n\x1a\nfake",
            )
            self.assertEqual(
                client.get(f"/files/{image['file_id']}/specifications", headers=headers).status_code,
                400,
            )

            pending_init = client.post(
                "/files",
                headers=headers,
                json={"filename": "not_ready.mkv"},
            )
            self.assertEqual(
                client.get(
                    f"/files/{pending_init.json()['file_id']}/specifications",
                    headers=headers,
                ).status_code,
                409,
            )

            # Upload MKV dans /files
            uploaded = self._upload_file(
                client,
                headers,
                filename="clip.mkv",
                payload=mkv_bytes,
            )
            file_id = uploaded["file_id"]
            self.assertEqual(runner.calls, 0)

            self.assertEqual(
                client.get(f"/files/{file_id}/specifications", headers=headers_other).status_code,
                403,
            )

            # 1er GET : calcule via FFmpeg/FFprobe et stocke en base (`cached: False`)
            first = client.get(f"/files/{file_id}/specifications", headers=headers)
            self.assertEqual(first.status_code, 200, msg=first.text)
            first_body = first.json()
            self.assertFalse(first_body["cached"])
            self.assertTrue(first_body["health"]["is_healthy"])
            self.assertEqual(first_body["profile"]["video"]["codec_name"], "h264")
            self.assertGreater(len(first_body["compatibility_matrix"]["checks"]), 5)
            self.assertEqual(first_body["normalization_plan"]["action"], "transcode_video")
            self.assertGreater(runner.calls, 0)
            calls_after_first = runner.calls

            # 2e GET : lit directement la DB sans AUCUN appel FFmpeg/FFprobe (`cached: True`)
            second = client.get(f"/files/{file_id}/specifications", headers=headers)
            self.assertEqual(second.status_code, 200, msg=second.text)
            second_body = second.json()
            self.assertTrue(second_body["cached"])
            self.assertEqual(runner.calls, calls_after_first)
            self.assertEqual(second_body["normalization_plan"], first_body["normalization_plan"])

            # Changement de langue (`?lang=fra`) : recalcule et met à jour le cache DB
            with_lang = client.get(f"/files/{file_id}/specifications?lang=fra", headers=headers)
            self.assertEqual(with_lang.status_code, 200, msg=with_lang.text)
            self.assertFalse(with_lang.json()["cached"])
            self.assertEqual(with_lang.json()["preferred_audio_lang"], "fra")
            calls_after_lang = runner.calls
            self.assertGreater(calls_after_lang, calls_after_first)

            # Nouveau GET avec la même langue -> cache HIT (`cached: True`, 0 appel FFmpeg)
            with_lang_cached = client.get(
                f"/files/{file_id}/specifications?lang=fra",
                headers=headers,
            )
            self.assertEqual(with_lang_cached.status_code, 200)
            self.assertTrue(with_lang_cached.json()["cached"])
            self.assertEqual(runner.calls, calls_after_lang)

            # `?cache=false` contourne le cache et met à jour la base
            bypassed = client.get(
                f"/files/{file_id}/specifications?lang=fra&cache=false",
                headers=headers,
            )
            self.assertEqual(bypassed.status_code, 200)
            self.assertFalse(bypassed.json()["cached"])
            self.assertGreater(runner.calls, calls_after_lang)
            calls_after_bypass = runner.calls

            # Appel suivant avec `?cache=true` (défaut) -> réutilise la base (0 appel FFmpeg)
            cached_again = client.get(
                f"/files/{file_id}/specifications?lang=fra&cache=true",
                headers=headers,
            )
            self.assertEqual(cached_again.status_code, 200)
            self.assertTrue(cached_again.json()["cached"])
            self.assertEqual(runner.calls, calls_after_bypass)


if __name__ == "__main__":
    unittest.main()
