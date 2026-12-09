from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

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

    def _assert_success_envelope(self, response, expected_code: int = 200):
        self.assertEqual(response.status_code, expected_code, msg=response.text)
        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["code"], expected_code)
        self.assertIsInstance(body["message"], str)
        self.assertTrue(len(body["message"]) > 0)
        self.assertIsNone(body["error"])
        return body["data"]

    def _assert_error_envelope(self, response, expected_code: int):
        self.assertEqual(response.status_code, expected_code, msg=response.text)
        body = response.json()
        self.assertEqual(body["status"], "error")
        self.assertEqual(body["code"], expected_code)
        self.assertIsInstance(body["message"], str)
        self.assertTrue(len(body["message"]) > 0)
        self.assertIsNone(body["data"])
        self.assertIsInstance(body["error"], str)
        self.assertTrue(len(body["error"]) > 0)
        return body["error"]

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
        reg_data = self._assert_success_envelope(reg, 201)
        self.assertEqual(reg_data["email"], email)

        login = client.post(
            "/auth/login",
            json={"email": email, "password": password},
        )
        login_data = self._assert_success_envelope(login, 200)
        token = login_data["access_token"]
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
        init_data = self._assert_success_envelope(init_res, 201)
        file_id = init_data["file_id"]

        chunk_res = client.put(
            f"/files/{file_id}/chunks?offset=0",
            headers={**headers, "Content-Type": "application/octet-stream"},
            content=payload,
        )
        self._assert_success_envelope(chunk_res, 200)

        commit_res = client.post(f"/files/{file_id}/commit", headers=headers)
        return self._assert_success_envelope(commit_res, 200)

    def test_auth_lifecycle_and_removed_endpoints(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = create_app(self._create_config(Path(tmp.name)))

        with TestClient(app) as client:
            health = client.get("/health")
            health_data = self._assert_success_envelope(health, 200)
            self.assertTrue(health_data["worker_running"])

            self._assert_error_envelope(client.get("/auth/me"), 401)
            self._assert_error_envelope(client.get("/files"), 401)
            self._assert_error_envelope(
                client.get("/auth/me", headers={"Authorization": "Bearer bad.token.here"}),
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
            self._assert_error_envelope(dup, 409)

            bad_validation = client.post(
                "/auth/register",
                json={"email": "bob@example.com"},
            )
            self._assert_error_envelope(bad_validation, 422)

            bad_login = client.post(
                "/auth/login",
                json={"email": "alice@example.com", "password": "wrong-password"},
            )
            self._assert_error_envelope(bad_login, 401)

            me = client.get("/auth/me", headers=headers)
            me_data = self._assert_success_envelope(me, 200)
            self.assertEqual(me_data["email"], "alice@example.com")
            self.assertEqual(me_data["username"], "alice")

            # Les anciens endpoints transcode-jobs et media-inspections sont supprimés de l'API HTTP
            self._assert_error_envelope(client.get("/jobs/transcodes", headers=headers), 404)
            self._assert_error_envelope(
                client.post("/jobs/transcodes", headers=headers, json={"file_id": "x"}),
                404,
            )
            self._assert_error_envelope(client.post("/files/x/inspections", headers=headers), 404)
            self._assert_error_envelope(
                client.post("/files/x/inspections/health", headers=headers),
                404,
            )
            self._assert_error_envelope(client.post("/media/inspections", headers=headers), 404)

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
            self.assertEqual(video_file["status"], "ready")
            self.assertIsNotNone(video_file["expires_at"])
            self.assertEqual(video_file["download_url"], f"/files/{file_id}/download")

            # Filtrage par type, recherche et pagination (`fastapi-filter` + `fastapi-pagination`)
            vid_list = client.get("/files?type=video", headers=headers_a)
            vid_data = self._assert_success_envelope(vid_list, 200)
            self.assertEqual(len(vid_data), 1)
            self.assertEqual(vid_data[0]["file_id"], file_id)
            self.assertEqual(vid_list.json()["meta"]["total"], 1)

            search_list = client.get("/files?search=poster", headers=headers_a)
            search_data = self._assert_success_envelope(search_list, 200)
            self.assertEqual(len(search_data), 1)
            self.assertEqual(search_data[0]["filename"], "poster.png")

            page1 = client.get("/files?page=1&size=1&order_by=original_filename", headers=headers_a)
            page1_data = self._assert_success_envelope(page1, 200)
            page1_meta = page1.json()["meta"]
            self.assertEqual(len(page1_data), 1)
            self.assertEqual(page1_data[0]["filename"], "demo_clip.mkv")
            self.assertEqual(page1_meta["total"], 2)
            self.assertEqual(page1_meta["pages"], 2)
            self.assertTrue(page1_meta["has_next"])
            self.assertFalse(page1_meta["has_prev"])

            page2 = client.get("/files?page=2&size=1&order_by=original_filename", headers=headers_a)
            page2_data = self._assert_success_envelope(page2, 200)
            page2_meta = page2.json()["meta"]
            self.assertEqual(len(page2_data), 1)
            self.assertEqual(page2_data[0]["filename"], "poster.png")
            self.assertFalse(page2_meta["has_next"])
            self.assertTrue(page2_meta["has_prev"])

            all_list = client.get("/files", headers=headers_a)
            all_data = self._assert_success_envelope(all_list, 200)
            self.assertEqual(len(all_data), 2)
            self.assertEqual(all_list.json()["meta"]["total"], 2)

            unpaginated = client.get(
                "/files?paginated=false&order_by=original_filename",
                headers=headers_a,
            )
            unpaginated_data = self._assert_success_envelope(unpaginated, 200)
            self.assertEqual(len(unpaginated_data), 2)
            self.assertEqual(unpaginated_data[0]["filename"], "demo_clip.mkv")
            self.assertIsNone(unpaginated.json()["meta"])

            # Isolation stricte utilisateur B
            b_list = self._assert_success_envelope(client.get("/files", headers=headers_b), 200)
            self.assertEqual(b_list, [])
            self._assert_error_envelope(client.get(f"/files/{file_id}", headers=headers_b), 403)
            self._assert_error_envelope(
                client.get(f"/files/{file_id}/statuses", headers=headers_b),
                403,
            )
            self._assert_error_envelope(
                client.get(f"/files/{file_id}/download", headers=headers_b),
                403,
            )
            self._assert_error_envelope(client.delete(f"/files/{file_id}", headers=headers_b), 403)
            self._assert_error_envelope(client.get("/files/missing-id", headers=headers_a), 404)

            # Historique file_statuses et référentiel statuses
            file_hist = self._assert_success_envelope(
                client.get(f"/files/{file_id}/statuses?paginated=false", headers=headers_a),
                200,
            )
            self.assertEqual([entry["code"] for entry in file_hist], ["uploading", "ready"])

            statuses_files = self._assert_success_envelope(
                client.get("/statuses?entity_name=files&paginated=false", headers=headers_a),
                200,
            )
            self.assertEqual({s["code"] for s in statuses_files}, {"uploading", "ready", "failed"})
            ready_status = next(s for s in statuses_files if s["code"] == "ready")
            self.assertRegex(ready_status["status_id"], r"^[0-9a-f]{32}$")
            st_detail = self._assert_success_envelope(
                client.get(f"/statuses/{ready_status['status_id']}", headers=headers_a),
                200,
            )
            self.assertEqual(st_detail["code"], "ready")
            self._assert_error_envelope(client.get("/statuses/missing-status", headers=headers_a), 404)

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

            # Suppression par A -> HttpResponse sans data (200)
            deleted = client.delete(f"/files/{file_id}", headers=headers_a)
            deleted_data = self._assert_success_envelope(deleted, 200)
            self.assertIsNone(deleted_data)
            self.assertEqual(deleted.json()["message"], "File deleted")
            self._assert_error_envelope(client.get(f"/files/{file_id}", headers=headers_a), 404)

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
            logout_data = self._assert_success_envelope(logout, 200)
            self.assertTrue(logout_data["logged_out"])
            self._assert_error_envelope(client.get("/auth/me"), 401)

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
            init_data = self._assert_success_envelope(init_res, 201)
            file_id = init_data["file_id"]
            self.assertEqual(init_data["status"], "uploading")

            # Commit vide refusé (400) et téléchargement avant commit refusé (409)
            self._assert_error_envelope(
                client.post(f"/files/{file_id}/commit", headers=headers),
                400,
            )
            self._assert_error_envelope(
                client.get(f"/files/{file_id}/download", headers=headers),
                409,
            )

            # Envoi par morceaux binaires directs
            c1 = client.put(
                f"/files/{file_id}/chunks?offset=0",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"chunk-one-",
            )
            c1_data = self._assert_success_envelope(c1, 200)
            self.assertEqual(c1_data["received_bytes"], 10)

            bad_offset = client.put(
                f"/files/{file_id}/chunks?offset=999",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"ignored",
            )
            self._assert_error_envelope(bad_offset, 409)

            c2 = client.put(
                f"/files/{file_id}/chunks?offset=10",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=b"chunk-two",
            )
            c2_data = self._assert_success_envelope(c2, 200)
            self.assertEqual(c2_data["received_bytes"], 19)

            commit_res = client.post(f"/files/{file_id}/commit", headers=headers)
            commit_data = self._assert_success_envelope(commit_res, 200)
            self.assertEqual(commit_data["status"], "ready")
            self.assertEqual(commit_data["size_bytes"], 19)

            # Aucun chunk autorisé après commit (409)
            after_commit = client.put(
                f"/files/{file_id}/chunks",
                headers=headers,
                content=b"extra",
            )
            self._assert_error_envelope(after_commit, 409)

            # Dépassement taille max (1 Mo) sur un nouvel upload chunké -> 413
            init_big = client.post(
                "/files",
                headers=headers,
                json={"filename": "too_big.mkv"},
            )
            big_id = self._assert_success_envelope(init_big, 201)["file_id"]
            overflow = client.put(
                f"/files/{big_id}/chunks",
                headers=headers,
                content=b"x" * (1024 * 1024 + 64),
            )
            self._assert_error_envelope(overflow, 413)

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
            self._assert_error_envelope(
                client.get(f"/files/{image['file_id']}/specifications", headers=headers),
                400,
            )

            pending_init = client.post(
                "/files",
                headers=headers,
                json={"filename": "not_ready.mkv"},
            )
            pending_id = self._assert_success_envelope(pending_init, 201)["file_id"]
            self._assert_error_envelope(
                client.get(
                    f"/files/{pending_id}/specifications",
                    headers=headers,
                ),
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

            self._assert_error_envelope(
                client.get(f"/files/{file_id}/specifications", headers=headers_other),
                403,
            )

            # 1er GET : calcule via FFmpeg/FFprobe et stocke en base (`cached: False`)
            first = client.get(f"/files/{file_id}/specifications", headers=headers)
            first_body = self._assert_success_envelope(first, 200)
            self.assertFalse(first_body["cached"])
            self.assertTrue(first_body["health"]["is_healthy"])
            self.assertEqual(first_body["profile"]["video"]["codec_name"], "h264")
            self.assertGreater(len(first_body["compatibility_matrix"]["checks"]), 5)
            self.assertEqual(first_body["normalization_plan"]["action"], "transcode_video")
            self.assertGreater(runner.calls, 0)
            calls_after_first = runner.calls

            # 2e GET : lit directement la DB sans AUCUN appel FFmpeg/FFprobe (`cached: True`)
            second = client.get(f"/files/{file_id}/specifications", headers=headers)
            second_body = self._assert_success_envelope(second, 200)
            self.assertTrue(second_body["cached"])
            self.assertEqual(runner.calls, calls_after_first)
            self.assertEqual(second_body["normalization_plan"], first_body["normalization_plan"])

            # Changement de langue (`?lang=fra`) : recalcule et met à jour le cache DB
            with_lang = client.get(f"/files/{file_id}/specifications?lang=fra", headers=headers)
            with_lang_body = self._assert_success_envelope(with_lang, 200)
            self.assertFalse(with_lang_body["cached"])
            self.assertEqual(with_lang_body["preferred_audio_lang"], "fra")
            calls_after_lang = runner.calls
            self.assertGreater(calls_after_lang, calls_after_first)

            # Nouveau GET avec la même langue -> cache HIT (`cached: True`, 0 appel FFmpeg)
            with_lang_cached = client.get(
                f"/files/{file_id}/specifications?lang=fra",
                headers=headers,
            )
            with_lang_cached_body = self._assert_success_envelope(with_lang_cached, 200)
            self.assertTrue(with_lang_cached_body["cached"])
            self.assertEqual(runner.calls, calls_after_lang)

            # `?cache=false` contourne le cache et met à jour la base
            bypassed = client.get(
                f"/files/{file_id}/specifications?lang=fra&cache=false",
                headers=headers,
            )
            bypassed_body = self._assert_success_envelope(bypassed, 200)
            self.assertFalse(bypassed_body["cached"])
            self.assertGreater(runner.calls, calls_after_lang)
            calls_after_bypass = runner.calls

            # Appel suivant avec `?cache=true` (défaut) -> réutilise la base (0 appel FFmpeg)
            cached_again = client.get(
                f"/files/{file_id}/specifications?lang=fra&cache=true",
                headers=headers,
            )
            cached_again_body = self._assert_success_envelope(cached_again, 200)
            self.assertTrue(cached_again_body["cached"])
            self.assertEqual(runner.calls, calls_after_bypass)


if __name__ == "__main__":
    unittest.main()
