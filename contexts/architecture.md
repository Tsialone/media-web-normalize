# Project Architecture — Hexagonal & Modular by Business Domain

This document describes the software architecture of the **`transcodage`** CLI backend, designed to remain strictly tested in **OOP** with clean separation between domain logic, orchestration pipelines, and technical adapters.

---

## 1. Guiding Principles

1. **Strict separation of concerns (zero catch-all `.py` files)**:
   - Each responsibility lives in its own package (`config/`, `domain/`, `infrastructure/`, `pipeline/`).
2. **Hexagonal Architecture (Ports & Adapters)**:
   - The domain core (`domain/`) **never** depends on subprocess details (`subprocess`) or disk layout specifics.
   - The domain defines **Ports** (`typing.Protocol`, e.g., `CommandRunner`), and `infrastructure/` provides interchangeable **Adapters** (`SubprocessMediaRunner`).
3. **Rich Domain (Entities, Value Objects, Invariants)**:
   - Entities (`BaseVideo`, `SourceVideo`, `VideoSegment`) and Value Objects (`PartSelection`, `MediaProfile`, `NormalizationPlan`) carry their own **invariants** and **validation rules**.
   - Pipelines (`pipeline/`) orchestrate workflows without duplicating domain rules.
4. **Centralized Exception Hierarchy**:
   - The domain and pipelines only raise domain exceptions (`TranscodeError` and subclasses).

---

## 2. Layer & Package Map

```text
src/transcodage/
├── config/                       # Typed configuration (PipelineConfig, WebCompatibilityCriteria)
├── domain/                       # Pure domain core (zero subprocess/framework dependencies)
│   ├── common/                   # Domain exceptions (TranscodeError...)
│   └── media/                    # FFmpeg video engine (BaseVideo, SourceVideo, VideoSegment, WebCompatibilityEvaluator, NormalizationPlanner...)
├── infrastructure/               # Technical adapters implementing Ports
│   ├── media/                    # SubprocessMediaRunner, FFmpegCommandBuilder, FFmpegProgress, Workspace
│   └── observability/            # LoggingConfigurator
└── pipeline/                     # Orchestration pipelines (inspection.py, normalization.py)
```

---

## 3. Execution Flow (CLI to Infrastructure)

```text
CLI Command (main.py)
   │
   ▼
[ pipeline/*_pipeline.py ]   ──► Orchestrates splitting, health checks, inspection, and normalization
   │
   ├──► [ domain/media/* ]   (BaseVideo, SourceVideo, VideoSegment, WebCompatibilityEvaluator, NormalizationPlanner)
   │
   └──► [ CommandRunner Protocol ]
              ▲ implemented by
        [ infrastructure/media/SubprocessMediaRunner ]  (ffmpeg / ffprobe)
```
