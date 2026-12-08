# Guide Backend Web & API (`run-web.md`)

> **État actuel (Sprint 3 complet)** :
> - **Disponible** : socle SQLAlchemy + Alembic, `TranscodeWorker` séquentiel (1 job à la fois + progression temps réel + purge TTL), **API REST FastAPI** (`/health`, `/auth/*`, `/jobs/*`, Swagger `/docs`), commandes CLI `main.py serve` / `migrate`, et conteneurisation **Docker**.

---

## 1. Prérequis environnement

Sur cette machine, les dépendances backend (`sqlalchemy`, `alembic`, `fastapi`, `uvicorn`, `python-multipart`, `httpx`) sont installées dans **`.venv`**. Utilisez donc toujours `.venv\Scripts\python.exe` (ou activez le virtualenv).

```powershell
.\.venv\Scripts\Activate.ps1
```

*(Si besoin de réinstaller les dépendances : `.\.venv\Scripts\python.exe -m pip install -e ".[dev]"`.)*

---

## 2. Lancer les tests Sprint 3-1 & 3-2

### Tests ciblés Sprint 3-1 (stockage, auth JWT, Alembic, dépôts SQLAlchemy)

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_sprint3_storage_db -v
```

### Tests ciblés Sprint 3-2 (`TranscodeWorker` séquentiel + intégration FFmpeg)

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_worker -v
```

### Tests ciblés Sprint 3-3 (API FastAPI, Auth JWT, isolation & upload/download)

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_api -v
```

### Suite complète (Sprints 1, 2, 3-1, 3-2 et 3-3)

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## 2bis. Lancer et tester l'API FastAPI en local (`main.py serve`)

Démarrer le serveur API + Worker directement via `main.py` :

```powershell
.\.venv\Scripts\python.exe main.py serve --host 127.0.0.1 --port 8000
```

*(Ou en mode rechargement dev : `.\.venv\Scripts\python.exe main.py serve --host 127.0.0.1 --port 8000 --reload`.)*

---

## 2ter. Déploiement Docker (Petit VPS : 1.5 vCPU / 1536 Mo RAM)

```powershell
# Définir un vrai secret JWT en production avant de lancer
$env:TRANSCODAGE_JWT_SECRET_KEY = "votre-cle-secrete-longue-et-aleatoire"
docker compose up --build -d
docker compose logs -f
```

Variables d'environnement supportées par `PipelineConfig.from_env()` :
- `TRANSCODAGE_STORAGE_DIR` (racine `inputs/`, `api_inputs/`, `outputs/`, `segments/`, `logs/`)
- `TRANSCODAGE_DATABASE_URL` (défaut : `sqlite:///storage/transcodage.db`)
- `TRANSCODAGE_JWT_SECRET_KEY`, `TRANSCODAGE_JWT_EXPIRE_MINUTES`
- `TRANSCODAGE_AUTH_COOKIE_NAME`, `TRANSCODAGE_AUTH_COOKIE_SECURE`, `TRANSCODAGE_AUTH_COOKIE_SAMESITE`
- `TRANSCODAGE_CORS_ORIGINS` (ex. `http://localhost:5173,https://app.tondomaine.com`)
- `TRANSCODAGE_JOB_RETENTION_HOURS`, `TRANSCODAGE_MAX_FILE_SIZE_MB`
- `TRANSCODAGE_PROCESSING_DEVICE`, `TRANSCODAGE_FFMPEG_PRESET`, `TRANSCODAGE_FFMPEG_THREADS`, `TRANSCODAGE_LOG_LEVEL`

---

## 2quater. Intégration Frontend React (Cookie `HttpOnly` + `<video>`)

L'API supporte les **2 modes en parallèle** :
- **React / Navigateur** : `POST /auth/login` pose un cookie `HttpOnly` (`transcodage_access_token`) et `POST /auth/logout` le supprime. Aucun stockage dans `localStorage` nécessaire.
- **API / Swagger / `curl`** : `Authorization: Bearer <token>` reste toujours accepté.

Exemple React (`fetch` avec `credentials: "include"`) :

```ts
// Login : le cookie HttpOnly est posé automatiquement par le navigateur
await fetch("http://127.0.0.1:8000/auth/login", {
  method: "POST",
  credentials: "include",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ email, password }),
});

// Upload chunké recommandé pour gros fichiers React (0% -> 100% côté client) :
// 1) POST /jobs/transcodes (JSON) -> job_id
// 2) Boucle PUT /jobs/transcodes/${jobId}/chunks?offset=${offset} (Blob slice 8 Mo, credentials: "include")
// 3) POST /jobs/transcodes/${jobId}/commit -> 202 Accepted

// Lecture vidéo directe dans React (streaming HTTP Range 206 + cookie HttpOnly)
// <video controls src={`http://127.0.0.1:8000/jobs/transcodes/${jobId}/download`} />
```

- Documentation interactive Swagger : [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- Vérification de santé : `http://127.0.0.1:8000/health`

*(Pour le parcours complet Bruno / Postman, consultez [run-api.md](run-api.md).)*

---

## 3. Tester les migrations Alembic en local

La base SQLite par défaut est `storage/transcodage.db` (configurée dans `alembic.ini` et `PipelineConfig.database_url`).

```powershell
New-Item -ItemType Directory -Force -Path storage | Out-Null
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe current
```

Vérifier les tables créées dans SQLite (`alembic_version`, `users`, `jobs`) :

```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; con = sqlite3.connect('storage/transcodage.db'); print(con.execute(\"SELECT name FROM sqlite_master WHERE type='table'\").fetchall())"
```

---

## 4. Test manuel bout-en-bout (User + JWT + Upload + File de jobs)

Ce script PowerShell exécute le cycle complet **3-1** sur `storage/transcodage.db` et `storage/api_inputs/` :

```powershell
.\.venv\Scripts\python.exe -c @"
import io
from datetime import datetime, timedelta, timezone
from transcodage import (
    DatabaseManager,
    JobStatus,
    LocalStorageBackend,
    PasswordHasher,
    PipelineConfig,
    SQLAlchemyJobRepository,
    SQLAlchemyUserRepository,
    TokenService,
    TranscodeJob,
    User,
)

config = PipelineConfig()
db = DatabaseManager(config.database_url)
db.run_migrations()

storage = LocalStorageBackend(config)
hasher = PasswordHasher()
tokens = TokenService(config.jwt_secret_key, config.jwt_expire_minutes)
users = SQLAlchemyUserRepository(db)
jobs = SQLAlchemyJobRepository(db)

# 1. Créer un utilisateur (ou le récupérer s'il existe déjà)
email = 'demo@example.com'
user = users.get_by_email(email)
if user is None:
    user = users.create_user(
        User(
            user_id='usr-demo-1',
            email=email,
            username='demo',
            password_hash=hasher.hash_password('mon-mot-de-passe'),
            is_active=True,
            created_at=datetime.now(timezone.utc),
        )
    )

# 2. Vérifier mot de passe + générer/décoder un JWT HS256
assert hasher.verify_password('mon-mot-de-passe', user.password_hash)
jwt_token = tokens.create_access_token(user_id=user.user_id, email=user.email)
claims = tokens.decode_access_token(jwt_token)
print('JWT claims:', claims)

# 3. Upload streamé + enqueue + cycle de vie du job
job_id = 'job-demo-0001'
jobs.delete_job(job_id)
in_path, in_size = storage.save_upload(job_id, 'sample.mkv', io.BytesIO(b'fake-video-bytes' * 100))

jobs.enqueue(
    TranscodeJob(
        job_id=job_id,
        user_id=user.user_id,
        source_filename='sample.mkv',
        input_path=in_path,
        output_path=None,
        status=JobStatus.PENDING,
        input_size_bytes=in_size,
        preferred_audio_lang='fra',
    )
)

claimed = jobs.claim_next_pending()
print('Claimed:', claimed.job_id, claimed.status)

jobs.update_progress(job_id, 55.0, 'Normalisation en cours')
out_path = storage.output_path_for(job_id, 'sample.mkv')
completed = jobs.mark_completed(
    job_id,
    output_path=out_path,
    action='direct-stream',
    output_size_bytes=1024,
    web_score_percent=100.0,
    expires_at=datetime.now(timezone.utc) + timedelta(hours=config.job_retention_hours),
)
print('Completed:', completed.status, completed.progress_percent, completed.output_path)
print('Jobs de usr-demo-1:', [j.job_id for j in jobs.list_by_user(user.user_id)])

storage.delete_job_files(job_id)
db.dispose()
"@
```

*(Pour réinitialiser la base locale après vos tests, supprimez simplement `storage/transcodage.db`.)*
