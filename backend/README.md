# Optional AI storyboard API

A standalone FastAPI service for the Vue editor. It processes an uploaded video for a single request, samples eight frames and transcribes its audio with OpenAI when an audio stream exists. It returns source video time ranges for the editor to apply; it does not edit or persist the media.

## Run

Install Python 3.10+, FFmpeg and FFprobe (both must be on `PATH`). From `backend`:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:OPENAI_API_KEY = "your-api-key" # optional fallback until a key is saved in PostgreSQL
$env:DATABASE_URL = 'postgresql://localhost:5432/clipcraft' # replace with your connection URL
$env:AI_CONFIG_ENCRYPTION_KEY = "paste-a-Fernet-key-here"
python -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Generate a persistent encryption key once with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and keep it outside version control. Changing that key makes stored API keys unreadable. On macOS/Linux, activate with `source .venv/bin/activate` and export environment variables with `export`. `DATABASE_URL` and `AI_CONFIG_ENCRYPTION_KEY` are required to save settings. Without a stored key, the storyboard API falls back to `OPENAI_API_KEY`; its model fallback is `OPENAI_MODEL` (default `gpt-4.1-mini`). `OPENAI_TRANSCRIPTION_MODEL` defaults to `whisper-1`. Set `OPENAI_BASE_URL` (default `https://api.openai.com/v1`) to use any OpenAI-compatible gateway, e.g. `http://127.0.0.1:3425/v1`; if that gateway has no `audio/transcriptions` endpoint, storyboards are built from frames only. Use a vision model that supports JSON output. With no key, `POST /api/storyboard` returns HTTP 503 and `detail.code: ai_not_configured`.

Apply the root Prisma migration before configuring `DATABASE_URL`. The Python runtime uses `psycopg` against `ai_configuration` with text ID `default`, columns `provider`, `model`, `encrypted_api_key`, `created_at`, and `updated_at`. Prisma owns the schema only; the API explicitly updates `updated_at` on each write. `GET /api/ai-settings` returns `{ "provider": "openai", "model": "gpt-4.1-mini", "hasApiKey": false }` with effective values. `PUT /api/ai-settings` accepts JSON `{ "provider": "openai", "model": "gpt-4o-mini", "apiKey": "..." }` and returns the same redacted response. `apiKey` omitted preserves the stored key; an empty string clears it. Only OpenAI is supported. The encrypted key is stored in `ai_configuration.id = 'default'` and plaintext is never returned.

Bind only to `127.0.0.1`; CORS defaults to local Vite origins on port 5173 (`STORYBOARD_CORS_ORIGINS` overrides it). The settings routes have no authentication: local access and the configured CORS are the trust boundary, so do not expose this server through a public reverse proxy. CORS alone does not protect the API from non-browser clients.

## Background jobs and worker

Storyboard, YouTube import and render jobs are stored in the PostgreSQL `jobs` table and processed by a worker that claims queued rows (`FOR UPDATE SKIP LOCKED`), heartbeats while running, and requeues a running job whose lock is older than 15 minutes (failing it after 3 attempts). By default the API starts an in-process worker (`CLIPCRAFT_EMBEDDED_WORKER=1`). To run jobs in a separate process instead, start the API with `$env:CLIPCRAFT_EMBEDDED_WORKER = "0"` and, from `backend` with the same `DATABASE_URL`, run:

```powershell
python worker.py
```

Poll a job with `GET /api/jobs/{jobId}` or list a project's jobs with `GET /api/projects/{projectId}/jobs`.

The embedded worker processes one job at a time (start extra `python worker.py` processes for parallelism); it is not started when `DATABASE_URL` is unset, and it backs off (up to 60 s) while the database is unreachable.

Upgrading from the old in-memory worker: jobs it left `queued` (or `running`) in the table are picked up and run on the first start after the upgrade.

## Rendering to MP4

`POST /api/projects/{projectId}/render` (no body) queues a `render` job for the project's saved timeline and returns HTTP 200 with the job body (`type: "render"`, `status: "queued"`). It returns 422 `Project has no media to render` when the project has no media, 422 `Project media path is invalid` when the media path points outside `backend/media`, and 422 `Timeline has no segments to render` when the timeline has no usable segments. Rendering does not change the project status, so editing remains possible during export.

The worker renders with FFmpeg (1920×1080, 1080×1920, 1080×1080 or 1080×1350 by aspect ratio; H.264 + AAC, 30 fps, captions burned in). Progress runs 5 → 10–95 → 100. On completion, `result` is `{ "outputUrl": "/media/<projectId>/renders/<jobId>.mp4", "durationSec": 12.4, "aspectRatio": "9:16", "warnings": [] }`. The file is written to `backend/media/<projectId>/renders/<jobId>.mp4` (built in a temp folder beside it, then renamed, so the public URL never serves a partial file). Image overlays are not rendered yet; when the timeline has any, `warnings` contains `"overlays_skipped"`. FFmpeg errors mark the job `failed` with the error message.

## Social accounts (Zernio)

Clipcraft connects social accounts through [Zernio](https://zernio.com) (API v2). Environment variables:

- `ZERNIO_API_KEY`: fallback key used when no key is saved in Settings.
- `ZERNIO_BASE_URL`: API base URL, default `https://api.zernio.com/v2`.
- `CLIPCRAFT_APP_URL`: where the browser returns after a platform's OAuth screen, default `http://localhost:5173/`. Connections are created with `redirectUrl` = this URL plus `?social=return`.

A saved key is encrypted with `AI_CONFIG_ENCRYPTION_KEY` and stored with the Zernio profile id in `social_configuration` (id `default`); saving needs `DATABASE_URL`. The key is never returned, logged or included in error messages.

- `GET /api/social/settings` → `{ "hasApiKey": true, "profileId": "..." }` (`profileId` is `null` until a key is saved).
- `PUT /api/social/settings` with `{ "apiKey": "..." }` checks the key by listing Zernio profiles and keeps the default profile (else the first; else it creates a profile named `Clipcraft`), then stores the key and profile id. `{ "apiKey": null }` clears both. Returns the same shape as `GET`.
- `GET /api/social/accounts` → `[{ "id", "platform", "username", "displayName", "profilePicture", "status" }]` for the profile.
- `POST /api/social/connections` with `{ "platform": "tiktok" }` (one of `tiktok`, `youtube`, `instagram`, `facebook`, `linkedin`, `twitter`, `threads`; anything else is 422) → `{ "id", "status", "authUrl", "options" }`. Open `authUrl` in the browser.
- `GET /api/social/connections/{id}` → `{ "id", "status", "options", "error", "accountIds" }`.
- `POST /api/social/connections/{id}/complete` with `{ "optionIds": ["..."] }` (pages or organisations to connect) → the same shape.
- `DELETE /api/social/accounts/{id}` disconnects an account → `{ "ok": true }`.

Errors: with no key saved or in `ZERNIO_API_KEY`, account and connection routes return 503 `{ "code": "social_not_configured", "message": "Add a Zernio API key in Settings" }`. A key Zernio rejects (HTTP 401/403) returns 400 `{ "code": "zernio_auth", "message": "Zernio rejected the API key" }`; any other Zernio error returns 502 with Zernio's `code` and `message`.

## Request and response

`POST http://localhost:8000/api/storyboard` with multipart fields `video` (MP4, MOV, WebM, MKV or AVI) and `prompt` (1–2000 characters). Example:

```powershell
curl.exe -X POST http://localhost:8000/api/storyboard -F "video=@sample.mp4" -F "prompt=Create a concise vertical highlight"
```

Response:

```json
{
  "summary": "A concise highlight of the main demonstration",
  "aspectRatio": "9:16",
  "beats": [
    {"id": "opening", "title": "Opening", "purpose": "Establish context", "start": 1.2, "end": 4.5, "caption": "See it in action"}
  ]
}
```

Times are seconds in the original upload. Uploaded media and derived frames/audio live in a temporary directory removed after the request, including on failure. The service limits uploads to 300 MB and duration to 30 minutes. Invalid media returns 415, oversize uploads 413, invalid model responses or OpenAI failures 502. Sampling is sparse and may miss short events; review the returned beats before applying edits.

## Tests

```powershell
python -m pytest -q
```

Validation, encrypted-settings, and missing-key tests run without PostgreSQL or an API key. The media test uses FFmpeg when available. Live OpenAI and PostgreSQL integration require configured credentials and a migrated database.
