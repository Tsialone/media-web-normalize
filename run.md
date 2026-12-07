# Guide d'Exécution (`run.md`)

> **État actuel (fin du Sprint 1-2)** :
> - **Disponible** : découpage en segments de `X` minutes via `main.py` (`SourceVideo.split`).
> - **À venir (Sprints 1-3 et 1-4)** : vérification de santé (`check_health`) et extraction complète des points clés (`extract_profile`).

---

## 1. Tester sur une de vos vidéos

### Étape 1 — Déposer votre vidéo
Placez votre fichier vidéo dans le dossier **`storage/inputs/`**, par exemple :

```text
storage/inputs/ma_video.mp4
```

### Étape 2 — Lancer le découpage depuis le terminal (à la racine du projet)

```powershell
python main.py ma_video.mp4
```

Options utiles :
- Changer la taille des segments (ex. `1` minute au lieu de `5` par défaut) :
  ```powershell
  python main.py ma_video.mp4 --minutes 1
  ```
- Garder uniquement certaines parties (numérotation à partir de `1`) :
  ```powershell
  python main.py ma_video.mp4 --minutes 1 --parts "[1:2]"
  ```
  Syntaxes acceptées pour `--parts` :
  - `[1:2]` ou `1:2` : garde les parties **1 à 2** (incluses)
  - `2:` : à partir de la partie **2** jusqu'à la fin
  - `:2` : du début jusqu'à la partie **2**
  - `2` : uniquement la partie **2**
  - `1,3` : les parties **1 et 3**
- Personnaliser le nom du dossier de sortie *(par défaut, c'est le nom du fichier vidéo)* :
  ```powershell
  python main.py ma_video.mp4 --minutes 1 --job-id test1
  ```
- Nettoyer automatiquement les segments temporaires après exécution :
  ```powershell
  python main.py ma_video.mp4 --minutes 1 --cleanup
  ```

### Résultat
- Si la vidéo dure **<= `--minutes`** : elle n'est pas copiée, le terminal affiche directement le fichier source.
- Si la vidéo dure **> `--minutes`** : les segments conservés sont créés dans **`storage/segments/<nom_du_fichier>/`** (les parties non demandées via `--parts` sont supprimées automatiquement).

---

## 2. Lancer tous les tests du projet

```powershell
python -m unittest discover -s tests -v
```
