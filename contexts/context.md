# Contexte du Projet — Normalisation Vidéo Web Optimisée

## 1. Objectif principal
Construire un système capable de **normaliser n'importe quelle vidéo en entrée** (formats, codecs, résolutions, fréquences d'images et espaces colorimétriques variés) vers un **MP4 ultra-optimisé pour le web**, tout en fonctionnant de manière fiable sur des **ressources matérielles limitées**.

---

## 2. Environnement cible & Contraintes de ressources
- **Infrastructure cible** : Petit VPS ou conteneur avec ressources réduites (typiquement **1–2 vCPU**, **1–2 Go de RAM**, **sans GPU** / sans accélération matérielle).
- **Impératifs de sobriété** :
  - **Concurrence strictement bornée** : traitement **1 job à la fois** par worker afin d'éviter la saturation CPU et les erreurs Out-Of-Memory (OOM).
  - **Limitation des threads FFmpeg** : contrôle explicite du parallélisme interne (`-threads`) et des priorités système si nécessaire pour préserver la réactivité de l'API/hôte.
  - **Maîtrise du disque temporaire** : nettoyage systématique des fichiers temporaires en fin de traitement (succès, erreur ou timeout).
  - **1-pass privilégié** : éviter l'encodage 2-pass ou les codecs trop coûteux en CPU/RAM (AV1/HEVC) au profit d'un profil H.264 efficace.

---

## 3. Spécification du profil de sortie (MP4 Web Universel)
L'objectif est un fichier léger, immédiatement lisible sur tous les navigateurs (Chrome, Firefox, Safari, iOS/Android) sans ré-encodage côté client.

| Paramètre | Cible retenue | Notes |
| --- | --- | --- |
| **Conteneur** | MP4 (`.mp4`) | Flag `-movflags +faststart` obligatoire pour démarrage instantané en streaming progressif |
| **Codec vidéo** | H.264 (`libx264`) | Compatibilité web universelle, profil adapté au web (ex. `high` ou `main` en 8-bit) |
| **Format pixel** | `yuv420p` (8-bit) | Indispensable pour Safari/iOS et lecteurs web |
| **Résolution max** | **1080p** (`1920x1080` max selon orientation) | Downscale proportionnel si la source dépasse ; **jamais d'upscale** ; dimensions finales paires |
| **Cadence (FPS)** | **30 fps max** | Cap à 30 fps si la source est supérieure (ex. 60/120 fps), conservation si inférieure, normalisation CFR si VFR |
| **Qualité / Poids** | Équilibre poids très réduit / qualité propre | Encodage CRF (avec éventuel plafond bitrate VBV / maxrate pour éviter les pics en streaming) et preset adapté au CPU disponible |
| **Colorimétrie / HDR** | **SDR 8-bit (`bt709`)** | Détection des sources HDR / 10-bit (iPhone Dolby Vision, HLG, PQ) et **tone-mapping propre vers SDR** |
| **Audio** | AAC optimisé (ou aucune piste si muet) | Stéréo (ou conservation mono), fréquence standard (44.1/48 kHz), bitrate web modéré ; **tolérance stricte aux vidéos sans audio** |

---

## 4. Architecture & Stack technique
- **Langage & API** : **Python** avec **FastAPI** pour l'interface HTTP (et/ou point d'entrée **CLI** pour usage direct/tests).
- **Exécution asynchrone** : **Worker léger + file d'attente** traitant les tâches séquentiellement (1 job actif à la fois par instance) pour protéger le CPU et la RAM.
- **Moteur média** : **FFmpeg** et **FFprobe** invoqués via sous-processus contrôlés (capture des erreurs, timeout strict, arrêt propre en cas d'annulation/dépassement).

---

## 5. Validation & Garde-fous en entrée
Avant tout transcodage, chaque fichier entrant doit passer par une phase d'inspection et de protection :
1. **Analyse `ffprobe` préalable** :
   - Vérification qu'il s'agit bien d'un média contenant un flux vidéo valide.
   - Extraction des métadonnées clés : codec, résolution, rotation/SAR/DAR, FPS, pix_fmt, espace colorimétrique (HDR vs SDR), durée, présence d'audio.
2. **Garde-fous anti-abus / anti-OOM** :
   - Rejet préalable si la taille, la durée ou les dimensions dépassent des seuils configurables.
   - Timeout d'exécution borné sur `ffprobe` et `ffmpeg`.
   - Gestion propre des cas limites : vidéos sans piste audio, vidéos VFR (Variable Frame Rate), métadonnées de rotation mobile, formats variés (`.mov`, `.mkv`, `.webm`, `.avi`, `.gif`, etc.), fichiers corrompus.

---

## 6. Points volontairement différés (à détailler dans d'autres `.md` de `contexts/`)
- **Stockage & I/O** : provenance des entrées et destination des sorties (disque local, S3/R2/MinIO, URLs signées, politique de rétention).
- **Contrat API & File d'attente** : endpoints, statuts de job, webhooks/polling, mécanisme de queue exact.
- **Tuning FFmpeg précis** : choix exact du CRF, preset, VBV maxrate, filtre de tone-mapping (performance vs qualité sur 1–2 vCPU).
- **Déploiement & Infra** : Dockerfile, limites cgroups/mémoire, supervision.
