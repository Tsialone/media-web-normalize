# Guide d'Exécution (`run.md`)

> **État actuel (Sprint 2-2 terminé)** :
> - **Disponible** : découpage (`split`), vérification de santé (`check` / `split --check`), inspection complète (`inspect`), matrice de compatibilité Web et **décision de normalisation** (`check-web` avec `--lang`) via `main.py`.
> - **À venir (Sprints 2-3 et 2-4)** : traitement FFmpeg effectif (`normalize`) vers `storage/outputs/`.

---

## 1. Préparer une vidéo

Placez votre fichier vidéo dans **`storage/inputs/`**, par exemple :

```text
storage/inputs/ma_video.mp4
```

*(Vous pouvez aussi passer un nom relatif dans `storage/segments/`, ex. `ma_video/segment_0000.mp4`, ou un chemin complet.)*

---

## 2. Commandes disponibles (`main.py`)

### A. Évaluer la compatibilité Web et la décision (`check-web`) *(Sprint 2-1 / 2-2)*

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

### B. Inspection complète (`inspect`)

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

### C. Vérifier uniquement la santé d'une vidéo (`check`)

```powershell
python main.py check ma_video.mp4
```

Vérifie : conteneur valide, flux vidéo réel (hors pochette), dimensions/durée, cohérence des timestamps et intégrité de décodage.

---

### D. Découper uniquement une vidéo (`split`)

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

## 4. Lancer tous les tests du projet

```powershell
python -m unittest discover -s tests -v
```
