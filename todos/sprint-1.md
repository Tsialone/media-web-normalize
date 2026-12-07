# Sprint 1 — Socle Orienté Objet, Découpage, Vérification & Extraction

**Objectif du Sprint 1** : Mettre en place l'architecture Python **strictement orientée objet (modèle riche)** et réaliser les trois premières étapes du workflow défini dans [workflow-dev.md](../contexts/workflow-dev.md) : **découpage**, **vérification de santé** et **extraction des points clés**.

> **Contrainte de conception** : Pas de code procédural ni de classes-verbes anémiques (`VideoSplitter`, `VideoChecker`, etc.). La logique métier est portée par les **vrais objets du domaine** via une **classe mère concrète `BaseVideo`** dont héritent `SourceVideo` et `VideoSegment`.

---

## Architecture OOP cible (Sprint 1)

```text
BaseVideo (classe mère concrète : path, config, runner)
  ├── check_health() -> HealthReport
  ├── extract_profile() -> MediaProfile
  │
  ├── SourceVideo(BaseVideo)
  │     └── split(workspace: Workspace) -> list[VideoSegment]
  │
  └── VideoSegment(BaseVideo)
        └── (index, duration_seconds, is_temporary, parent_path)
            hérite directement de check_health() et extract_profile()
```

Objets collaborateurs :
- **`CommandRunner`** (`Protocol` / interface) → contrat d'exécution système (`run_ffprobe`, `run_ffmpeg`) pour isoler les tests ; implémenté par **`SubprocessMediaRunner`**.
- **`Workspace`** → représente le dossier temporaire isolé d'un job (`create`, `segment_pattern`, `cleanup`).
- **`PipelineConfig`** → configuration typée (`segment_minutes`, limites taille/durée, timeouts, `temp_root_dir`).
- **`InspectionPipeline`** → orchestre le flux (`SourceVideo` → `split` → `VideoSegment.check_health()` → `VideoSegment.extract_profile()` → `Workspace.cleanup()`).

---

## 1. Initialisation du projet (Squelette OOP — classes, méthodes et modèles)

- [x] **Initialiser la structure Python du projet**
  - [x] Créer `pyproject.toml` (Python >= 3.11, dépendances minimales, config `pytest` / `ruff`).
  - [x] Créer l'arborescence sous `src/transcodage/` et `tests/` :
    - `config/` (`PipelineConfig`)
    - `domain/` (modèles de données, exceptions métier, `BaseVideo`, `SourceVideo`, `VideoSegment`)
    - `infrastructure/` (`CommandRunner`, `SubprocessMediaRunner`, `Workspace`)
    - `pipeline/` (`InspectionPipeline`)
- [x] **Définir la configuration & les exceptions métier**
  - [x] `PipelineConfig` (`segment_minutes`, `max_file_size_mb`, `max_duration_seconds`, `probe_timeout_seconds`, `split_timeout_seconds`, `health_timeout_seconds`, `temp_root_dir`).
  - [x] Hiérarchie d'exceptions : `TranscodeError` (base), `InvalidMediaError`, `CorruptedMediaError`, `MediaSplitError`, `CommandTimeoutError`, `ResourceLimitError`.
- [x] **Définir les modèles de domaine (Value Objects / Dataclasses)**
  - [x] `HealthReport` (`is_healthy`, `errors`, `warnings`, `has_video_stream`, `decode_errors_count`).
  - [x] `ContainerInfo`, `VideoStreamInfo`, `AudioStreamInfo`, `SubtitleStreamInfo` et l'agrégat `MediaProfile`.
- [x] **Créer les squelettes des classes & signatures de méthodes (sans logique lourde)**
  - [x] `CommandRunner` (`Protocol`) et `SubprocessMediaRunner`.
  - [x] `Workspace` (méthodes `prepare()`, `path_for(...)`, `cleanup()`, support context manager `__enter__`/`__exit__`).
  - [x] `BaseVideo` (classe mère concrète avec signatures `check_health()` et `extract_profile()`).
  - [x] `SourceVideo(BaseVideo)` (signature `split(workspace: Workspace) -> list[VideoSegment]`).
  - [x] `VideoSegment(BaseVideo)` (attributs `index`, `duration_seconds`, `is_temporary`, `parent_path`).
  - [x] `InspectionPipeline` (signature `inspect(input_path: Path)`).

---

## 2. Découpage sur `SourceVideo` (`SourceVideo.split`)

- [x] **Implémenter `SourceVideo.split(workspace: Workspace) -> list[VideoSegment]`**
  - [x] Contrôle préalable minimal : existence du fichier, taille `<= max_file_size_mb`, lecture rapide de la durée via `CommandRunner`.
  - [x] Si `duration <= X minutes` : retourner `[VideoSegment(..., index=0, is_temporary=False)]` pointant vers la source, sans copie inutile.
  - [x] Si `duration > X minutes` : découper en segments de `X` minutes dans `workspace` via `ffmpeg -f segment -segment_time <X*60> -reset_timestamps 1 -c copy`.
  - [x] Protéger le mapping contre les flux parasites (`data`, `tmcd`, etc.) qui peuvent faire échouer `-c copy`.
  - [x] Gérer les cas non segmentables directement en `-c copy` (ex. GIF / flux sans index) proprement sans crash silencieux.
  - [x] Retourner une liste ordonnée de `VideoSegment` (tous prêts pour `check_health()` et `extract_profile()` par héritage).
- [x] **Tests unitaires & d'intégration `SourceVideo.split`**
  - [x] Vidéo `< X` min (1 segment retourné, `is_temporary=False`).
  - [x] Vidéo `> X` min (N segments ordonnés créés dans le `Workspace`).
  - [x] Gestion d'erreur / timeout et nettoyage via `Workspace.cleanup()`.

---

## 3. Vérification de santé sur `BaseVideo` (`BaseVideo.check_health`)

- [x] **Implémenter `BaseVideo.check_health() -> HealthReport` dans la classe mère**
  - [x] **Contrôle conteneur & bornes** : vérifier que `ffprobe` reconnaît un format média valide, fichier non vide, durée `> 0` et `<= max_duration_seconds`.
  - [x] **Contrôle flux vidéo réel** : vérifier la présence d'au moins 1 flux `codec_type == "video"` en excluant les pochettes embarquées (`disposition.attached_pic == 1`).
  - [x] **Contrôle d'intégrité & décodabilité** : exécuter une passe de vérification légère (`ffmpeg -v error -xerror -i ... -f null -` bornée par timeout) pour détecter les flux tronqués, en-têtes cassés ou erreurs fatales de décodage.
  - [x] **Cohérence des timestamps** : détecter les anomalies bloquantes (`PTS`/`DTS` invalides, durée incohérente).
  - [x] Retourner un `HealthReport` structuré (disponible identiquement sur `SourceVideo` et sur chaque `VideoSegment`).
- [x] **Tests `BaseVideo.check_health`**
  - [x] Vidéo saine (avec et sans audio).
  - [x] Faux fichier vidéo (ex. fichier texte/HTML renommé `.mp4`).
  - [x] Audio seul / image fixe / fichier avec uniquement `attached_pic`.
  - [x] Fichier tronqué ou corrompu.

---

## 4. Extraction des points clés sur `BaseVideo` (`BaseVideo.extract_profile`)

- [x] **Implémenter `BaseVideo.extract_profile() -> MediaProfile` dans la classe mère**
  - [x] Exécuter `ffprobe` JSON (`-show_format -show_streams`) via `CommandRunner` et hydrater les objets métier :
  - [x] **Conteneur (`ContainerInfo`)** : `format_name`, `duration`, `size`, `bit_rate`, détection position `moov` si MP4, présence de flux annexes (`data`, `tmcd`, `attached_pic`) et métadonnées sensibles (GPS, tags appareil).
  - [x] **Flux Vidéo principal (`VideoStreamInfo`)** :
    - `codec_name`, `profile`, `level`, `bit_rate`
    - `width`, `height`, extraction `rotation` (`displaymatrix` / tag `rotate`), orientation réelle (portrait vs paysage)
    - `sample_aspect_ratio` (`SAR`) et `display_aspect_ratio` (`DAR`)
    - `pix_fmt`, profondeur de bits (8-bit vs 10-bit), détection canal alpha (`rgba`, `yuva420p`, `pal8`)
    - `r_frame_rate` vs `avg_frame_rate` → détection **CFR vs VFR** et FPS effectif
    - Colorimétrie (`color_space`, `color_transfer`, `color_primaries`, `color_range`) → détection **SDR `bt709` vs HDR** (PQ, HLG, Dolby Vision) et plage (`tv` vs `pc`)
  - [x] **Flux Audio (`list[AudioStreamInfo]`)** :
    - Gestion explicite de `0` piste (vidéo muette) jusqu'à `N` pistes
    - `index`, `codec_name`, `sample_rate`, `channels`, `channel_layout`, `bit_rate`, `language`, `disposition` (`default`, `forced`, `commentary`)
  - [x] **Flux Sous-titres (`list[SubtitleStreamInfo]`)** :
    - `index`, `codec_name`, catégorisation **texte** (`subrip`, `ass`, `webvtt`, `mov_text`) vs **bitmap** (`hdmv_pgs_subtitle`, `dvd_subtitle`), `language`, `disposition`
  - [x] Retourner `MediaProfile` prêt à alimenter le futur moteur de décision (Sprint 2).
- [x] **Tests `BaseVideo.extract_profile`**
  - [x] Vidéo standard MP4 H.264 + AAC.
  - [x] Vidéo mobile portrait avec métadonnée de rotation et HDR/10-bit.
  - [x] Vidéo muette / VFR / multi-audio + sous-titres.

---

## Critère de fin du Sprint 1 (Definition of Done)
- Modèle 100 % orienté objet autour de la classe mère concrète `BaseVideo` (`SourceVideo` et `VideoSegment` héritent de ses méthodes sans duplication).
- `InspectionPipeline` découpe la vidéo en segments de `X` minutes si nécessaire, vérifie la santé (`segment.check_health()`) et extrait les points clés (`segment.extract_profile()`) avec nettoyage garanti du `Workspace`.
- Tous les tests du Sprint 1 passent.
