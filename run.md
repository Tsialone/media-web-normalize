# Guide d'Exécution (`run.md`)

> **État actuel (Sprint 3 terminé)** :
> - **CLI Vidéo** : normalisation complète vers MP4 Web (`normalize`), matrice de compatibilité + décision (`check-web`), inspection (`inspect`), vérification de santé (`check`) et découpage (`split`) via `main.py`.
> - **API Web & Worker** : serveur FastAPI + Worker 1-job (`serve`) et migrations Alembic (`migrate`) — voir aussi [run-web.md](run-web.md) pour le détail API & Docker.

---

## 1. Préparer une vidéo

Placez votre fichier vidéo dans **`storage/inputs/`**, par exemple :

```text
storage/inputs/ma_video.mp4
```

*(Vous pouvez aussi passer un nom relatif dans `storage/segments/`, ex. `ma_video/segment_0000.mp4`, ou un chemin complet.)*

---

## 2. Commandes disponibles (`main.py`)

### A. Normaliser une vidéo vers MP4 Web (`normalize`) *(recommandée)*

Par défaut (**Option A — flux direct**), `normalize` traite la vidéo en continu sans créer de segments intermédiaires (1x disque supplémentaire seulement) : santé, extraction, matrice Web, décision optimale (`REMUX` ou `TRANSCODE_*`), traitement sous ressources limitées (`veryfast`, `CRF 23`, `4 Mbps`, `AAC 128k`, `-threads 2`) et validation finale :

```powershell
python main.py normalize ma_video.mp4
```

Le fichier final est créé par défaut dans **`storage/outputs/<nom_du_fichier>.mp4`**.

Options utiles :
- Sélectionner la langue audio à conserver en mono-audio (ex. `fra`, `eng`) :
  ```powershell
  python main.py normalize ma_video.mkv --lang fra
  ```
- Choisir le périphérique d'encodage (`cpu` par défaut, `gpu` pour NVENC/QSV/AMF, ou `auto`) :
  ```powershell
  python main.py normalize ma_video.mkv --lang fra --device gpu
  ```
- Tester rapidement une seule partie de la vidéo (active le découpage, ex. partie 1 de 1 minute) :
  ```powershell
  python main.py normalize ma_video.mkv --minutes 1 --parts "[1:1]" --lang fra
  ```
- Forcer le mode découpage par tranches sur toute la vidéo (`--split`) :
  ```powershell
  python main.py normalize ma_video.mkv --minutes 5 --split --lang fra
  ```
- Spécifier un chemin de sortie personnalisé ou un preset CPU plus rapide :
  ```powershell
  python main.py normalize ma_video.mkv --lang fra --output storage/outputs/demo.mp4 --preset faster
  ```
- Sortie JSON :
  ```powershell
  python main.py normalize ma_video.mkv --lang fra --json
  ```

---

### B. Évaluer la compatibilité Web et la décision (`check-web`)

Affiche la matrice complète des critères Web (`PASS` / `WARN` / `FAIL`), le score global, le niveau (`FULL`, `PARTIAL`, `INCOMPATIBLE`) et la **décision recommandée** (`COPY_AS_IS`, `REMUX`, `TRANSCODE_AUDIO`, `TRANSCODE_VIDEO`, `TRANSCODE_FULL`, `REJECT`) :

```powershell
python main.py check-web ma_video.mp4
```

Options utiles :
- Privilégier une langue audio cible sur une vidéo multi-audio (ex. `fra`, `eng`) :
  ```powershell
  python main.py check-web ma_video.mkv --lang fra
  ```
- Combiner avec le découpage et exporter en JSON :
  ```powershell
  python main.py check-web ma_video.mkv --minutes 1 --parts "[1:2]" --lang fra --json --cleanup
  ```

---

### C. Inspection complète (`inspect`)

Enchaîne tout le flux du Sprint 1 : découpage si nécessaire, vérification de santé et extraction de toutes les caractéristiques (conteneur, vidéo, HDR/rotation/VFR, audio, sous-titres) :

```powershell
python main.py inspect ma_video.mp4
```

Options utiles :
- Découper par tranches de 1 minute et n'inspecter que les parties 1 à 2 :
  ```powershell
  python main.py inspect ma_video.mp4 --minutes 1 --parts "[1:2]"
  ```
- Sortie structurée au format JSON (pratique pour debug ou futur moteur de décision) :
  ```powershell
  python main.py inspect ma_video.mp4 --json
  ```
- Nettoyer automatiquement les segments temporaires en fin d'analyse :
  ```powershell
  python main.py inspect ma_video.mp4 --minutes 1 --cleanup
  ```

---

### D. Vérifier uniquement la santé d'une vidéo (`check`)

```powershell
python main.py check ma_video.mp4
```

Vérifie : conteneur valide, flux vidéo réel (hors pochette), dimensions/durée, cohérence des timestamps et intégrité de décodage (décodage complet si `<= 30s`, sinon sondage rapide début/milieu/fin ; ajoutez `--full` pour forcer le décodage intégral 100 %).

---

### E. Découper uniquement une vidéo (`split`)

```powershell
python main.py split ma_video.mp4 --minutes 1
```

Options utiles :
- Garder uniquement certaines parties (`[1:2]`, `1:2`, `2:`, `:2`, `2`, `1,3`, numérotation à partir de `1`) :
  ```powershell
  python main.py split ma_video.mp4 --minutes 1 --parts "[1:2]"
  ```
- Découper **et** vérifier la santé de chaque segment conservé :
  ```powershell
  python main.py split ma_video.mp4 --minutes 1 --parts "[1:2]" --check
  ```
- Personnaliser le dossier de sortie *(par défaut : `storage/segments/<nom_du_fichier>/`)* :
  ```powershell
  python main.py split ma_video.mp4 --minutes 1 --job-id test1
  ```
- Nettoyer les segments temporaires juste après :
  ```powershell
  python main.py split ma_video.mp4 --minutes 1 --cleanup
  ```

---

## 3. Logs

À chaque exécution de `main.py`, les logs sont enregistrés dans :
- **Fichier rotatif** : **`storage/logs/transcodage.log`** *(5 Mo max par fichier, 3 sauvegardes)*.
- **Console** : sur `stderr` (la sortie JSON `--json` sur `stdout` reste propre).

Options communes à toutes les commandes (`inspect`, `check`, `split`) :
- Changer le niveau (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) :
  ```powershell
  python main.py inspect ma_video.mp4 --log-level DEBUG
  ```
- Désactiver l'écriture dans le fichier de log :
  ```powershell
  python main.py check ma_video.mp4 --no-log-file
  ```

---

## 4. API FastAPI, Migrations & Docker (`serve` / `migrate`)

```powershell
# Appliquer les migrations SQLite/Alembic
.\.venv\Scripts\python.exe main.py migrate

# Démarrer l'API REST FastAPI + Worker (Swagger sur http://127.0.0.1:8000/docs)
.\.venv\Scripts\python.exe main.py serve --host 127.0.0.1 --port 8000

# Lancer via Docker Compose (petit VPS : 1.5 vCPU / 1536 Mo RAM)
docker compose up --build -d
```

Pour les exemples complets `curl` / PowerShell (`/auth/register`, `/auth/login`, `/jobs`, `/jobs/{id}/download`), consultez [run-web.md](run-web.md).

---

## 5. Batch Google Drive / Kaggle (`scripts/kaggle_batch.py`)

Exécution séquentielle (1 vidéo à la fois) depuis Google Drive via `rclone` et `main.py normalize`, sans jamais supprimer les originaux :

```bash
python scripts/kaggle_batch.py --remote gdrive_jellyfin --source-dir "films" --upload-dir "films_mp4"
```

Reprise et gestion des erreurs (via `.log_<nom_dossier_source>` et `state` synchronisés dans `--upload-dir`) :
- **Retenter uniquement les vidéos en échec (`[error]`)** :
  ```bash
  python scripts/kaggle_batch.py --remote gdrive_jellyfin --source-dir "films" --upload-dir "films_mp4" --only-errors
  ```
- **Tout relancer en incluant aussi les anciens échecs** :
  ```bash
  python scripts/kaggle_batch.py --remote gdrive_jellyfin --source-dir "films" --upload-dir "films_mp4" --retry-failed
  ```
- **Prévisualiser la file sans télécharger ni transcoder** :
  ```bash
  python scripts/kaggle_batch.py --remote gdrive_jellyfin --source-dir "films" --upload-dir "films_mp4" --only-errors --dry-run
  ```

---

## 6. Lancer tous les tests du projet

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
