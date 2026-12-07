# Guide d'Exécution (`run.md`)

> **État actuel (fin du Sprint 1-3)** :
> - **Disponible** : découpage (`split`) et vérification de santé (`check` / `split --check`) via `main.py`.
> - **À venir (Sprint 1-4)** : extraction complète des points clés (`extract_profile`).

---

## 1. Préparer une vidéo

Placez votre fichier vidéo dans **`storage/inputs/`**, par exemple :

```text
storage/inputs/ma_video.mp4
```

*(Pour vérifier un segment déjà découpé, vous pouvez aussi passer directement son nom relatif dans `storage/segments/`, ex. `ma_video/segment_0000.mp4`, ou un chemin complet.)*

---

## 2. Commandes disponibles (`main.py`)

### A. Vérifier la santé d'une vidéo (`check`)

```powershell
python main.py check ma_video.mp4
```

Vérifie : conteneur valide, flux vidéo réel (hors pochette), dimensions/durée, cohérence des timestamps et intégrité de décodage.

---

### B. Découper une vidéo en segments de `X` minutes (`split`)

```powershell
python main.py split ma_video.mp4
```

Options utiles :
- Définir la durée d'un segment en minutes (ex. `1` min au lieu de `5`) :
  ```powershell
  python main.py split ma_video.mp4 --minutes 1
  ```
- Garder uniquement certaines parties (numérotation à partir de `1`) :
  ```powershell
  python main.py split ma_video.mp4 --minutes 1 --parts "[1:2]"
  ```
  Syntaxes acceptées pour `--parts` : `[1:2]`, `1:2`, `2:`, `:2`, `2`, `1,3`.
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
  python main.py split ma_video.mp4 --minutes 1 --check --cleanup
  ```

---

## 3. Lancer tous les tests du projet

```powershell
python -m unittest discover -s tests -v
```
