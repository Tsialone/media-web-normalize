#07/12/2026

# Architecture du Projet — Hexagonale & Modulaire par Domaine Métier

Ce document décrit l'architecture logicielle du backend **`transcodage`**, conçue pour supporter un **métier évolutif et poussé** (comptes, droits d'accès, file persistante, futur système de quotas/abonnements/facturation/webhooks) tout en restant strictement testée en **POO**.

---

## 1. Principes directeurs

1. **Séparation stricte par domaine métier (zéro fichier `.py` fourre-tout)** :
   - Chaque métier possède son propre package dans chaque couche (`users/`, `auth/`, `jobs/`, `system/`).
   - Aucun fichier transverse unique du type `repositories.py` ou `schemas.py` géant qui mélange plusieurs métiers.
2. **Architecture Hexagonale (Ports & Adapters)** :
   - Le cœur métier (`domain/` + `services/`) ne dépend **jamais** d'un framework web (`FastAPI`), d'un ORM (`SQLAlchemy`) ni d'un backend disque/cloud (`LocalStorageBackend` / `S3`).
   - Le domaine définit des **Ports** (`typing.Protocol`, ségrégués selon le principe **ISP**), et `infrastructure/` fournit les **Adapters** interchangeables.
3. **Domaine riche (Entités, Value Objects, Invariants)** :
   - Les entités (`User`, `TranscodeJob`, `BaseVideo`, `SourceVideo`, `VideoSegment`) et Value Objects (`JobParameters`, `PartSelection`) portent leurs propres **invariants** et **machines d'état**.
   - Les cas d'usage (`services/`) orchestrent sans dupliquer de règles métier ; les contrôleurs HTTP (`api/`) restent des adaptateurs minces.
4. **Gestion d'erreurs centralisée** :
   - Le domaine et les services ne lèvent que des exceptions métier (`TranscodeError`).
   - Un handler unique (`api/common/exception_handlers.py`) traduit automatiquement chaque exception domaine en code HTTP (`400`, `401`, `403`, `404`, `409`, `413`).

---

## 2. Cartographie des couches et packages

```text
src/transcodage/
├── domain/                       # Cœur métier pur (zéro FastAPI, zéro SQLAlchemy, aucun .py nu)
│   ├── common/                   # Exceptions métier (TranscodeError...) + StorageBackend
│   ├── users/                    # Entité User + Port UserRepository
│   ├── files/                    # Entité StoredFile, FileSpecifications + Ports FileReadStore/FileWriteStore/FileSpecificationsRepository
│   ├── jobs/
│   │   └── transcodes/           # TranscodeJob, JobStatus, JobParameters, Ports ségrégués
│   ├── auth/                     # Ports PasswordHasherPort, TokenServicePort
│   └── media/                    # Moteur vidéo FFmpeg (BaseVideo, SourceVideo, VideoSegment, WebCompatibilityEvaluator, NormalizationPlanner...)
│
├── services/                     # Couche Application (Use Cases 100% Python pur)
│   ├── auth/                     # AuthService (register, authenticate, verify_token)
│   ├── files/                    # FileService (uploads async) + FileSpecificationsService (calcul + cache DB)
│   ├── jobs/
│   │   └── transcodes/           # JobService (création sur file_id existant, consultation et suppression des jobs)
│   └── media/
│       └── inspections/          # MediaInspectionService (santé, profil, matrice Web, décision sur file_id)
│
├── infrastructure/               # Adaptateurs techniques implémentant les Ports (aucun .py nu)
│   ├── persistence/              # DatabaseManager + ORM SQLAlchemy + Alembic + User/File/Job Repositories
│   ├── security/                 # PasswordHasher (scrypt), TokenService (JWT HS256)
│   ├── storage/                  # LocalStorageBackend (storage/files & storage/outputs, extensible S3/R2)
│   ├── media/                    # SubprocessMediaRunner, FFmpegCommandBuilder, FFmpegProgress, Workspace
│   └── observability/            # LoggingConfigurator
│
├── worker/                       # Exécution asynchrone bornée (1 job à la fois)
│   └── transcode_worker.py       # TranscodeWorker (conserve les fichiers sources sous TTL, crée les sorties dans `files`)
│
└── api/                          # Adaptateur HTTP FastAPI découpé par domaine métier
    ├── common/                   # AppContainer, dependencies, exception_handlers
    ├── auth/                     # DTOs + AuthController (/auth/*)
    ├── files/                    # DTOs + FilesController (/files/* dont GET /files/{id}/specifications)
    ├── system/                   # DTOs + SystemController (/health)
    └── app.py                    # Point d'entrée Uvicorn create_app()
```

---

## 3. Flux d'une requête (de HTTP jusqu'à l'Infrastructure)

```text
Requête HTTP
   │
   ▼
[ api/<metier>/controller.py ]   ──► Valide le format HTTP / multipart / query params
   │
   ▼
[ services/<metier>/*_service.py ] ──► Orchestre le cas d'usage via les Ports
   │
   ├──► [ domain/<metier>/entities.py & value_objects.py ]  (Invariants & transitions d'état)
   │
   └──► [ domain/<metier>/ports.py ]
              ▲ implémenté par
        [ infrastructure/* ]  (SQLite/PostgreSQL, Disque/S3, JWT/scrypt, FFmpeg)
```

En cas d'erreur métier (`AuthorizationError`, `JobStateConflictError`, `JobNotFoundError`, `DuplicateUserError`, `ResourceLimitError`, etc.), l'exception remonte jusqu'à **`api/common/exception_handlers.py`**, qui garantit une réponse JSON et un statut HTTP uniformes sur toute l'API.

---

## 4. Ports ségrégués (ISP) pour les Jobs

Plutôt qu'une seule interface géante à 15+ méthodes, `domain/jobs/transcodes/ports.py` sépare les contrats selon le consommateur réel :

- **`JobReadStore`** (`get`, `list_by_user`, `count_by_status`) : lecture côté applicatif.
- **`JobWriteStore`** (`enqueue`, `delete_job`) : création et suppression applicatives.
- **`WorkerJobStore`** (`claim_next_pending`, `update_progress`, `mark_completed`, `mark_failed`, `recover_interrupted_jobs`, `list_expired_jobs`, `delete_job`) : cycle de vie exclusif du `TranscodeWorker`.
- **`JobQueueNotifier`** (`notify`) : réveil du worker à l'arrivée d'un job.

Côté infrastructure, `SQLAlchemyJobRepository` satisfait structurellement ces `Protocol` sans exposer SQLAlchemy au domaine ni aux services.

---

## 5. Guide d'extension : ajouter un nouveau domaine métier demain

Exemple pour ajouter **les quotas / abonnements (`billing/`)** ou **les webhooks (`webhooks/`)** :

1. Créer `domain/<nouveau_metier>/` (`entities.py`, `value_objects.py`, `policies.py`, `ports.py`, `__init__.py`).
2. Ajouter les éventuelles exceptions héritant de `TranscodeError` dans `domain/common/exceptions.py` et les mapper dans `api/common/exception_handlers.py`.
3. Créer `services/<nouveau_metier>/` pour orchestrer les cas d'usage (ou appeler une policy du domaine depuis `JobService`).
4. Implémenter les nouveaux adaptateurs dans `infrastructure/` + migration Alembic dans `migrations/versions/`.
5. Exposer si besoin `api/<nouveau_metier>/` (`schemas.py`, `controller.py`, `__init__.py`) et enregistrer son contrôleur dans `api/app.py`.

**Aucun fichier existant d'un autre métier n'a besoin d'être transformé en fourre-tout.**
