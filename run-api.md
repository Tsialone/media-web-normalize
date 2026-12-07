# Guide de Test API — Bruno / Postman (`run-api.md`)

Ce guide décrit comment tester l'API FastAPI (**System → Auth JWT / Cookie `HttpOnly` → Upload fichier asynchrone `/files` → Download `Range` / Suppression**) directement avec **Bruno** *(collection `transcodage_collection/`)* ou **Postman**.

---

## 1. Démarrer l'API

Une fois votre environnement virtuel Python activé :

```bash
python main.py serve --host 127.0.0.1 --port 8000
```

- API disponible sur `http://127.0.0.1:8000`
- Schéma OpenAPI (pour import direct) : `http://127.0.0.1:8000/openapi.json`
- Documentation Swagger : `http://127.0.0.1:8000/docs`

> **Astuce Bruno / Postman** : importez **`http://127.0.0.1:8000/openapi.json`** (*Import Collection → URL*) pour générer automatiquement les routes actives.

---

## 2. Variables d'environnement conseillées (Bruno / Postman)

| Variable | Valeur initiale |
| :--- | :--- |
| `baseUrl` | `http://127.0.0.1:8000` |
| `token` | *(laisser vide)* |
| `fileId` | *(laisser vide)* |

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
- **Réponse attendue** : `201 Created`.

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
- **Réponse attendue (`200 OK`)** : retourne `access_token` et pose le cookie `HttpOnly` `transcodage_access_token`.
- **Vérifier le profil connecté** : `GET {{baseUrl}}/auth/me` → `200 OK`.

---

### 4) Uploader un fichier en streaming asynchrone (`/files`)

L'upload crée une entrée persistée dans **`files`** (`type`: `video`, `audio`, `subtitle`, `image`, `other`) avec un TTL configurable (`TRANSCODAGE_FILE_RETENTION_HOURS`, 24h par défaut) :

1. **Initialiser le fichier (< 5 ms)** : `POST {{baseUrl}}/files`
   - **Body → JSON** :
   ```json
   {
     "filename": "mon_film.mkv"
   }
   ```
   *(optionnel : `"type": "video"`, `"mime_type": "video/x-matroska"`)*
   - Réponse **`201 Created`** (`status: "uploading"`, `file_id` → `{{fileId}}`).
   - Script post-réponse pratique (Bruno) :
     ```js
     if (res.status === 201 && res.body?.file_id) {
       bru.setEnvVar("fileId", res.body.file_id);
     }
     ```
2. **Envoyer le binaire en streaming direct** : `PUT {{baseUrl}}/files/{{fileId}}/chunks` *(optionnel : `?offset=0`)*
   - **Body → Binary (`File` dans Bruno/Postman)** : sélectionnez le fichier local (ou morceaux depuis React).
   - Réponse **`200 OK`** (`received_bytes`).
3. **Finaliser le fichier** : `POST {{baseUrl}}/files/{{fileId}}/commit` *(body vide)*
   - Réponse **`200 OK`** (`status: "ready"`, `expires_at`, `download_url`).

---

### 5) Consulter, télécharger (`Range 206`), supprimer & se déconnecter

- **Lister vos fichiers** : `GET {{baseUrl}}/files` *(filtres optionnels : `?type=video&role=upload&limit=50`)*
- **Détails d'un fichier** : `GET {{baseUrl}}/files/{{fileId}}`
- **Spécifications vidéo (Santé, Profil, Matrice Web & Décision — avec cache DB)** : `GET {{baseUrl}}/files/{{fileId}}/specifications`
  - Query params optionnels : `?lang=fra`, `&full_health_check=false`, `&cache=true`
  - **1er appel** : analyse le fichier via `ffprobe`/`ffmpeg`, stocke le résultat dans la table `file_specifications` et retourne `cached: false`.
  - **Appels suivants (`cache=true` par défaut)** : lit directement la base sans recalculer (`cached: true`). Passez `?cache=false` (ou changez `lang`) pour forcer le recalcul et mettre à jour la base.
- **Téléchargement / Streaming `Range`** : `GET {{baseUrl}}/files/{{fileId}}/download` *(ajoutez `Range: bytes=0-1023` pour tester `206 Partial Content`)*
- **Supprimer un fichier** : `DELETE {{baseUrl}}/files/{{fileId}}` → **`204 No Content`**
- **Déconnexion** : `POST {{baseUrl}}/auth/logout` → **`200 OK`**

---

## 4. Cas de sécurité & d'erreur à vérifier

| Test dans Bruno / Postman | Résultat attendu |
| :--- | :--- |
| Appeler `GET {{baseUrl}}/files` sans cookie ni token | `401 Unauthorized` |
| Créer un 2e compte (`bob`), puis accéder au `{{fileId}}` d'Alice | `403 Forbidden` |
| Appeler `GET {{baseUrl}}/files/id-inexistant` | `404 Not Found` |
| Appeler `POST /files/{{fileId}}/commit` sans aucun chunk | `400 Bad Request` |
| Envoyer un chunk avec mauvais `?offset=` | `409 Conflict` |
| Envoyer un chunk dépassant `TRANSCODAGE_MAX_FILE_SIZE_MB` | `413 Content Too Large` |
