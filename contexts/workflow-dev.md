# Workflow de Développement — Pipeline d'Analyse & Décision

Ce document décrit le flux de traitement initial visé, étape par étape, avant l'exécution du transcodage final : **découpage**, **vérification d'intégrité**, **extraction des points clés** et **prise de décision de normalisation**.

---

## Vue d'ensemble du flux

```text
[Vidéo en entrée]
       │
       ▼
1. Découpage en segments de X minutes
       │
       ▼
2. Vérification de santé (intégrité & décodabilité)
       │
       ▼
3. Extraction des points clés (Conteneur, Vidéo, Audio, Sous-titres...)
       │
       ▼
4. Décision de normalisation (Rejet / Remux / Transcodage ciblé + filtres)
```

---

## Étape 1 — Découper la vidéo en `X` minutes

### Objectif
Limiter la charge mémoire/CPU par unité de traitement, éviter les blocages longs sur un petit VPS (1–2 vCPU / 1–2 Go RAM) et permettre un traitement/contrôle morceau par morceau.

### Comportement attendu
- Paramètre configurable `X` (durée cible d'un segment, en minutes).
- Si la vidéo fait `<= X` minutes : un seul segment (pas de découpage réel nécessaire).
- Si la vidéo fait `> X` minutes : découpage en segments successifs (`part_001`, `part_002`, ...).
- **Méthode rapide privilégiée (sans ré-encodage)** : découpe par segmentation (`-f segment -segment_time ... -c copy`) pour éviter de consommer du CPU avant même l'analyse/décision.

### Points d'attention techniques
- Un découpage en `-c copy` coupe sur les **keyframes** : la durée réelle des segments peut légèrement varier autour de `X` minutes.
- Certains conteneurs cassés ou formats sans index fiable (ex. GIF, certains WebM/AVI/flux bruts) peuvent nécessiter une lecture préalable minimale ou un remux/découpage tolérant.
- Conserver le lien d'ordre entre segments et nettoyer les segments temporaires en fin de job.

---

## Étape 2 — Vérifier si la vidéo est saine

### Objectif
S'assurer avant d'engager du CPU de transcodage que l'entrée (ou chaque segment) est un média réel, exploitable et non corrompu.

### Contrôles à effectuer
1. **Validité du fichier & du conteneur** :
   - Fichier non vide, reconnu par `ffprobe` comme un format média valide (bloquer les faux fichiers / extensions trompeuses).
   - Durée exploitable (`> 0`), pas de dépassement des bornes configurées (taille, durée totale max).
2. **Présence d'au moins un flux vidéo réel** :
   - Au moins 1 flux de type `video` qui ne soit pas uniquement une image fixe embarquée (`attached_pic` / pochette).
3. **Santé du décodage & des timestamps** :
   - Absence d'erreurs fatales de décodage (flux tronqué, en-têtes manquants, paquets corrompus bloquants).
   - Vérification rapide par échantillonnage ou passe de décodage léger (`ffmpeg -v error -i ... -f null -` bornée par timeout / ou sondage sur points clés selon budget CPU) pour détecter les corruptions silencieuses.
   - Cohérence des timestamps (`PTS`/`DTS` valides, pas de dérive extrême ou de frames figées anormales).

### Issue possible
- **Saine** → passage à l'étape 3.
- **Corrompue / illisible / hors limites** → rejet propre avec code d'erreur explicite + suppression des fichiers temporaires.

---

## Étape 3 — Extraire les points clés pour décider de la normalisation

Pour chaque vidéo (ou segment sain), on extrait via `ffprobe` une fiche technique normalisée (JSON interne) regroupée par catégorie :

### 3.1 Conteneur
- `format_name` (mp4, mov, mkv, webm, avi, gif, etc.)
- `size` (taille en octets) & `duration` (durée exacte)
- `bit_rate` global
- Position de l'atome `moov` (déjà `faststart` ou en fin de fichier, si MP4)
- Présence de flux annexes (`data`, `tmcd`, chapitres, `attached_pic`) et métadonnées sensibles (GPS, tags appareil)

### 3.2 Flux Vidéo (flux principal)
- `codec_name` & `profile` / `level` (ex. `h264 High@4.1`, `hevc Main 10`, `vp9`, `av1`, `gif`)
- `width` / `height` (dimensions brutes) + `displaymatrix` / `rotate` (orientation réelle portrait vs paysage)
- `sample_aspect_ratio` (`SAR`) & `display_aspect_ratio` (`DAR`)
- `pix_fmt` & profondeur de bits (ex. `yuv420p` 8-bit vs `yuv420p10le` 10-bit vs `rgba` / `pal8` avec alpha)
- `r_frame_rate` vs `avg_frame_rate` (détection **CFR vs VFR** + fréquence réelle)
- Colorimétrie : `color_space`, `color_transfer`, `color_primaries`, `color_range` (détection **SDR `bt709` vs HDR PQ/HLG/Dolby Vision**, plage `tv` vs `pc`)
- `bit_rate` du flux vidéo (si disponible)

### 3.3 Flux Audio (0, 1 ou N pistes)
- Nombre de pistes audio (`0` = vidéo muette)
- Pour chaque piste :
  - `index`, `codec_name` (aac, opus, mp3, ac3, eac3, dts, flac...)
  - `sample_rate` (ex. 44100, 48000, 22050...)
  - `channels` & `channel_layout` (mono, stereo, 5.1...)
  - `bit_rate`
  - Tags `language` (ISO 639) et `disposition` (`default`, `forced`, `commentary`...)

### 3.4 Flux Sous-titres & autres
- Nombre de pistes de sous-titres
- Pour chaque piste : `codec_name` (texte : `subrip`/`ass`/`webvtt`/`mov_text` vs bitmap : `hdmv_pgs_subtitle`/`dvd_subtitle`), `language`, `disposition`
- Présence de Closed Captions embarqués dans le flux vidéo (si détecté)

---

## Étape 4 — Décision sur la normalisation (Matrice de sortie)

À partir des points clés extraits, le moteur produit un **plan de normalisation** déterministe avant de lancer FFmpeg :

| Décision | Condition typique | Action produite |
| --- | --- | --- |
| **Rejet** | Fichier non valide, sans vidéo réelle, corruption bloquante ou hors limites | Arrêt immédiat + rapport d'erreur |
| **Remux léger (`copy`)** *(optionnel selon règle finale)* | Déjà H.264 `yuv420p` 8-bit `bt709`, ≤1080p, ≤30fps CFR, SAR 1:1, sans rotation, audio AAC 44.1/48k stéréo/mono | Copie des flux + `-movflags +faststart` + purge métadonnées |
| **Transcodage Vidéo + Copie Audio** | Vidéo non conforme (HEVC, >1080p, >30fps, VFR, HDR, rotation, SAR != 1:1, GIF...) mais audio déjà AAC web conforme | Ré-encodage `libx264` + filtres nécessaires, `-c:a copy` |
| **Transcodage complet** | Vidéo ET audio non conformes (ex. MKV AC3/Opus + HEVC 4K HDR) | Ré-encodage vidéo `libx264` + audio `aac` + filtres |
| **Vidéo muette** | `0` piste audio détectée | Transcodage vidéo seul (`-an`), sans erreur |

### Décisions de filtres générées dynamiquement depuis les points clés
- **Si `rotate` / `displaymatrix` présent** → appliquer rotation physique + normaliser dimensions finales (portrait/paysage).
- **Si dimensions > 1080p** → activer downscale proportionnel avec dimensions paires (`-2`), jamais d'upscale.
- **Si `SAR != 1:1`** → normalisation en pixels carrés (`setsar=1`).
- **Si `VFR` ou `FPS > 30`** → forcer `CFR` et caper à `30 fps`.
- **Si `HDR` / `10-bit` détecté** → downscale d'abord, puis pipeline `tone-mapping` vers `SDR bt709` + `yuv420p` (`tv`).
- **Si canal `alpha` (`rgba`, `yuva420p`, `pal8`)** → compositer sur fond uni avant conversion `yuv420p`.
- **Si audio > 2 canaux** → downmix stéréo (`-ac 2`) ; si `sample_rate` exotique → ré-échantillonner à `48000` Hz.
- **Si multi-audio / sous-titres** → appliquer la politique choisie (sélection piste principale / extraction `.vtt` / mux selon décision architecture).
