# 2026-12-09 13:03 — Conventions API (`HttpResponse` + libs) & Lois SQL normalisées

## 1. Objectif principal
Standardiser l'API REST FastAPI autour d'une enveloppe unique et de bibliothèques conventionnelles (`fastapi-pagination`, `fastapi-filter`), puis normaliser la couche `jobs` en vrai modèle relationnel extensible (`job_types` → `jobs` ← `transcode_jobs`) avant d'exposer les endpoints de transcodage.

## 2. Faits, lois et contraintes établis
- **Règle de travail stricte** : **toujours énoncer le problème et la solution avant de modifier ou d'écrire quoi que ce soit.**
- **Lois SQL / Modélisation (strictes)** :
  - **Zéro dénormalisation / pas de JSON blob** : modèle relationnel 3NF avec vraies tables et clés étrangères (`job_types` → `jobs` ← `transcode_jobs`, et demain `rclone_upload_jobs` etc.).
  - **Convention PK obligatoire** : toute clé primaire doit être nommée **`<entité>_id`** (ex. `job_type_id`, `job_id`, `user_id`, `file_id`, `status_id` — jamais `code` en PK ; `code` est une colonne `UNIQUE`).
  - **PK `BIGINT` + `uuid` unique obligatoire** : en base, toute PK `<entité>_id` est un **`BIGINT` auto-incrémenté** (jamais un UUID/string en PK) et chaque entité possède une colonne dédiée **`uuid` (`UNIQUE NOT NULL`)** pour l'exposition externe (URLs/API/JWT).
  - **Historique de statuts** : table `statuses` (`entity_name`, `code`, `label`) + tables `[entity_name]_statuses` (`file_statuses`, `job_statuses`).
- **Conventions API (`HttpResponse`)** :
  - Format unique : `{"status": "success"|"error", "code": int, "message": str, "data": ..., "meta": ...|null, "error": str|null}`.
  - Pas de double imbrication sur les collections (`data: [...]` directement, jamais `data: {"files": [...]}`) ; `DELETE` retourne `200 OK` avec `HttpResponse` sans `data` (`data: null`).
  - `GET /files` utilise `fastapi-pagination` + `fastapi-filter` (`?page=`, `?size=`, `?type=`, `?search=`, `?order_by=`) avec support `?paginated=false`.

## 3. État actuel
- `HttpResponse` (`status`, `code`, `message`, `data`, `meta`, `error`) + `fastapi-pagination` + `fastapi-filter` opérationnels (**101/101 tests `OK`**).

## 4. Prochaines étapes
- Normaliser `jobs` (`job_types` avec `job_type_id` PK + `code` UNIQUE → `jobs` ← `transcode_jobs`), retirer les anciennes colonnes/méthodes d'upload HTTP de `jobs`.
- Exposer ensuite les endpoints de transcodage autour de `file_id`.

---

# 2026-12-08 15:25 — Batch Kaggle / rclone & règles de validation

## 1. Objectif principal
Normaliser en batch les vidéos d'un Google Drive de 5 To (fichiers ≤ 8 Go max, ligne locale à Madagascar bridée à 5 Mo/s) vers un nouveau dossier MP4 Web sans jamais supprimer les originaux, en exécutant `main.py normalize` via `rclone` sur Kaggle.

## 2. Faits et contraintes établis
- **Règle de travail stricte** : **toujours exposer le problème identifié et la solution proposée avant de modifier ou d'écrire quoi que ce soit.**
- **Environnement Kaggle (`scripts/kaggle_batch.py`)** : dossiers temporaires forcés dans `/kaggle/temp/transcodage_batch` (hors limite 20 Go de `/kaggle/working/`), traitement 1 vidéo à la fois, suppression locale systématique (`in/` et `out/`), zéro suppression sur Drive, arrêt préventif à 11 h avant coupure Kaggle à 12 h.
- **Paramètres CLI & nommage** : `main.py normalize` avec `--device auto --lang fra --threads 4 --preset veryfast --crf 23 --no-log-file --json` ; nommage de sortie sans collision `<rel_path>.mp4` (`film.mkv.mp4`, `film.avi.mp4`).
- **Logs structurés & reprise** : journal `scripts/.log_<nom_dossier_source>` avec sections `[success]` et `[error]` (synchronisé sur Drive `<upload_dir>/`) et flag `--only-errors` pour ne retenter que les échecs ; streaming temps réel de `stderr` (`Popen` + `PYTHONUNBUFFERED=1`) + `--stats 15s --stats-one-line` sur `rclone`.
- **Auth & chemins `rclone`** : `resolve_rclone_config` gère `--rclone-conf`, `RCLONE_CONF_PATH`, `RCLONE_CONF` (env/Kaggle Secret) avec réparation automatique des `rclone.conf` aplatis sur 1 ligne par Kaggle Secrets (et support Base64) ; normalisation des `./` en début de chemin ; dépôt privé cloné sur Kaggle via Kaggle Secret `GITHUB_TOKEN` ; remote Drive actif : `gdrive_jellyfin`.

## 3. État actuel
- Créé et enrichi [kaggle_batch.py](file:///i:/Projects/transcodage/scripts/kaggle_batch.py) et [test_kaggle_batch.py](file:///i:/Projects/transcodage/tests/test_kaggle_batch.py).
- `ruff check` propre et suite complète `unittest` validée.

## 4. Prochaines étapes
- Pousser les mises à jour sur GitHub (`git push`), révoquer/regénérer l'ancien `client_secret` / `refresh_token` OAuth exposé en chat, puis relancer sur Kaggle (`--remote gdrive_jellyfin --source-dir "autre/animations"`).
- Surveiller le premier transfert et encodage en direct dans Kaggle pour identifier la cause exacte si une vidéo échoue (OOM, signal `-9`, timeout 2 h, ou erreur FFmpeg).

---

# 2026-12-07 19:32 — Modèle centré `files` & `GET /files/{file_id}/specifications`

## 1. Objectif principal
Construire le backend Python **`transcodage`** (CLI + API FastAPI + Worker asynchrone) pour stocker les fichiers uploadés de manière asynchrone (`files`), calculer/mettre en cache leurs spécifications Web (`GET /files/{file_id}/specifications`), puis normaliser les vidéos à la demande vers un **MP4 Web universel** (H.264 `libx264`, `yuv420p`, SDR `bt709`, max 1080p / 30 fps CFR, AAC-LC, `-movflags +faststart`) sur 1–2 vCPU / 1–2 Go RAM.

## 2. Faits et contraintes établis
- **Architecture Hexagonale & modulaire par domaine métier** (`contexts/architecture.md`) : séparation `domain/` → `services/` → `infrastructure/` → `worker/` → `api/` ; erreurs `TranscodeError` mappées dans `api/common/exception_handlers.py`.
- **Upload strictement découplé du transcodage** : l'upload sur `/files` enregistre un `StoredFile` (`type`: `video` | `audio` | `subtitle` | `image` | `other`, `mime_type`, `role`: `upload` | `output`, TTL `file_retention_hours = 24`) sans lancer de job.
- **Spécifications calculées à la demande & mises en cache DB** : `GET /files/{file_id}/specifications` (`?lang=`, `?full_health_check=false`, `?cache=true`) calcule `health`, `profile`, `compatibility_matrix` et `normalization_plan` au 1er appel (ou si `lang` change / `full_health_check=true` / `cache=false`), persiste dans `file_specifications`, puis sert depuis la DB (`cached: true`).
- **Endpoints supprimés volontairement** : contrôleurs HTTP `media-inspections` et `transcode-jobs` retirés de `api/app.py` (moteurs `domain/`, `services/`, `worker/` conservés intacts en Python).
- **Auth & outils** : JWT Bearer HS256 + Cookie `HttpOnly` (`transcodage_access_token`) + CORS React ; collection Bruno déplacée hors OneDrive dans `I:\Projects\transcodage\transcodage_collection` ; tests via `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`.

## 3. État actuel
- **Endpoints actifs (`system`, `auth`, `files`)** :
  - `GET /health`
  - `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`
  - `POST /files` (`201`) → `PUT /files/{file_id}/chunks` (`200`) → `POST /files/{file_id}/commit` (`200`)
  - `GET /files` (`?type=&role=&limit=`), `GET /files/{file_id}`, `GET /files/{file_id}/specifications` (`?lang=&full_health_check=&cache=`), `GET /files/{file_id}/download` (HTTP `Range` `206`), `DELETE /files/{file_id}` (`204`)
- **Base & Migrations Alembic** (`migrations/versions/`) : `0001_initial`, `0002_files_table`, `0003_file_specifications` (`users`, `files`, `file_specifications`, `jobs`).
- **Worker & Rétention** : `TranscodeWorker` (1 job à la fois, préserve les sources `files`, enregistre `output_file_id`, purge TTL `purge_expired_jobs()` & `purge_expired_files()`).
- **Suite de tests** : **86/86 tests `OK`** (`Ran 86 tests in 11.343s`).

## 4. Prochaines étapes
- Redémarrer `python main.py serve --host 127.0.0.1 --port 8000` (applique `0003_file_specifications` au boot) et importer `http://127.0.0.1:8000/openapi.json` dans **Bruno** (`I:\Projects\transcodage\transcodage_collection`).
- Concevoir et exposer les futurs endpoints de lancement/suivi de transcodage autour de `file_id` (sur la base du `JobService` et du `TranscodeWorker` déjà testés).
- Brancher le frontend **React** (auth Cookie `HttpOnly`, upload chunké `/files`, consultation `GET /files/{file_id}/specifications`).

---

# 2026-12-07 18:11 — Fin Sprint 3 & Exposition `/media/inspections`

## 1. Objectif principal
Construire le backend Python **`transcodage`** (CLI + API FastAPI + Worker asynchrone) capable d'analyser et normaliser n'importe quelle vidéo entrante vers un **MP4 Web universel** (H.264 `libx264`, `yuv420p`, SDR `bt709`, max 1080p / 30 fps CFR, AAC-LC, `-movflags +faststart`) sur matériel modeste (1–2 vCPU, 1–2 Go RAM).

## 2. Faits et contraintes établis
- **Architecture Hexagonale & modulaire par domaine métier** (`contexts/architecture.md`) : séparation stricte `domain/` → `services/` → `infrastructure/` → `worker/` → `api/` (zéro fichier `.py` fourre-tout ; erreurs métier `TranscodeError` centralisées dans `api/common/exception_handlers.py`).
- **Worker borné** : `TranscodeWorker` exécute **1 job à la fois** ; reprise des jobs `RUNNING` en `PENDING` au redémarrage (`recover_interrupted_jobs()`) et purge TTL périodique (`purge_expired_jobs()`).
- **Auth hybride** : `JWT Bearer HS256` + Cookie `HttpOnly` (`transcodage_access_token`) + `CORSMiddleware` pour le frontend React.
- **Upload streamé en 3 étapes** (sans `multipart` sur `/jobs/transcodes`) : `POST /jobs/transcodes` (init JSON, `201`) → `PUT /jobs/transcodes/{job_id}/chunks` (binaire `request.stream()`, `200`, `?offset=`) → `POST /jobs/transcodes/{job_id}/commit` (`202`, réveille le worker).
- **Conventions REST & outils** : préfixes `/jobs/transcodes` et `/media/inspections` (`media` = pluriel collectif en anglais) ; tests API effectués sous **Bruno** (`transcodage_collection/`, guide dans `run-api.md`) ; tests unitaires via `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`.

## 3. État actuel
- **Sprints 1, 2 et 3 terminés et fonctionnels** :
  - **System & Auth** : `GET /health`, `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`.
  - **Transcodes** : `POST /jobs/transcodes`, `PUT /jobs/transcodes/{job_id}/chunks`, `POST /jobs/transcodes/{job_id}/commit`, `GET /jobs/transcodes`, `GET /jobs/transcodes/{job_id}`, `GET /jobs/transcodes/{job_id}/download` (HTTP `Range` `206`), `DELETE /jobs/transcodes/{job_id}` (`204`).
  - **Inspections média** : `POST /media/inspections`, `POST /media/inspections/health`, `POST /media/inspections/jobs/{job_id}` (`MediaInspectionService` + `MediaInspectionsController` exposant `check_health`, `MediaProfile`, matrice Web et `NormalizationPlan`).
  - **Infra & CLI** : `main.py migrate`, `main.py serve`, `PipelineConfig.from_env()`, migrations Alembic (`migrations/`), `Dockerfile` et `docker-compose.yml`.
- **Suite de tests** : **84/84 tests `OK`** (`Ran 84 tests in 13.650s`).

## 4. Prochaines étapes
- Mettre à jour / tester les routes dans **Bruno** (`http://127.0.0.1:8000/openapi.json` ou `transcodage_collection/`) avec le scénario complet de `run-api.md`.
- Brancher le frontend **React** (login cookie `HttpOnly`, upload chunké `PUT .../chunks`, suivi temps réel, lecture `/download`, pré-inspection `/media/inspections`).
- Extensions futures possibles : quotas/abonnements (`billing/`), webhooks (`webhooks/`), stockage objet (`S3` / `R2` via `StorageBackend`).
