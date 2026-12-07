# Transcodage — Normalisation Vidéo Web Optimisée

Pipeline Python orienté objet destiné à normaliser n'importe quelle vidéo en entrée vers un **MP4 universel ultra-optimisé pour le web** (`H.264` + `AAC` + `faststart`), conçu pour fonctionner de manière fiable sous **ressources matérielles limitées** (1–2 vCPU, 1–2 Go de RAM, sans GPU).

> **État actuel** : **Sprint 3 terminé** — Moteur CLI ([main.py](main.py)), **API REST FastAPI** sécurisée (JWT Bearer, ownership par utilisateur), **file persistante SQLite + Alembic**, **worker séquentiel 1-job** avec progression temps réel, et déploiement **Docker** pour petit VPS (voir [run.md](run.md) et [run-web.md](run-web.md)).

---

## Prérequis

- **Python** `>= 3.11`
- **FFmpeg** et **FFprobe** installés et accessibles dans le `PATH`

Vérification rapide :

```bash
python --version
ffmpeg -version
ffprobe -version
```

---

## Architecture du projet

Le projet suit une **architecture Hexagonale (Ports & Adapters) modulaire par domaine métier** détaillée dans [contexts/architecture.md](contexts/architecture.md) :

```text
transcodage/
├── contexts/                   # Cadrage, architecture, problèmes et workflow
├── migrations/                 # Migrations Alembic (users, jobs)
├── storage/                    # Stockage local, SQLite et logs (ignoré par Git)
├── todos/                      # Suivi des sprints (sprint-1.md .. sprint-3.md)
├── main.py                     # CLI (normalize, check-web, inspect, check, split, migrate, serve)
├── Dockerfile / docker-compose.yml  # Déploiement petit VPS (1.5 vCPU, 1536 Mo RAM)
├── run.md & run-web.md         # Guides d'exécution CLI, API FastAPI et Docker
├── src/transcodage/
│   ├── config/                 # Configuration typée & variables d'env (PipelineConfig.from_env)
│   ├── domain/                 # Cœur métier pur + Ports (common/, users/, auth/, jobs/, media/)
│   ├── services/               # Cas d'usage applicatifs purs (auth/, jobs/)
│   ├── infrastructure/         # Adaptateurs (persistence/, security/, storage/, media/, observability/)
│   ├── pipeline/               # Orchestration vidéo (inspection.py, normalization.py)
│   ├── worker/                 # Worker séquentiel 1-job (transcode_worker.py)
│   └── api/                    # Adaptateur HTTP FastAPI par domaine (common/, auth/, jobs/, system/, app.py)
├── tests/                      # 81 tests unitaires et d'intégration
└── pyproject.toml              # Dépendances et métadonnées Python
```

### Modèle Orienté Objet

```text
BaseVideo (classe mère concrète : path, config, runner)
  ├── check_health() -> HealthReport
  ├── extract_profile() -> MediaProfile
  ├── evaluate_compatibility() -> CompatibilityMatrixReport
  ├── plan_normalization() -> NormalizationPlan
  ├── normalize(output_path) -> NormalizationResult
  │
  ├── SourceVideo(BaseVideo)
  │     └── split(workspace, parts) -> list[VideoSegment]
  │
  └── VideoSegment(BaseVideo)
        └── (index, duration_seconds, is_temporary, parent_path)
```

- `BaseVideo` porte les comportements communs à toute vidéo existante sur disque.
- `SourceVideo` et `VideoSegment` héritent de `BaseVideo` sans duplication de logique.
- `CommandRunner` isole les appels `ffmpeg` / `ffprobe` pour faciliter les tests unitaires sans exécuter de processus système.

---

## Où placer vos vidéos ?

- **Vidéos sources (entrée)** : placez vos vidéos de test dans **`storage/inputs/`** (chemin par défaut `default_source_dir` dans [settings.py](src/transcodage/config/settings.py)).
- **Vidéos normalisées (sortie)** : générées par défaut dans **`storage/outputs/<nom_du_fichier>.mp4`** (`default_output_dir`).
- **Segments découpés (temporaires)** : générés automatiquement par job dans **`storage/segments/<job_id>/`** (`default_segments_dir`).

Le dossier `storage/` est ignoré dans [.gitignore](.gitignore) pour éviter d'envoyer de gros fichiers vidéo sur Git.

---

## Prise en main & Tests

### Installation locale (avec `.venv`)

```bash
pip install -e ".[dev]"
```

### Lancer les tests (unitaires + intégration FFmpeg + API FastAPI)

```bash
python -m unittest discover -s tests -v
```

### Démarrer l'API Web & le Worker

```bash
# En local
python main.py serve --host 127.0.0.1 --port 8000

# Ou via Docker (petit VPS)
docker compose up --build -d
```

---

## Documentation & Suivi

- **Architecture Hexagonale & Domaines** : [contexts/architecture.md](contexts/architecture.md)
- **Cadrage projet & contraintes ressources** : [contexts/context.md](contexts/context.md)
- **Problématiques web, multi-langue, sous-titres & entrées piégées** : [contexts/problems.md](contexts/problems.md)
- **Workflow d'analyse & de décision** : [contexts/workflow-dev.md](contexts/workflow-dev.md)
- **Guides d'exécution** : [run.md](run.md) (CLI) · [run-web.md](run-web.md) (API FastAPI & Docker)
- **Suivi Sprints** : [todos/sprint-1.md](todos/sprint-1.md) · [todos/sprint-2.md](todos/sprint-2.md) · [todos/sprint-3.md](todos/sprint-3.md)
