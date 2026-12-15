# 2026-12-15 14:29 — CLI-Only Conversion & Full English Translation

## 1. Main Goal
Maintain **`transcodage`** as a **CLI-only** Python tool for normalizing any input video into a universal web-optimized MP4 (`H.264` + `AAC` + `faststart`), with all documentation, comments, docstrings, CLI outputs, and help text in English.

## 2. Established Facts and Constraints
- **CLI-only architecture**: FastAPI, Uvicorn, SQLAlchemy, Alembic, Docker, `api/`, `worker/`, `services/`, and `domain/{auth,users,files,jobs}/` were removed; only `config/`, `domain/{common,media}/`, `infrastructure/{media,observability}/`, `pipeline/`, `main.py`, and `scripts/kaggle_batch.py` remain.
- **Core CLI commands (`main.py`)**: `split`, `check`, `inspect`, `check-web`, `normalize` (zero runtime dependencies in `pyproject.toml`; `pytest` and `ruff` in `dev`).
- **Kaggle / `rclone` batch (`scripts/kaggle_batch.py`)**: sequential 1-video-at-a-time processing via `rclone` + `main.py normalize`, resolved `rclone.conf` via `--rclone-conf`, `RCLONE_CONF_PATH`, `RCLONE_CONF` (env or Kaggle Secret, accepting raw INI, single-line flattened INI, `\n`-escaped, or Base64), or `~/.config/rclone/rclone.conf`.
- **Language**: all `*.md` files, `#` comments, `"""..."""` docstrings, `print()` outputs, and `argparse` help/description strings are in English.

## 3. Current State
- Server/REST/DB layers and tests removed; `pyproject.toml`, `settings.py`, `exceptions.py`, package `__init__.py` files, and `main.py` cleaned up.
- All 12 `*.md` files translated to English; `README.md` updated with `kaggle_batch.py` overview and `rclone.conf` setup tutorial; `run.md` updated with generic `gdrive` remote examples.
- All `#` comments, `"""..."""` docstrings, `print()` outputs, and `argparse` `help=`/`description=` strings translated to English.
- Test suite verified: `.\.venv\Scripts\python.exe -m pytest -q` → **82 passed in 8.13s**.

## 4. Next Steps
- Optionally clean up pre-existing `ruff` lint warnings (`ruff check src tests main.py` had 53 warnings earlier, mostly import sorting and unused `noqa`).
- Run `scripts/kaggle_batch.py` on target Google Drive folders or add new CLI features as needed.

---

# 2026-12-09 13:03 — API Conventions (`HttpResponse` + libs) & Normalized SQL Laws *(Historical)*

## 1. Main Goal
Standardize the FastAPI REST API around a single response envelope and standard libraries (`fastapi-pagination`, `fastapi-filter`), then normalize the `jobs` layer into an extensible relational model (`job_types` → `jobs` ← `transcode_jobs`) before exposing transcoding endpoints.

## 2. Established Facts, Laws, and Constraints
- **Strict working rule**: **always state the problem and proposed solution before modifying or writing anything.**
- **SQL / Modeling Laws (strict)**:
  - **Zero denormalization / no JSON blobs**: 3NF relational model with real tables and foreign keys (`job_types` → `jobs` ← `transcode_jobs`, and later `rclone_upload_jobs`, etc.).
  - **Mandatory PK convention**: every primary key must be named **`<entity>_id`** (e.g., `job_type_id`, `job_id`, `user_id`, `file_id`, `status_id` — never `code` as PK; `code` is a `UNIQUE` column).
  - **Mandatory `BIGINT` PK + unique `uuid`**: in the DB, every PK `<entity>_id` is an **auto-incrementing `BIGINT`** (never a UUID/string PK) and every entity has a dedicated **`uuid` (`UNIQUE NOT NULL`)** column for external exposure (URLs/API/JWT).
  - **Status history**: `statuses` table (`entity_name`, `code`, `label`) + `[entity_name]_statuses` tables (`file_statuses`, `job_statuses`).
- **API Conventions (`HttpResponse`)**:
  - Single format: `{"status": "success"|"error", "code": int, "message": str, "data": ..., "meta": ...|null, "error": str|null}`.
  - No double nesting on collections (`data: [...]` directly, never `data: {"files": [...]}`); `DELETE` returns `200 OK` with `HttpResponse` without `data` (`data: null`).
  - `GET /files` uses `fastapi-pagination` + `fastapi-filter` (`?page=`, `?size=`, `?type=`, `?search=`, `?order_by=`) with `?paginated=false` support.

## 3. Current State
- `HttpResponse` (`status`, `code`, `message`, `data`, `meta`, `error`) + `fastapi-pagination` + `fastapi-filter` working (**101/101 tests `OK`**).

## 4. Next Steps
- Normalize `jobs` (`job_types` with `job_type_id` PK + `code` UNIQUE → `jobs` ← `transcode_jobs`), remove legacy HTTP upload columns/methods from `jobs`.
- Expose transcoding endpoints around `file_id`.

---

# 2026-12-08 15:25 — Kaggle / rclone Batch & Validation Rules

## 1. Main Goal
Batch-normalize videos from a 5 TB Google Drive (files ≤ 8 GB max, local connection in Madagascar capped at 5 MB/s) into a new Web MP4 folder without ever deleting originals, running `main.py normalize` via `rclone` on Kaggle.

## 2. Established Facts & Constraints
- **Strict working rule**: **always state the identified problem and proposed solution before modifying or writing anything.**
- **Kaggle environment (`scripts/kaggle_batch.py`)**: temporary folders forced into `/kaggle/temp/transcodage_batch` (outside the 20 GB `/kaggle/working/` limit), 1 video at a time, systematic local cleanup (`in/` and `out/`), zero deletions on Drive, preventive stop at 11h before Kaggle's 12h cutoff.
- **CLI parameters & naming**: `main.py normalize` with `--device auto --lang fra --threads 4 --preset veryfast --crf 23 --no-log-file --json`; collision-free output naming `<rel_path>.mp4` (`film.mkv.mp4`, `film.avi.mp4`).
- **Structured logs & resume**: log file `scripts/.log_<source_folder_name>` with `[success]` and `[error]` sections (synced to Drive `<upload_dir>/`) and `--only-errors` flag to retry failures only; real-time `stderr` streaming (`Popen` + `PYTHONUNBUFFERED=1`) + `--stats 15s --stats-one-line` on `rclone`.
- **`rclone` auth & paths**: `resolve_rclone_config` handles `--rclone-conf`, `RCLONE_CONF_PATH`, `RCLONE_CONF` (env/Kaggle Secret) with automatic repair of single-line flattened `rclone.conf` from Kaggle Secrets (plus Base64 support); leading `./` path normalization; private repo cloned on Kaggle via Kaggle Secret `GITHUB_TOKEN`; active Drive remote: `gdrive_jellyfin`.

## 3. Current State
- Created and enhanced [kaggle_batch.py](file:///i:/Projects/transcodage/scripts/kaggle_batch.py) and [test_kaggle_batch.py](file:///i:/Projects/transcodage/tests/test_kaggle_batch.py).
- Clean `ruff check` and full `unittest` suite passing.

## 4. Next Steps
- Push updates to GitHub (`git push`), revoke/regenerate old OAuth `client_secret` / `refresh_token` exposed in chat, then re-run on Kaggle (`--remote gdrive_jellyfin --source-dir "autre/animations"`).
- Monitor the first live transfer and encode in Kaggle to pinpoint the exact root cause if any video fails (OOM, signal `-9`, 2h timeout, or FFmpeg error).

---

# 2026-12-07 19:32 — `files`-Centered Model & `GET /files/{file_id}/specifications` *(Historical)*

## 1. Main Goal
Build the Python backend **`transcodage`** (CLI + FastAPI + async Worker) to store uploaded files asynchronously (`files`), compute/cache their Web specifications (`GET /files/{file_id}/specifications`), and normalize videos on demand into a **universal Web MP4** (H.264 `libx264`, `yuv420p`, SDR `bt709`, max 1080p / 30 fps CFR, AAC-LC, `-movflags +faststart`) on 1–2 vCPU / 1–2 GB RAM.

## 2. Established Facts & Constraints
- **Hexagonal & modular domain architecture** (`contexts/architecture.md`): separation `domain/` → `services/` → `infrastructure/` → `worker/` → `api/`; `TranscodeError` errors mapped in `api/common/exception_handlers.py`.
- **Upload strictly decoupled from transcoding**: uploading to `/files` stores a `StoredFile` (`type`: `video` | `audio` | `subtitle` | `image` | `other`, `mime_type`, `role`: `upload` | `output`, TTL `file_retention_hours = 24`) without starting a job.
- **On-demand & DB-cached specifications**: `GET /files/{file_id}/specifications` (`?lang=`, `?full_health_check=false`, `?cache=true`) computes `health`, `profile`, `compatibility_matrix`, and `normalization_plan` on first call (or if `lang` changes / `full_health_check=true` / `cache=false`), persists in `file_specifications`, then serves from DB (`cached: true`).
- **Intentionally removed endpoints**: `media-inspections` and `transcode-jobs` HTTP controllers removed from `api/app.py` (Python engines `domain/`, `services/`, `worker/` kept intact).
- **Auth & tooling**: JWT Bearer HS256 + `HttpOnly` Cookie (`transcodage_access_token`) + React CORS; Bruno collection moved outside OneDrive to `I:\Projects\transcodage\transcodage_collection`; tests run via `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`.

## 3. Current State
- **Active endpoints (`system`, `auth`, `files`)**:
  - `GET /health`
  - `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`
  - `POST /files` (`201`) → `PUT /files/{file_id}/chunks` (`200`) → `POST /files/{file_id}/commit` (`200`)
  - `GET /files` (`?type=&role=&limit=`), `GET /files/{file_id}`, `GET /files/{file_id}/specifications` (`?lang=&full_health_check=&cache=`), `GET /files/{file_id}/download` (HTTP `Range` `206`), `DELETE /files/{file_id}` (`204`)
- **DB & Alembic Migrations** (`migrations/versions/`): `0001_initial`, `0002_files_table`, `0003_file_specifications` (`users`, `files`, `file_specifications`, `jobs`).
- **Worker & Retention**: `TranscodeWorker` (1 job at a time, preserves `files` sources, stores `output_file_id`, TTL purge `purge_expired_jobs()` & `purge_expired_files()`).
- **Test suite**: **86/86 tests `OK`** (`Ran 86 tests in 11.343s`).

## 4. Next Steps
- Restart `python main.py serve --host 127.0.0.1 --port 8000` (applies `0003_file_specifications` on boot) and import `http://127.0.0.1:8000/openapi.json` into **Bruno** (`I:\Projects\transcodage\transcodage_collection`).
- Design and expose future transcode launch/tracking endpoints around `file_id` (building on already-tested `JobService` and `TranscodeWorker`).
- Connect the **React** frontend (`HttpOnly` cookie auth, chunked `/files` upload, `GET /files/{file_id}/specifications` view).

---

# 2026-12-07 18:11 — End of Sprint 3 & `/media/inspections` Exposure *(Historical)*

## 1. Main Goal
Build the Python backend **`transcodage`** (CLI + FastAPI + async Worker) capable of analyzing and normalizing any incoming video into a **universal Web MP4** (H.264 `libx264`, `yuv420p`, SDR `bt709`, max 1080p / 30 fps CFR, AAC-LC, `-movflags +faststart`) on modest hardware (1–2 vCPU, 1–2 GB RAM).

## 2. Established Facts & Constraints
- **Hexagonal & modular domain architecture** (`contexts/architecture.md`): strict separation `domain/` → `services/` → `infrastructure/` → `worker/` → `api/` (zero catch-all `.py` files; `TranscodeError` business errors centralized in `api/common/exception_handlers.py`).
- **Bounded worker**: `TranscodeWorker` executes **1 job at a time**; recovers `RUNNING` jobs back to `PENDING` on restart (`recover_interrupted_jobs()`) and runs periodic TTL purge (`purge_expired_jobs()`).
- **Hybrid auth**: `JWT Bearer HS256` + `HttpOnly` Cookie (`transcodage_access_token`) + `CORSMiddleware` for the React frontend.
- **3-step streamed upload** (no `multipart` on `/jobs/transcodes`): `POST /jobs/transcodes` (JSON init, `201`) → `PUT /jobs/transcodes/{job_id}/chunks` (binary `request.stream()`, `200`, `?offset=`) → `POST /jobs/transcodes/{job_id}/commit` (`202`, wakes worker).
- **REST conventions & tooling**: `/jobs/transcodes` and `/media/inspections` prefixes (`media` = collective plural in English); API tests under **Bruno** (`transcodage_collection/`, guide in `run-api.md`); unit tests via `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`.

## 3. Current State
- **Sprints 1, 2, and 3 completed and functional**:
  - **System & Auth**: `GET /health`, `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`.
  - **Transcodes**: `POST /jobs/transcodes`, `PUT /jobs/transcodes/{job_id}/chunks`, `POST /jobs/transcodes/{job_id}/commit`, `GET /jobs/transcodes`, `GET /jobs/transcodes/{job_id}`, `GET /jobs/transcodes/{job_id}/download` (HTTP `Range` `206`), `DELETE /jobs/transcodes/{job_id}` (`204`).
  - **Media Inspections**: `POST /media/inspections`, `POST /media/inspections/health`, `POST /media/inspections/jobs/{job_id}` (`MediaInspectionService` + `MediaInspectionsController` exposing `check_health`, `MediaProfile`, Web matrix, and `NormalizationPlan`).
  - **Infra & CLI**: `main.py migrate`, `main.py serve`, `PipelineConfig.from_env()`, Alembic migrations (`migrations/`), `Dockerfile` and `docker-compose.yml`.
- **Test suite**: **84/84 tests `OK`** (`Ran 84 tests in 13.650s`).

## 4. Next Steps
- Update / test routes in **Bruno** (`http://127.0.0.1:8000/openapi.json` or `transcodage_collection/`) with the full `run-api.md` scenario.
- Connect the **React** frontend (`HttpOnly` cookie login, chunked `PUT .../chunks` upload, real-time tracking, `/download` playback, `/media/inspections` pre-check).
- Possible future extensions: quotas/subscriptions (`billing/`), webhooks (`webhooks/`), object storage (`S3` / `R2` via `StorageBackend`).
