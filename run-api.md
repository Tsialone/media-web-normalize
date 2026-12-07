# Guide de Test API — Bruno / Postman (`run-api.md`)

Ce guide décrit comment tester l'ensemble de l'API FastAPI (**Auth JWT / Cookie `HttpOnly` → Upload → Suivi temps réel → Download / Range → Suppression**) directement avec **Bruno** *(ex. collection `transcodage_collection/`)* ou **Postman**.

---

## 1. Démarrer l'API + le Worker

Une fois votre environnement virtuel Python activé :

```bash
python main.py serve --host 127.0.0.1 --port 8000
```

- API disponible sur `http://127.0.0.1:8000`
- Schéma OpenAPI (pour import direct) : `http://127.0.0.1:8000/openapi.json`
- Documentation Swagger : `http://127.0.0.1:8000/docs`

> **Astuce Bruno / Postman** : vous pouvez importer **`http://127.0.0.1:8000/openapi.json`** (*Import Collection → URL*) pour générer toutes les routes automatiquement.

---

## 2. Variables d'environnement conseillées (Bruno / Postman)

Créez un environnement local (ex. `local`) avec ces variables :

| Variable | Valeur initiale |
| :--- | :--- |
| `baseUrl` | `http://127.0.0.1:8000` |
| `token` | *(laisser vide)* |
| `jobId` | *(laisser vide)* |

---

## 3. Scénario complet pas à pas

### 1) Vérifier la santé du service
- **Requête** : `GET {{baseUrl}}/health`
- **Réponse attendue (`200 OK`)** : `status: "ok"`, `ffmpeg_available: true`, `ffprobe_available: true`, `worker_running: true`.

---

### 2) Créer un compte utilisateur
- **Requête** : `POST {{baseUrl}}/auth/register`
- **Body → JSON** :
```json
{
  "email": "alice@example.com",
  "username": "alice",
  "password": "mon-password-123"
}
```
- **Réponse attendue** : `201 Created` avec `user_id`, `email`, `username`.

---

### 3) Se connecter (`Cookie HttpOnly` ou `Bearer JWT`)
- **Requête** : `POST {{baseUrl}}/auth/login`
- **Body → JSON** :
```json
{
  "email": "alice@example.com",
  "password": "mon-password-123"
}
```
- **Réponse attendue (`200 OK`)** : retourne `access_token` **et** pose le cookie `HttpOnly` `transcodage_access_token`.

Deux façons d'utiliser l'authentification dans Bruno / Postman :
- **Mode Cookie `HttpOnly` (identique au futur React — recommandé)** : ne rien configurer du tout ! Bruno et Postman stockent et renvoient automatiquement le cookie `transcodage_access_token` sur toutes les requêtes suivantes.
- **Mode Bearer JWT (optionnel)** : copiez `access_token` dans la variable `{{token}}` et configurez l'onglet **Auth → Bearer Token = `{{token}}`** *(si `Cookie` est désactivé)*.
  - Script post-réponse Bruno *(onglet Script → Post Response)* :
    ```js
    if (res.status === 200 && res.body?.access_token) {
      bru.setEnvVar("token", res.body.access_token);
    }
    ```
  - Script post-réponse Postman *(onglet Scripts → Post-response)* :
    ```js
    if (pm.response.code === 200) {
      pm.environment.set("token", pm.response.json().access_token);
    }
    ```

---

### 4) Vérifier le profil connecté
- **Requête** : `GET {{baseUrl}}/auth/me`
- **Réponse attendue** : `200 OK` avec le profil d'Alice.

---

### 5) Uploader une vidéo (`uploads` → `chunks` → `commit`)
L'upload se fait en 3 étapes non bloquantes (zéro `multipart`, zéro fichier temporaire) :

1. **Initialiser le job (< 5 ms)** : `POST {{baseUrl}}/jobs/transcodes`
   - **Body → JSON** :
   ```json
   {
     "filename": "mon_film.mkv",
     "lang": "fra",
     "device": "cpu",
     "preset": "veryfast",
     "crf": 23,
     "minutes": 5,
     "parts": "1:2"
   }
   ```
   - Réponse **`201 Created`** (`status: "uploading"`, `job_id` → `{{jobId}}`).
   - **Script post-réponse pratique (Bruno)** :
     ```js
     if (res.status === 201 && res.body?.job_id) {
       bru.setEnvVar("jobId", res.body.job_id);
     }
     ```
2. **Envoyer le binaire en streaming direct** : `PUT {{baseUrl}}/jobs/transcodes/{{jobId}}/chunks` *(optionnel : `?offset=0` pour reprise/ordre strict)*
   - **Body → Binary (`File` dans Bruno/Postman)** : sélectionnez le fichier `.mkv`/`.mp4` (ou envoyez des morceaux de 5–10 Mo depuis React).
   - Réponse **`200 OK`** (`received_bytes`).
3. **Lancer le transcodage** : `POST {{baseUrl}}/jobs/transcodes/{{jobId}}/commit` *(body vide)*
   - Réponse **`202 Accepted`** (`status: "pending"`, réveille immédiatement le worker).

---

### 6) Suivre la progression en temps réel
- **Requête** : `GET {{baseUrl}}/jobs/transcodes/{{jobId}}`
- Relancez la requête quelques fois : `progress_percent` et `progress_label` évoluent jusqu'à `status: "completed"` (`web_score_percent: 100.0`, `download_url: "/jobs/transcodes/.../download"`).
- **Lister tous vos jobs de transcodage** : `GET {{baseUrl}}/jobs/transcodes`

---

### 7) Télécharger ou tester le streaming `Range`
- **Téléchargement complet** : `GET {{baseUrl}}/jobs/transcodes/{{jobId}}/download` → `200 OK` *(dans Bruno/Postman, utilisez l'option de sauvegarde fichier pour enregistrer le `.mp4`)*.
- **Test streaming partiel HTTP Range** : ajoutez dans **Headers** :
  - `Range`: `bytes=0-1023`
  - **Réponse attendue** : `206 Partial Content` avec `Content-Range` et `Accept-Ranges: bytes`.

---

### 8) Supprimer un job et se déconnecter
- **Supprimer le job et le MP4** : `DELETE {{baseUrl}}/jobs/transcodes/{{jobId}}` → **`204 No Content`** *(renvoie `409 Conflict` si le job est `running`)*.
- **Déconnexion (efface le cookie `HttpOnly`)** : `POST {{baseUrl}}/auth/logout` → **`200 OK`** (`{"logged_out": true}`).

---

### 9) Analyser une vidéo (Santé, Profil, Matrice Web & Décision)

Trois endpoints authentifiés permettent d'obtenir le diagnostic complet sans forcément lancer de transcodage :

1. **Inspection complète sur un fichier (`POST {{baseUrl}}/media/inspections`)** :
   - **Body → Multipart Form** : `file` *(File)*, `lang` *(Text optionnel, ex. `fra`)*, `full_health_check` *(`false` par défaut)*.
   - **Réponse (`200 OK`)** : `health`, `profile`, `compatibility_matrix` *(score + toutes les cases `PASS`/`WARN`/`FAIL`)* et `normalization_plan` *(décision `copy_as_is` / `remux` / `transcode_*` / `reject`)*.
2. **Contrôle santé uniquement (`POST {{baseUrl}}/media/inspections/health`)** :
   - **Body → Multipart Form** : `file` *(File)*, `full_health_check` *(`false` par défaut)*.
   - **Réponse (`200 OK`)** : `is_healthy`, `has_video_stream`, `decode_errors_count`, `errors`, `warnings`.
3. **Inspecter un job déjà uploadé ou terminé (`POST {{baseUrl}}/media/inspections/jobs/{{jobId}}`)** *(sans ré-uploader le fichier !)* :
   - Paramètres query optionnels : `?target=auto` (`auto` | `source` | `output`), `&lang=fra`, `&full_health_check=false`.
   - Utile sur un gros film (2 Go) juste après `PUT .../chunks` *(avant `/commit`)* pour prévisualiser sa matrice Web et sa décision, ou après `completed` pour vérifier le score `100.0%` du MP4 final.

---

## 4. Cas de sécurité & d'erreur à vérifier

| Test dans Bruno / Postman | Résultat attendu |
| :--- | :--- |
| Appeler `GET {{baseUrl}}/jobs/transcodes` sans cookie ni token | `401 Unauthorized` |
| Créer un 2e compte (`bob`), puis appeler `GET {{baseUrl}}/jobs/transcodes/{{jobId}}` d'Alice | `403 Forbidden` |
| Appeler `GET {{baseUrl}}/jobs/transcodes/id-inexistant` | `404 Not Found` |
| Envoyer `device = tpu` ou `parts = abc` sur `POST /jobs/transcodes` | `400 Bad Request` |
| Appeler `POST /jobs/transcodes/{id}/commit` sans aucun chunk | `400 Bad Request` |
| Envoyer une vidéo dépassant `TRANSCODAGE_MAX_FILE_SIZE_MB` sur `PUT .../chunks` | `413 Content Too Large` |
| Uploader un fichier texte renommé en `fake.mp4` | `202` puis `GET /jobs/transcodes/{id}` passe à `status: "rejected"` avec `error_message` |
