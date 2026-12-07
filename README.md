# Transcodage — Normalisation Vidéo Web Optimisée

Pipeline Python orienté objet destiné à normaliser n'importe quelle vidéo en entrée vers un **MP4 universel ultra-optimisé pour le web** (`H.264` + `AAC` + `faststart`), conçu pour fonctionner de manière fiable sous **ressources matérielles limitées** (1–2 vCPU, 1–2 Go de RAM, sans GPU).

> **État actuel** : **Sprint 2 terminé** — inspection complète, matrice de compatibilité Web, moteur de décision (`REMUX` / `TRANSCODE_*`) et normalisation MP4 Web opérationnels via [main.py](main.py) (voir [run.md](run.md)).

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

Le projet suit une séparation claire entre **métier (`domain/`)**, **plomberie système (`infrastructure/`)**, **configuration (`config/`)** et **orchestration (`pipeline/`)** :

```text
transcodage/
├── contexts/                   # Documents de cadrage, contraintes et workflow
│   ├── context.md
│   ├── problems.md
│   └── workflow-dev.md
├── storage/                    # Dossiers médias et logs locaux (ignorés par Git)
│   ├── inputs/                 # Déposez ici vos vidéos sources à tester
│   ├── logs/                   # Fichiers de logs rotatifs (transcodage.log)
│   ├── outputs/                # Vidéos MP4 normalisées pour le web
│   └── segments/               # Segments générés par job (<job_id>/)
├── todos/                      # Suivi des sprints
│   ├── sprint-1.md
│   └── sprint-2.md
├── main.py                     # Point d'entrée CLI (normalize, check-web, inspect, check, split)
├── run.md                      # Guide des commandes d'exécution
├── src/transcodage/
│   ├── config/                 # Configuration typée (PipelineConfig)
│   ├── domain/                 # Modèles, exceptions et entités vidéo OOP
│   │   ├── exceptions.py       # TranscodeError et sous-classes métier
│   │   ├── models.py           # HealthReport, MediaProfile, ContainerInfo, etc.
│   │   └── video.py            # BaseVideo (mère) -> SourceVideo & VideoSegment
│   ├── infrastructure/         # Interface système & gestion disque
│   │   ├── runner.py           # CommandRunner (Protocol) & SubprocessMediaRunner
│   │   └── workspace.py        # Dossier temporaire isolé par job (Workspace)
│   └── pipeline/               # Orchestration du flux d'analyse
│       └── inspection.py       # InspectionPipeline
├── tests/                      # Tests unitaires
│   └── test_skeleton.py
└── pyproject.toml              # Métadonnées et configuration du package Python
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

Le cœur actuel n'utilise aucune dépendance externe Python (bibliothèque standard uniquement).

### Lancer les tests (sans installation requise)

```bash
python -m unittest discover -s tests -v
```

### Installation en mode développement *(optionnel)*

Si vous souhaitez installer le package localement et utiliser `pytest` / `ruff` :

```bash
pip install -e ".[dev]"
pytest
```

---

## Documentation & Suivi

- **Cadrage projet & contraintes ressources** : [contexts/context.md](contexts/context.md)
- **Problématiques web, multi-langue, sous-titres & entrées piégées** : [contexts/problems.md](contexts/problems.md)
- **Workflow d'analyse & de décision** : [contexts/workflow-dev.md](contexts/workflow-dev.md)
- **Plan d'implémentation Sprint 1** : [todos/sprint-1.md](todos/sprint-1.md)
