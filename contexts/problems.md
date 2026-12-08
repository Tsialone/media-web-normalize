# Problématiques & Contraintes Techniques — Normalisation MP4 Web

Ce document recense l'ensemble des contraintes strictes d'une vidéo destinée au web, les problématiques spécifiques liées au **multi-langue (audio) et aux sous-titres dans un `.mp4`**, ainsi que tous les pièges liés aux entrées imprévisibles et aux ressources matérielles limitées (1–2 vCPU, 1–2 Go RAM, sans GPU).

---

## 1. Spécifications et caractéristiques strictes d'une vidéo Web (`.mp4`)

Pour qu'un fichier `.mp4` soit lu de manière fiable, fluide et instantanée sur **tous les navigateurs et OS** (Chrome, Firefox, Edge, Safari macOS/iOS, Android WebView) via une balise `<video>`, il doit respecter des contraintes strictes :

### 1.1 Conteneur (ISO BMFF / MP4)
- **Atome `moov` en début de fichier (`-movflags +faststart`)** :
  - Sans `faststart`, l'index (`moov`) est écrit à la fin du fichier après les données média (`mdat`). Le navigateur doit télécharger la fin via des requêtes HTTP Range (ou tout le fichier si le serveur ne gère pas `Accept-Ranges`) avant même d'afficher la première image.
  - **Impact ressource** : `+faststart` réécrit le fichier final en déplaçant `moov` au début, ce qui nécessite temporairement **~2x la taille du fichier de sortie** sur disque.
- **Compatibilité HTTP** : le serveur qui délivrera le MP4 final devra supporter les requêtes `HTTP 206 Partial Content` (`Accept-Ranges: bytes`) et le bon `Content-Type: video/mp4` pour permettre le *seeking* (avance rapide).

### 1.2 Flux Vidéo (H.264 / AVC)
- **Codec** : `H.264` (`libx264`). HEVC/H.265 n'est pas supporté universellement selon l'OS/navigateur ; AV1 est trop coûteux en CPU sans matériel dédié et absent d'anciens appareils iOS.
- **Profil & Niveau (Profile & Level)** :
  - **High@L4.0 / L4.1** (ou **Main@L3.1/L4.0** pour compatibilité maximale avec très vieux appareils).
  - Un nombre de *reference frames* (`ref`) trop élevé ou un Level > 4.2 peut faire échouer le décodage matériel sur mobile/iOS/Smart TV.
- **Format de pixels & sous-échantillonnage** : **`yuv420p` (8-bit, 4:2:0)** strictement obligatoire.
  - Les formats `yuv420p10le` (10-bit), `yuv422p`, `yuv444p` ou `rgb` provoquent des écrans noirs, des crashs de décodeur ou l'impossibilité de lire dans Safari/iOS et beaucoup de mobiles Android.
- **Dimensions paires & ratio pixels (SAR/PAR)** :
  - Largeur et hauteur doivent être **divisibles par 2** (idéalement multiples de 2 minimum, voire 4/8 pour l'efficacité).
  - **Pixels carrés (`SAR = 1:1`)** : certaines sources (anciens formats DV, MPEG-2, MKV anamorphiques) ont des pixels rectangulaires. Sans normalisation (`setsar=1` après mise à l'échelle selon le DAR), certains lecteurs web étirent l'image.
- **Orientation / Rotation physique** :
  - Les smartphones enregistrent souvent en paysage avec une métadonnée de rotation (`displaymatrix` / tag `rotate: 90/180/270`).
  - Il faut appliquer physiquement la rotation aux pixels et supprimer la métadonnée de rotation (attention : l'ordre entre auto-rotation et filtres `scale` doit être maîtrisé pour ne pas inverser largeur/hauteur max sur une vidéo portrait).
- **Fréquence d'images constante (CFR)** :
  - Les captures d'écran et téléphones génèrent du **VFR (Variable Frame Rate)**. Le VFR provoque des désynchronisations audio/vidéo et des bugs de seek sur le web.
  - Il faut forcer un **CFR** plafonné (ex. ≤ 30 fps).
- **Structure GOP / Keyframes (Seeking fluide)** :
  - Par défaut, `x264` peut espacer les *keyframes* (IDR) jusqu'à 250 images (~8–10 s à 30 fps). Cela rend le curseur de lecture lent et imprécis dans `<video>`.
  - Il faut des keyframes régulières (ex. toutes les **2 à 4 secondes** : `-g 60` à 30 fps, ou `-force_key_frames`).
- **Colorimétrie & Plage dynamique** :
  - Espace couleur web standard : **SDR 8-bit `BT.709`**, plage **TV/Limited (`tv`)** (valeurs 16–235) plutôt que Full/PC (`pc`/`yuvj420p`), correctement taggué (`color_primaries=bt709`, `color_trc=bt709`, `colorspace=bt709`, `color_range=tv`).
  - Les vidéos HDR (iPhone Dolby Vision, HLG, HDR10 PQ) non converties apparaissent **délavées, grisâtres, surexposées ou violettes/vertes** (cas typique du Dolby Vision Profil 5).
- **Plafonnement des pics de débit (VBV)** :
  - Un encodage `CRF` pur peut créer des pics à 15–30 Mbps sur des scènes complexes (eau, confettis, feuillage, bruit), provoquant du buffering sur connexion 4G/moyenne. Il faut borner via `maxrate` + `bufsize` (Constrained CRF).

### 1.3 Flux Audio
- **Codec** : **AAC-LC** (`aac`). AC-3, E-AC-3, DTS, FLAC ou PCM ne sont pas lus de façon homogène par les navigateurs dans un MP4.
- **Fréquence d'échantillonnage** : **44 100 Hz ou 48 000 Hz** (éviter 8 kHz, 22.05 kHz, 96 kHz qui causent des erreurs Web Audio / Safari).
- **Canaux** : **Mono (1.0) ou Stéréo (2.0)**. Les sources 5.1 / 7.1 doivent être downmixées proprement en stéréo (`-ac 2`), sinon le canal central (voix) peut disparaître ou le flux être rejeté.
- **Volume / Loudness** : écarts importants entre vidéos utilisateurs ; nécessite de décider entre normalisation audio (EBU R128) et coût CPU/RAM associé.

---

## 2. Problématiques du Multi-Langue (Audio) et des Sous-Titres dans un `.mp4`

C'est l'un des sujets les plus piégeux du développement vidéo web. **Ce qui fonctionne dans VLC échoue souvent dans un navigateur avec `<video src="video.mp4">`.**

### 2.1 Problématiques des pistes audio multi-langues dans un `.mp4`

1. **Support navigateur quasi nul en MP4 progressif** :
   - Même si un `.mp4` contient plusieurs pistes audio AAC tagguées (`fra`, `eng`, `spa`) avec les bons champs `language` et `disposition` :
     - **Chrome, Edge et Firefox** n'affichent **aucun sélecteur de piste audio** dans les contrôles natifs de `<video src="...mp4">`.
     - L'API JavaScript `video.audioTracks` est **désactivée par défaut** dans Chrome (derrière flag expérimental) et non exposée de manière fiable pour un MP4 progressif.
     - Seul **Safari / iOS** gère nativement le changement de piste audio dans un `.mp4`.
   - **Conséquence** : sur Chrome/Firefox/Android, l'utilisateur n'entendra que la piste par défaut et **ne pourra pas changer de langue** avec un simple `.mp4`.

2. **Pistes par défaut et disposition (`disposition`)** :
   - Si plusieurs pistes ont le flag `default`, ou aucune, certains lecteurs jouent toutes les pistes simultanément (Safari/QuickTime parfois) ou choisissent arbitrairement la première piste physique.
   - Les métadonnées de langue d'entrée sont souvent absentes (`und` = undetermined), mal codées (ISO 639-1 `fr` vs ISO 639-2 `fra`/`fre`) ou incohérentes entre canaux (ex. piste 1 = 5.1 anglais, piste 2 = stéréo français, piste 3 = commentaire réalisateur).

3. **Poids du fichier** :
   - Chaque piste audio supplémentaire ajoute ~96–128 kbps (~0.7 à 1 Mo/min). Multiplier les pistes dans un même MP4 alourdit le téléchargement initial pour tous les utilisateurs, même ceux qui n'écoutent qu'une langue.

4. **Pistes possibles pour résoudre le multi-langue audio** :
   - **Option A — Rester en MP4 pur mono-piste (ou 1 MP4 par langue)** : si l'usage est un lecteur `<video>` standard sans player JS avancé, ou si l'on génère un MP4 par langue / sélectionne uniquement la piste principale.
   - **Option B — Passer en HLS (`.m3u8`) / DASH (`.mpd`) pour le multi-langue** : c'est le **standard web réel** pour le multi-audio (`hls.js` / `shaka-player` / Safari natif). Mais cela sort du livrable "un seul fichier `.mp4`".
   - **Option C — Muxer toutes les pistes dans le `.mp4` (usage mixte téléchargement/Safari)** + extraire les pistes audio séparées ou servir via HLS/MSE si un player web doit permettre le switch.

---

### 2.2 Problématiques des sous-titres dans un `.mp4`

1. **Incompatibilité du format natif MP4 (`mov_text` / `tx3g`) sur le web** :
   - Le seul format de sous-titres texte standardisé à l'intérieur d'un `.mp4` est **`mov_text` (`tx3g`)**.
   - Or, **Chrome, Firefox et Edge ignorent généralement les pistes `mov_text` embarquées** dans une balise `<video src="video.mp4">` (ni bouton CC, ni `video.textTracks`). Seul Safari/QuickTime/VLC les lit nativement depuis le MP4.

2. **Formats sources incompatibles avec le MP4** :
   - **Sous-titres graphiques / bitmap** (`PGS` des Blu-ray, `VobSub/dvd_subtitle` des DVD/MKV, `dvb_subtitle`) : **impossibles à convertir en texte** (`mov_text` ou `.vtt`) avec FFmpeg seul. Il faut soit les incruster (*burn-in*) dans l'image, soit exécuter un moteur OCR (lourd, lent, faillible).
   - **Sous-titres stylés `.ass` / `.ssa`** (karaoké, positions multiples, polices personnalisées, effets) :
     - Convertis en `mov_text` ou `WebVTT`, **toute la mise en forme avancée est perdue** (et les textes superposés peuvent devenir illisibles).
     - En *burn-in*, la librairie `libass` exige que les **polices de caractères** soient installées sur le système (sinon caractères remplacés par des carrés `□□□` ou une police par défaut moche), et le rendu consomme plus de CPU.
   - **Closed Captions embarqués dans le flux vidéo (`EIA-608` / `CEA-708`)** : présents dans certains flux TV/MP4, invisibles en tant que flux séparé sans extraction spécifique (`reformat_text` / `ccextractor`).

3. **Problèmes d'encodage, de timing et de syntaxe** :
   - Beaucoup de fichiers `.srt` sont encodés en `Windows-1252`, `ISO-8859-1` ou `UTF-16` avec/sans BOM au lieu de `UTF-8` -> échec FFmpeg ou caractères accentués corrompus (`Ã©`).
   - Timestamps qui se chevauchent, négatifs, ou décalés par rapport au `start_time` de la vidéo après trim/transcodage.

4. **Les 3 stratégies possibles pour les sous-titres (et leurs compromis)** :
   - **Stratégie 1 — Sidecar WebVTT (`.vtt`) + `<track>` HTML5 (recommandée pour le web)** :
     - Extraction/conversion des pistes texte (`.srt`, `.ass`, `mov_text`) vers des fichiers `.vtt` externes par langue (`video.fr.vtt`, `video.en.vtt`).
     - Compatibilité **100 % universelle** avec `<video>` + `<track kind="subtitles">`, activable/désactivable, multi-langue natif, zéro ré-encodage vidéo nécessaire pour modifier un sous-titre.
     - *Limites* : plusieurs fichiers à gérer au lieu d'un seul `.mp4` ; ne gère pas les sous-titres bitmap sans OCR ni le style complexe `.ass`.
   - **Stratégie 2 — Incrustation (*Burn-in / Hardsub*) dans la vidéo** :
     - Compatible partout (même sans support lecteur), préserve le style `.ass`.
     - *Limites* : **incompatible avec le multi-langue** (1 seule langue figée dans les pixels), impossible à désactiver, dégrade légèrement la compression (bords nets du texte = plus de bitrate), nécessite des polices installées, impossible sur sous-titres bitmap si l'overlay échoue/coûte cher.
   - **Stratégie 3 — Embarqué `mov_text` dans le `.mp4`** :
     - Utile uniquement si le fichier est destiné à être téléchargé (VLC, QuickTime, iOS) ou combiné avec une extraction `.vtt` pour le web.

---

## 3. Problématiques liées aux sources imprévisibles ("n'importe quelle vidéo")

### 3.1 Sources corrompues, piégées ou non-vidéo
- **Extension trompeuse** : fichier renommé `.mp4` qui est en réalité du HTML, du SVG, un ZIP, ou une image fixe.
- **Images animées (`GIF`, `WebP` animé, `APNG`)** :
  - Pas de piste audio.
  - Palette indexée (`pal8`) ou **canal alpha (transparence `rgba` / `yuva420p`)** : H.264 ne supporte pas la transparence. Sans compositing sur un fond (noir/blanc), le canal alpha est ignoré ou donne des artefacts visuels.
  - Délais par image très variables (ex. 100 fps ou 1 frame toutes les 3 secondes) pouvant perturber le calcul de FPS/CRF.
- **Flux multiples ou inattendus dans un conteneur** :
  - Présence d'une pochette intégrée (`attached_pic` / MJPEG) détectée comme un flux vidéo par FFmpeg -> sans filtrage strict (`-map 0:v:0` en excluant `attached_pic`, ou sélection par `ffprobe`), FFmpeg tente d'encoder l'image fixe ou échoue.
  - Flux de données (`tmcd` timecode Apple, `bin_data`, chapitres) : certains flux `data` font planter le muxer MP4 s'ils sont copiés aveuglément (`-map 0`).
  - **Piège chapitres MKV/MOV → MP4 (`Referenced QT chapter track not found`)** : mapper uniquement vidéo/audio avec `-sn -dn` *(et/ou `-map_metadata -1`)* **sans `-map_chapters -1`** pousse le muxer MP4/MOV de FFmpeg à écrire une référence de piste de chapitres QuickTime orpheline. À la relecture (`ffmpeg -v error -xerror`), le MP4 échoue avec `Referenced QT chapter track not found`. **Règle appliquée** : toujours inclure **`-map_chapters -1`** lors de la normalisation, du découpage en segments et de la concaténation.
- **Changement de résolution en cours de vidéo** :
  - Certaines captures WebM/TS/concaténations changent de dimensions en plein milieu -> le filtre `scale` doit forcer une taille constante de sortie pour éviter le crash de `libx264`.
- **Décalages de timestamps (`start_time != 0`, PTS négatifs, B-frames corrompues)** :
  - Désynchronisation audio/vidéo progressive ou au tout début de la vidéo.

### 3.2 Conversion HDR / 10-bit vers SDR 8-bit (Cas critique iPhone / Caméras modernes)
- **Variété des formats HDR** : HLG (iPhone), PQ / HDR10, Dolby Vision (Profils 5, 8.1, 8.4).
  - **Piège Dolby Vision Profil 5** : utilise l'espace colorimétrique propriétaire `IPTPQc2` sans couche de base SDR compatible ; un simple `tonemap` classique produit une image violette/verte s'il n'est pas géré par `libplacebo` ou un build FFmpeg compatible DoVi (souvent absent des paquets FFmpeg standards des distributions Linux !).
- **Coût CPU énorme du tone-mapping** :
  - La chaîne `zscale -> tonemap=hable/mobius -> zscale -> format=yuv420p` en logiciel sur **1–2 vCPU** peut être **3x à 10x plus lente** que l'encodage H.264 lui-même si appliquée en 4K.
  - **Ordre des filtres crucial** : il faut impérativement **downscaler vers ≤ 1080p avant** (ou pendant la première étape `zscale`) d'appliquer le tone-mapping, et vérifier que le binaire FFmpeg embarque bien `libzimg` (`zscale`) !
- **Faux positifs / métadonnées manquantes** : certaines vidéos 10-bit sont en réalité du SDR (`bt709` 10-bit) -> appliquer un tone-mapping HDR dessus les rendrait trop sombres et saturées.

### 3.3 Confidentialité & Métadonnées
- Les vidéos mobiles contiennent souvent des **coordonnées GPS**, modèle d'appareil, identifiants logiciels.
- Si on supprime tout avec `-map_metadata -1`, on risque de perdre aussi les tags `language` des pistes audio/sous-titres s'ils ne sont pas ré-appliqués explicitement par flux (`-metadata:s:a:0 language=fra`).

---

## 4. Problématiques liées aux ressources limitées (1–2 vCPU, 1–2 Go RAM, sans GPU)

### 4.1 Risque d'OOM (Out-Of-Memory Kill)
- Un processus `ffmpeg` décodant du **4K/8K HEVC/AV1** + filtres complexes (`zscale`, `loudnorm`, `subtitles`) + `x264` lookahead (`rc-lookahead=40..60`) + file Python/FastAPI en parallèle peut facilement dépasser **1–1.5 Go de RAM** et se faire tuer par l'OOM killer du noyau Linux.
- **Le `loudnorm` en 1 passe vs 2 passes** : la version 2 passes est précise mais impose de lire le flux deux fois ; un buffer mal maîtrisé augmente la RAM/temps I/O.

### 4.2 Saturation CPU & Head-of-Line Blocking
- Sur 1–2 vCPU :
  - Un preset `slow` ou `medium` sur du 1080p (et pire en 4K -> 1080p) peut tourner à **0.1x–0.4x du temps réel** (10 min de vidéo = 25 à 100 min d'encodage !).
  - Avec **1 job à la fois**, une vidéo longue (ex. 1 heure) bloque toute la file d'attente pour tous les autres utilisateurs (*head-of-line blocking*).
  - Sans limitation de `-threads` et de priorité (`nice` / `ionice`), FFmpeg peut rendre l'API FastAPI ou le serveur SSH totalement injoignables pendant l'encodage.

### 4.3 Saturation Disque & Fuites de fichiers temporaires
- À tout moment, un job peut nécessiter jusqu'à **3x à 4x la taille finale** (fichier source + sortie encodée + réécriture `faststart` + éventuels sous-titres extraits).
- Si le worker crash (`SIGKILL` / redémarrage conteneur / timeout), les fichiers dans `/tmp` restent et finissent par remplir le VPS jusqu'à bloquer tout le système.

### 4.4 Effet pervers : fichier de sortie plus lourd que l'entrée
- Si l'entrée est déjà une vidéo web très compressée (ex. 720p H.264 à 400 kbps, ou AV1/HEVC ultra-compressé), ré-encoder aveuglément à `CRF 23` ou `24` peut produire un MP4 **2x plus gros** que l'original tout en dégradant la qualité (perte générationnelle).
- **Problématique du "Smart Copy / Skip"** : faut-il copier le flux sans ré-encodage (`-c:v copy`) si la source respecte déjà strictement toutes les specs web (H.264 `yuv420p` 8-bit, ≤1080p, ≤30fps, CFR, `bt709`, pas de pics bitrate abusifs) ? (Attention : en `-c:v copy`, on ne corrige ni les keyframes trop espacées ni les pics de débit).

---

## 5. Synthèse des décisions clés à trancher ensuite

Avant de rédiger l'architecture ou le profil FFmpeg, les problématiques ci-dessus imposent de trancher explicitement :
1. **Stratégie Multi-Audio & Sous-titres** :
   - Veut-on **strictement un unique `.mp4`** (auquel cas multi-audio et `mov_text` ne fonctionneront pas sur Chrome/Firefox pour le switch web), **ou** un bundle `.mp4` + fichiers `.vtt` externes (pour sous-titres universels), **ou** passer à du multi-rendition / HLS pour le multi-langue ?
   - Que faire des sous-titres graphiques (PGS/VobSub) et `.ass` : ignorer, *burn-in* de la piste principale, ou rejeter/avertir ?
2. **Politique sur les vidéos déjà conformes** : ré-encodage systématique (normalisation garantie) vs *remux* rapide (`-c copy` + `faststart`) quand déjà conforme ?
3. **Limites strictes anti-abus** : durée max acceptée, taille fichier max en entrée, résolution max en entrée (ex. refuser > 4K ?), timeout max par job.
4. **Budget qualité / vitesse CPU** : choix du compromis `preset` (`veryfast` / `faster` / `superfast`) et `CRF` + `maxrate` adapté à 1–2 vCPU.
