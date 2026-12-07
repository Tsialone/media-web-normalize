# Sprint 2 — Matrice de Compatibilité Web, Décision & Traitement MP4

**Objectif du Sprint 2** : À partir du `HealthReport` et du `MediaProfile` extraits au Sprint 1, évaluer chaque vidéo via une **matrice de critères Web configurable** (système de *requirements* avec niveau de succès), en déduire une **décision de normalisation** (`SKIP` / `REMUX` / `TRANSCODE_VIDEO` / `TRANSCODE_AUDIO` / `TRANSCODE_FULL` / `REJECT`), puis **exécuter le traitement FFmpeg** sous contraintes de ressources limitées (1–2 vCPU, 1–2 Go RAM).

> **Contrainte de conception** : Toujours en **POO (modèle riche)**. La matrice, le plan de décision et le traitement s'appuient sur les objets existants (`BaseVideo`, `MediaProfile`, `PipelineConfig`, `CommandRunner`, `Workspace`).

---

## 2-1. Matrice de compatibilité Web dans `settings.py` & Évaluateur de *requirements*

- [x] **Définir la configuration des critères Web dans `src/transcodage/config/settings.py`**
  - [x] Dataclass `WebCompatibilityCriteria` (intégrée dans `PipelineConfig`) regroupant les cases à cocher / seuils cibles :
    - **Conteneur** : formats compatibles (`mp4`), `require_faststart = True`, `reject_sensitive_metadata = True`, `reject_extra_streams = True`.
    - **Vidéo** : codecs autorisés (`h264`), `required_pix_fmt = "yuv420p"`, `max_bit_depth = 8`, `allow_alpha = False`, `allow_hdr = False`, `max_width = 1920`, `max_height = 1080`, `max_fps = 30.0`, `require_cfr = True`, `require_zero_rotation = True`, `require_square_sar = True`, `max_video_bitrate_kbps` (seuil anti-pics).
    - **Audio** : codecs autorisés (`aac`), `allowed_sample_rates = (44100, 48000)`, `max_channels = 2`, `allow_muted = True`, `require_single_audio_track = True` (sélection mono-audio via `--lang`).
    - **Sous-titres** : `allow_embedded_subtitles = False` (MP4 mono-audio épuré pour compatibilité web).
- [x] **Créer les modèles de résultat de matrice (`domain/compatibility.py` ou `domain/models.py`)**
  - [x] `RequirementSeverity` (`REQUIRED` / `RECOMMENDED`).
  - [x] `RequirementStatus` (`PASS` / `WARN` / `FAIL`).
  - [x] `RequirementCheck` (`key`, `label`, `category`, `status`, `severity`, `actual_value`, `expected_value`, `reason`).
  - [x] `CompatibilityMatrixReport` (`checks: tuple[RequirementCheck, ...]`, `passed_count`, `warn_count`, `failed_count`, `required_passed`, `score_percent`, `compatibility_level`).
- [x] **Implémenter l'évaluateur (`WebCompatibilityEvaluator` ou `BaseVideo.evaluate_compatibility()`)**
  - [x] Vérifier chaque critère du `MediaProfile` face à `WebCompatibilityCriteria` (cases cochées PASS/WARN/FAIL + calcul du niveau de succès).
- [x] **Tests unitaires de la matrice**
  - [x] Vidéo 100 % conforme (score 100 %, toutes cases `PASS`).
  - [x] Vidéo conforme sauf `faststart` / métadonnées (cases `WARN` ou `REMUX` requis).
  - [x] Vidéo HDR 10-bit portrait VFR + audio AC3 5.1 (cases `FAIL` listées avec valeur observée vs attendue).

---

## 2-2. Moteur de décision (`NormalizationPlan` / `NormalizationDecision`)

- [x] **Définir les décisions possibles (`NormalizationAction`)**
  - [x] `REJECT` (vidéo non saine selon `HealthReport`).
  - [x] `COPY_AS_IS` (100 % compatible Web, aucune modification nécessaire).
  - [x] `REMUX` (flux vidéo & audio conformes, mais conteneur/faststart/métadonnées/flux annexes à corriger en `-c copy`).
  - [x] `TRANSCODE_AUDIO` (vidéo conforme en `-c:v copy`, audio à normaliser en AAC).
  - [x] `TRANSCODE_VIDEO` (audio conforme en `-c:a copy`, vidéo à ré-encoder avec les filtres nécessaires).
  - [x] `TRANSCODE_FULL` (vidéo + audio à ré-encoder).
- [x] **Créer `NormalizationPlan` & `NormalizationPlanner`**
  - [x] Transformer `HealthReport` + `MediaProfile` + `CompatibilityMatrixReport` en un plan concret et traçable :
    - Action retenue + justification liée aux cases `FAIL`/`WARN` de la matrice.
    - Liste exacte des transformations vidéo activées (`autorotate`, `downscale_1080p`, `even_dimensions`, `square_sar`, `cfr_cap_30fps`, `hdr_tonemap_to_sdr`, `alpha_composite`, `yuv420p_bt709`).
    - Transformations audio activées (`aac_encode`, `downmix_stereo`, `resample_48k`, `mute_an`, sélection piste via `--lang` / piste par défaut).
    - Traitement métadonnées / sous-titres (`strip_metadata`, exclusion des flux parasites et sous-titres non web).
- [x] **Tests unitaires du moteur de décision**
  - [x] Vérifier chaque branche (`REJECT`, `COPY_AS_IS`, `REMUX`, `TRANSCODE_AUDIO`, `TRANSCODE_VIDEO`, `TRANSCODE_FULL`) et l'activation exacte des filtres.

---

## 2-3. Traitement FFmpeg sous ressources limitées (`Transcoder` / `BaseVideo.normalize`)

- [ ] **Constructeur de commande FFmpeg (`FFmpegCommandBuilder`)**
  - [ ] Traduire `NormalizationPlan` en arguments FFmpeg déterministes et sûrs :
    - Limitation ressources (`-threads` borné, 1-pass `libx264`, preset `veryfast`, `CRF 23`, `maxrate 4000k` / `bufsize 8000k`, audio `AAC 128k` stéréo).
    - **Ordre critique des filtres HDR** : downscale ≤ 1080p *avant* `zscale`/`tonemap` → `bt709` → `yuv420p` (`tv`).
    - Gestion `alpha` (compositing sur fond uni avant `yuv420p`), `rotation`, `setsar=1`, dimensions paires (`-2`), `fps` CFR ≤ 30.
    - `-movflags +faststart`, purge des métadonnées sensibles (`-map_metadata -1`) tout en préservant les tags `language` utiles.
- [ ] **Exécution & Assemblage des segments**
  - [ ] Traitement d'une vidéo entière ou segment par segment dans un `Workspace` isolé (avec concaténation `-f concat -c copy` + `faststart` final si multi-segments).
  - [ ] Contrôle post-traitement : vérifier que la sortie existe, n'est pas vide, passe `check_health()` et atteint 100 % sur la matrice Web.
  - [ ] Logs détaillés à chaque étape (décision, commande FFmpeg, durée, taille avant/après, gain de compression).
- [ ] **Tests unitaires & d'intégration du traitement**
  - [ ] Remux `+faststart` sans ré-encodage.
  - [ ] Normalisation réelle sur vidéos synthétiques (4K/portrait/VFR/muette/5.1 → MP4 Web 100 % compatible).

---

## 2-4. Intégration CLI (`main.py`) & Documentation (`run.md`)

- [ ] **Ajouter les commandes CLI dans `main.py`**
  - [ ] `python main.py check-web <video>` (affiche la matrice de compatibilité avec cases `PASS`/`WARN`/`FAIL`, niveau de succès et décision recommandée, avec option `--json`).
  - [ ] `python main.py normalize <video>` (exécute le pipeline complet : split → santé → extraction → matrice → décision → traitement vers `storage/outputs/<nom>.mp4`, avec `--lang`, `--output`).
- [ ] **Mettre à jour `run.md` & `README.md`** avec le dossier `storage/outputs/` et les nouvelles commandes.
