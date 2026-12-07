# Sprint 3 — API FastAPI, Utilisateurs (JWT), File SQLite, Worker 1-Job & Docker

**Objectif du Sprint 3** : Exposer le moteur de normalisation MP4 Web via une **API FastAPI** sécurisée par **comptes utilisateurs (register / login JWT)**, une **file d'attente persistante SQLite** et un **worker unique** (1 job à la fois pour préserver 1–2 vCPU / 1–2 Go RAM), avec **suivi de progression temps réel**, **isolation des jobs par propriétaire**, **stockage extensible (`StorageBackend`)**, **nettoyage automatique** et **Dockerfile**.

> **Contrainte de conception** : Toujours en **POO**. Pas de quotas dans ce sprint. Chaque `TranscodeJob` appartient à un `User` (`user_id`).

---

## 3-1. Stockage (`StorageBackend`), Utilisateurs (`User`), ORM SQLAlchemy & Migrations Alembic

- [x] **Configurer les dépendances & `PipelineConfig`**
  - [x] Ajouter `sqlalchemy`, `alembic`, `fastapi`, `uvicorn`, `python-multipart`, `httpx` dans `pyproject.toml`.
  - [x] Ajouter `database_url`, `default_api_inputs_dir`, `jwt_secret_key`, `jwt_expire_minutes`, `job_retention_hours` dans `PipelineConfig`.
- [x] **Définir l'abstraction `StorageBackend` (`infrastructure/storage.py`)**
  - [x] Interface `StorageBackend` (`Protocol`) extensible plus tard vers S3 / Cloudflare R2 / MinIO :
    - `save_upload(job_id, filename, stream) -> tuple[Path, int]` (écriture streamée par chunks sans charger le fichier entier en RAM, avec contrôle de taille max anti-DoS).
    - `output_path_for(job_id, filename) -> Path`
    - `delete_job_files(job_id)` (purge entrée + sortie expirée).
  - [x] Implémentation `LocalStorageBackend` sous `storage/api_inputs/` et `storage/outputs/`.
- [x] **Modèle `User`, Authentification & Dépôt SQLAlchemy (`domain/users.py`, `infrastructure/auth.py`, `infrastructure/user_store.py`)**
  - [x] `User` (`user_id`, `email`, `username`, `password_hash`, `is_active`, `created_at`).
  - [x] `PasswordHasher` (`scrypt` avec sel aléatoire, stdlib `hashlib.scrypt`).
  - [x] `TokenService` (génération et validation de tokens **JWT HS256** avec expiration configurable dans `PipelineConfig`).
  - [x] `SQLAlchemyUserRepository` (email/username uniques, `create_user`, `get_by_email`, `get_by_username`, `get_by_id`).
- [x] **Modèle `TranscodeJob`, ORM, Migrations Alembic & Dépôt (`domain/jobs.py`, `infrastructure/database.py`, `infrastructure/job_store.py`)**
  - [x] `JobStatus` (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `REJECTED`).
  - [x] `TranscodeJob` (`job_id`, `user_id`, `source_filename`, `input_path`, `output_path`, `status`, `progress_percent`, `progress_label`, `action`, `preferred_audio_lang`, `processing_device`, `error_message`, `input_size_bytes`, `output_size_bytes`, `web_score_percent`, `created_at`, `updated_at`, `expires_at`).
  - [x] `DatabaseManager` + configuration **Alembic** (`alembic.ini`, `migrations/env.py`, migration initiale `0001_initial_users_and_jobs.py`), avec exécution automatique `run_migrations()` (la commande CLI `python main.py migrate` sera branchée en 3-4).
  - [x] `SQLAlchemyJobRepository` (thread-safe, SQLite WAL) :
    - `enqueue(job)`, `claim_next_pending()` (atomique), `update_progress(job_id, percent, label)`, `mark_completed(...)`, `mark_failed(...)`, `get(job_id)`, `list_by_user(user_id)`.
    - **Reprise après crash/redémarrage** : `recover_interrupted_jobs()` remet les jobs restés `RUNNING` en `PENDING`.
    - **Nettoyage / rétention** : `list_expired_jobs()` + `delete_job()` prêts pour la purge périodique dans le worker (3-2).
- [x] **Tests unitaires `LocalStorageBackend`, `User`/`Auth`, Migrations Alembic & Repositories**
  - [x] Migration Alembic sur base neuve (idempotente) + vérification tables `users`, `jobs`, `alembic_version`.
  - [x] Hachage mot de passe + JWT valide/expiré/altéré.
  - [x] Upload streamé et rejet immédiat si taille > `max_file_size_mb`.
  - [x] Cycle complet SQLAlchemy (`PENDING` → `RUNNING` → `COMPLETED`/`FAILED`), filtrage par `user_id`, récupération après redémarrage, requête TTL.

---

## 3-2. Worker séquentiel (1 job à la fois) avec suivi de progression temps réel

- [x] **Implémenter `TranscodeWorker` (`worker/transcode_worker.py`)**
  - [x] Thread dédié unique (concurrence = **1 job à la fois**) consommant `SQLAlchemyJobRepository`.
  - [x] Callback de progression vers `SQLAlchemyJobRepository.update_progress(...)` pendant `NormalizationPipeline` (throttlé, >= 2% ou >= 1.5s).
  - [x] Suppression immédiate du fichier uploadé brut (`api_inputs/<job_id>/`) dès la fin du traitement (succès ou échec) + purge TTL périodique `purge_expired_jobs()`.
  - [x] Arrêt propre (`stop()`) au shutdown de FastAPI.
- [x] **Tests unitaires & d'intégration `TranscodeWorker`**
  - [x] Traitement séquentiel de 2 jobs en file, progression et passage à `COMPLETED`.
  - [x] Gestion d'un job corrompu/en erreur (`REJECTED` / `FAILED`) sans bloquer le job suivant, reprise sur redémarrage et purge TTL.

---

## 3-3. API FastAPI (`src/transcodage/api/`)

- [x] **Dépendances & Schémas DTO (`api/schemas.py`)**
  - [x] Ajouter `fastapi`, `uvicorn`, `python-multipart`, `httpx` (pour tests) dans `pyproject.toml`.
  - [x] DTOs Pydantic : `RegisterRequest`, `LoginRequest`, `TokenResponse`, `UserResponse`, `JobCreateResponse`, `JobStatusResponse`, `JobListResponse`, `HealthCheckResponse`.
- [x] **Routes Auth & Jobs (`api/app.py`)**
  - [x] `GET /health` : état du service, disponibilité `ffmpeg`/`ffprobe`, profondeur de la file.
  - [x] `POST /auth/register` : création de compte (201) avec vérification unicité email/username.
  - [x] `POST /auth/login` : vérification mot de passe → retourne JWT Bearer.
  - [x] `GET /auth/me` : profil de l'utilisateur authentifié.
  - [x] `POST /jobs/transcodes` *(authentifié)* : initialise un job `UPLOADING` (JSON `filename`, `lang`, `device`, `preset`, `crf`, `minutes`, `parts`) → `201 Created`.
  - [x] `PUT /jobs/transcodes/{job_id}/chunks` *(authentifié)* : écriture streamée/chunkée directe (`request.stream()`) avec contrôle d'offset et de taille max.
  - [x] `POST /jobs/transcodes/{job_id}/commit` *(authentifié)* : valide le fichier uploadé, passe en `PENDING` et réveille le worker → `202 Accepted`.
  - [x] `GET /jobs/transcodes` *(authentifié)* : liste les jobs de transcodage de l'utilisateur courant.
  - [x] `GET /jobs/transcodes/{job_id}` *(authentifié, propriétaire uniquement)* : statut, progression temps réel (`progress_percent`, `progress_label`), action, score Web, tailles, erreur.
  - [x] `GET /jobs/transcodes/{job_id}/download` *(authentifié, propriétaire uniquement)* : téléchargement streamé (`FileResponse` avec HTTP Range) du MP4 si `COMPLETED`.
  - [x] `DELETE /jobs/transcodes/{job_id}` *(authentifié, propriétaire uniquement)* : suppression explicite du job et de ses fichiers.
  - [x] Lifespan FastAPI : initialise `SQLAlchemyUserRepository` + `SQLAlchemyJobRepository`, démarre `TranscodeWorker` et la purge TTL, arrête proprement au shutdown.
- [x] **Tests API FastAPI (`tests/test_api.py`)**
  - [x] Register / Login (JWT Bearer + Cookie `HttpOnly`) / Logout / `/auth/me` / accès refusé sans token (`401`).
  - [x] Isolation propriétaire : utilisateur B ne peut ni lire, ni télécharger, ni supprimer un job de utilisateur A (`403`/`404`).
  - [x] Flux complet `POST /jobs/transcodes` → `PUT .../chunks` → `POST .../commit` → `GET /jobs/transcodes/{id}` → `GET /jobs/transcodes/{id}/download` (dont HTTP Range) → `DELETE /jobs/transcodes/{id}`.

---

## 3-4. Conteneurisation Docker (Petit VPS), CLI Serveur & Documentation

- [x] **Créer `Dockerfile`, `.dockerignore` et `docker-compose.yml`**
  - [x] Image Python 3.12 slim avec `ffmpeg`, utilisateur non-root `appuser`, volume persistant `/app/storage`.
  - [x] Configuration ressources recommandées (`cpus: "1.5"`, `mem_limit: "1536m"` dans `docker-compose.yml` pour petit VPS) et `PipelineConfig.from_env()`.
- [x] **Ajouter `python main.py serve` et `python main.py migrate` dans `main.py`** pour migrer la base et démarrer l'API + Worker simplement en local.
- [x] **Mettre à jour `README.md`, `run.md`, `run-web.md` et `contexts/architecture.md`** avec l'architecture Hexagonale par domaine métier, l'usage API (`curl` / PowerShell) et le lancement Docker.
