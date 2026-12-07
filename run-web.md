# Guide Backend Web & API (`run-web.md`)

> **État actuel (Sprints 3-1 & 3-2 terminés)** :
> - **Disponible** : socle persistant backend (`LocalStorageBackend`, utilisateurs `User` + hachage `scrypt` + JWT HS256, ORM SQLAlchemy, migrations **Alembic**, dépôts `SQLAlchemyUserRepository` / `SQLAlchemyJobRepository`) et `TranscodeWorker` séquentiel (1 job à la fois, progression temps réel, purge des entrées et TTL).
> - **À venir** : API REST FastAPI (3-3) et commandes `main.py serve` / `migrate` + Docker (3-4).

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

### Suite complète (Sprints 1, 2, 3-1 et 3-2)

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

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
