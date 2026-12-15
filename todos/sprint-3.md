# Sprint 3 — FastAPI, Users (JWT), SQLite Queue, 1-Job Worker & Docker *(Historical — Removed in CLI-Only Mode)*

**Sprint 3 Goal**: Expose the Web MP4 normalization engine via a **FastAPI** secured by **user accounts (register / JWT login)**, a **persistent SQLite queue**, and a **single worker** (1 job at a time to protect 1–2 vCPU / 1–2 GB RAM), with **real-time progress tracking**, **owner-scoped job isolation**, **extensible storage (`StorageBackend`)**, **automatic cleanup**, and **Dockerfile**.

> **Design constraint**: Strictly **OOP**. No quotas in this sprint. Each `TranscodeJob` belongs to a `User` (`user_id`).

---

## 3-1. Storage (`StorageBackend`), Users (`User`), SQLAlchemy ORM & Alembic Migrations

- [x] **Configure dependencies & `PipelineConfig`**
  - [x] Add `sqlalchemy`, `alembic`, `fastapi`, `uvicorn`, `python-multipart`, `httpx` in `pyproject.toml`.
  - [x] Add `database_url`, `default_api_inputs_dir`, `jwt_secret_key`, `jwt_expire_minutes`, `job_retention_hours` in `PipelineConfig`.
- [x] **Define `StorageBackend` abstraction (`infrastructure/storage.py`)**
  - [x] `StorageBackend` (`Protocol`) extensible to S3 / Cloudflare R2 / MinIO:
    - `save_upload(job_id, filename, stream) -> tuple[Path, int]` (chunked streaming write without loading the whole file in RAM, with max size anti-DoS check).
    - `output_path_for(job_id, filename) -> Path`
    - `delete_job_files(job_id)` (purge input + expired output).
  - [x] `LocalStorageBackend` implementation under `storage/api_inputs/` and `storage/outputs/`.
- [x] **`User` model, Authentication & SQLAlchemy Repository (`domain/users.py`, `infrastructure/auth.py`, `infrastructure/user_store.py`)**
  - [x] `User` (`user_id`, `email`, `username`, `password_hash`, `is_active`, `created_at`).
  - [x] `PasswordHasher` (`scrypt` with random salt, stdlib `hashlib.scrypt`).
  - [x] `TokenService` (generation and validation of **JWT HS256** tokens with configurable expiration in `PipelineConfig`).
  - [x] `SQLAlchemyUserRepository` (unique email/username, `create_user`, `get_by_email`, `get_by_username`, `get_by_id`).
- [x] **`TranscodeJob` model, ORM, Alembic Migrations & Repository (`domain/jobs.py`, `infrastructure/database.py`, `infrastructure/job_store.py`)**
  - [x] `JobStatus` (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `REJECTED`).
  - [x] `TranscodeJob` (`job_id`, `user_id`, `source_filename`, `input_path`, `output_path`, `status`, `progress_percent`, `progress_label`, `action`, `preferred_audio_lang`, `processing_device`, `error_message`, `input_size_bytes`, `output_size_bytes`, `web_score_percent`, `created_at`, `updated_at`, `expires_at`).
  - [x] `DatabaseManager` + **Alembic** configuration (`alembic.ini`, `migrations/env.py`, initial migration `0001_initial_users_and_jobs.py`), with automatic `run_migrations()` (`python main.py migrate` wired in 3-4).
  - [x] `SQLAlchemyJobRepository` (thread-safe, SQLite WAL):
    - `enqueue(job)`, `claim_next_pending()` (atomic), `update_progress(job_id, percent, label)`, `mark_completed(...)`, `mark_failed(...)`, `get(job_id)`, `list_by_user(user_id)`.
    - **Crash/restart recovery**: `recover_interrupted_jobs()` resets stuck `RUNNING` jobs to `PENDING`.
    - **Cleanup / retention**: `list_expired_jobs()` + `delete_job()` ready for periodic worker purge (3-2).
- [x] **Unit tests for `LocalStorageBackend`, `User`/`Auth`, Alembic Migrations & Repositories**
  - [x] Alembic migration on fresh DB (idempotent) + verify `users`, `jobs`, `alembic_version` tables.
  - [x] Password hashing + valid/expired/tampered JWT.
  - [x] Streamed upload and immediate rejection if size > `max_file_size_mb`.
  - [x] Full SQLAlchemy lifecycle (`PENDING` → `RUNNING` → `COMPLETED`/`FAILED`), filtering by `user_id`, restart recovery, TTL query.

---

## 3-2. Sequential Worker (1 job at a time) with Real-Time Progress Tracking

- [x] **Implement `TranscodeWorker` (`worker/transcode_worker.py`)**
  - [x] Single dedicated thread (concurrency = **1 job at a time**) consuming `SQLAlchemyJobRepository`.
  - [x] Progress callback to `SQLAlchemyJobRepository.update_progress(...)` during `NormalizationPipeline` (throttled, >= 2% or >= 1.5s).
  - [x] Immediate deletion of raw uploaded file (`api_inputs/<job_id>/`) upon completion (success or failure) + periodic TTL purge `purge_expired_jobs()`.
  - [x] Clean shutdown (`stop()`) on FastAPI shutdown.
- [x] **Unit & integration tests for `TranscodeWorker`**
  - [x] Sequential processing of 2 queued jobs, progress updates, and transition to `COMPLETED`.
  - [x] Handling of corrupted/failing job (`REJECTED` / `FAILED`) without blocking the next job, restart recovery, and TTL purge.

---

## 3-3. FastAPI (`src/transcodage/api/`)

- [x] **Dependencies & DTO Schemas (`api/schemas.py`)**
  - [x] Add `fastapi`, `uvicorn`, `python-multipart`, `httpx` (for tests) in `pyproject.toml`.
  - [x] Pydantic DTOs: `RegisterRequest`, `LoginRequest`, `TokenResponse`, `UserResponse`, `JobCreateResponse`, `JobStatusResponse`, `JobListResponse`, `HealthCheckResponse`.
- [x] **Auth & Jobs Routes (`api/app.py`)**
  - [x] `GET /health`: service status, `ffmpeg`/`ffprobe` availability, queue depth.
  - [x] `POST /auth/register`: account creation (201) with email/username uniqueness check.
  - [x] `POST /auth/login`: password check → returns JWT Bearer.
  - [x] `GET /auth/me`: authenticated user profile.
  - [x] `POST /jobs/transcodes` *(authenticated)*: initialize `UPLOADING` job (JSON `filename`, `lang`, `device`, `preset`, `crf`, `minutes`, `parts`) → `201 Created`.
  - [x] `PUT /jobs/transcodes/{job_id}/chunks` *(authenticated)*: direct chunked/streamed write (`request.stream()`) with offset and max size checks.
  - [x] `POST /jobs/transcodes/{job_id}/commit` *(authenticated)*: validate uploaded file, transition to `PENDING`, and wake worker → `202 Accepted`.
  - [x] `GET /jobs/transcodes` *(authenticated)*: list current user's transcode jobs.
  - [x] `GET /jobs/transcodes/{job_id}` *(authenticated, owner only)*: status, real-time progress (`progress_percent`, `progress_label`), action, Web score, sizes, error.
  - [x] `GET /jobs/transcodes/{job_id}/download` *(authenticated, owner only)*: streamed MP4 download (`FileResponse` with HTTP Range) if `COMPLETED`.
  - [x] `DELETE /jobs/transcodes/{job_id}` *(authenticated, owner only)*: explicit deletion of job and files.
  - [x] FastAPI lifespan: initialize `SQLAlchemyUserRepository` + `SQLAlchemyJobRepository`, start `TranscodeWorker` and TTL purge, stop cleanly on shutdown.
- [x] **FastAPI API tests (`tests/test_api.py`)**
  - [x] Register / Login (JWT Bearer + `HttpOnly` Cookie) / Logout / `/auth/me` / unauthorized access (`401`).
  - [x] Owner isolation: user B cannot read, download, or delete user A's job (`403`/`404`).
  - [x] Full flow `POST /jobs/transcodes` → `PUT .../chunks` → `POST .../commit` → `GET /jobs/transcodes/{id}` → `GET /jobs/transcodes/{id}/download` (including HTTP Range) → `DELETE /jobs/transcodes/{id}`.

---

## 3-4. Docker Containerization (Small VPS), Server CLI & Documentation

- [x] **Create `Dockerfile`, `.dockerignore`, and `docker-compose.yml`**
  - [x] Python 3.12 slim image with `ffmpeg`, non-root user `appuser`, persistent `/app/storage` volume.
  - [x] Recommended resource limits (`cpus: "1.5"`, `mem_limit: "1536m"` in `docker-compose.yml` for small VPS) and `PipelineConfig.from_env()`.
- [x] **Add `python main.py serve` and `python main.py migrate` in `main.py`** to run migrations and start API + Worker locally.
- [x] **Update `README.md`, `run.md`, `run-web.md`, and `contexts/architecture.md`** with Hexagonal domain architecture, API usage (`curl` / PowerShell), and Docker launch.
