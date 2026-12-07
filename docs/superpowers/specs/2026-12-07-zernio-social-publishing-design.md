# Zernio Social Publishing — Design

## Intent

Let a Clipcraft user connect their social accounts and publish (or schedule) a finished, server-rendered video to them without leaving the app. This is the first piece of the "social team" direction and pulls the roadmap's Phase 5 publishing forward. Zernio (https://docs.zernio.com) does the platform OAuth, media hosting and per-network publishing.

User request: "add Zernio for social media connection and give upload content to social media too". User skipped the follow-up question; the calls below marked *(assistant's call)* are the assistant's.

## Goals

1. Store a Zernio API key server-side (encrypted, never returned to the browser).
2. Connect social accounts (TikTok, YouTube, Instagram, Facebook, LinkedIn, X, Threads) through Zernio's hosted OAuth and list/disconnect them in Settings.
3. From the editor, after a completed and current server render, publish it now or schedule it to one or more connected accounts with a caption (plus YouTube title and TikTok settings).
4. Show each destination's result (published / scheduled / failed, live URL, error) and let the user refresh it.

## Non-goals

- Multiple brands / clients (one Zernio profile only) *(assistant's call: user didn't answer; single-brand is simplest and matches the single-user app)*.
- Webhooks (localhost can't receive them); status is refreshed by polling on demand.
- Analytics, comments, inbox, ads, Bluesky/Telegram/credential platforms.
- Posting browser-exported files or raw source uploads — only server renders.

## Anti-goals

- **Double posting** — a retried job or double-click must never create two posts (use `Idempotency-Key` = Clipcraft job id).
- **Posting something other than what the user previewed** — only a completed render whose timeline fingerprint matches the current edit (Phase 1 Task 4 fingerprint) can be published.
- **Leaking the Zernio key** to the browser, logs, or job results.
- **TikTok without explicit consent** — TikTok requires the user to confirm the content preview; the UI must ask, the backend must reject without it.

## Constraints

- Zernio **API v2**: base `https://api.zernio.com/v2`, `Authorization: Bearer <key>`, ids under `id`, typed errors `{error: {code, type, message, param, retryable, requestId}}`, `429` with `Retry-After`. v1 is unsupported after 2027-03-07 and new features ship only in v2 (from 2026-12-07). Contract source: `https://zernio.com/openapi-v2.yaml`.
- Operations used: `GET/POST /profiles`, `POST /connections` (OAuth → `status: awaiting_authorization` + `authUrl`; may return `awaiting_selection` with `options`, completed by `POST /connections/{id}/complete`), `GET /connections/{id}`, `GET /accounts?profileId=`, `DELETE /accounts/{accountId}`, `POST /media/uploads` → `PUT uploadUrl` → `POST /media/uploads/{id}/complete`, `POST /posts` (`publishNow` or `scheduledFor` with offset; destinations in `platforms[]` with `platformOptions`), `GET /posts/{postId}`.
- Rendered MP4s live on localhost, so they must be uploaded to Zernio (platforms can't fetch `localhost`).
- Single-user, localhost trust boundary (no Clipcraft auth yet). Encryption reuses `AI_CONFIG_ENCRYPTION_KEY` (Fernet) from `backend/settings.py`.
- Publishing runs as a `publish` job on the Phase 1 Postgres queue.

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **Backend Zernio client (httpx) + publish job on our queue** | Key stays server-side; retries/heartbeat/recovery for free; upload of large MP4s happens off the request thread | **Chosen** |
| Official `zernio-sdk` Python package | Less code; but adds a dependency whose v2 namespace is new, and our tests mock httpx easily | Rejected for now *(assistant's call)* |
| Browser calls Zernio directly | No backend work; exposes the API key to the browser | Rejected (anti-goal) |
| Zernio hosted MCP from the AI agent | Interesting for the "AI social team" later; not a user-facing publish flow | Later |

## Design

- **Settings**: `social_configuration` row (`encrypted_api_key`, `profile_id`). Saving a key validates it by listing profiles; uses the default profile, else the first, else creates "Clipcraft". `ZERNIO_API_KEY` env var is a fallback, like `OPENAI_API_KEY`.
- **Connect**: Settings → "Connect TikTok" etc. → backend creates a connection with `redirectUrl = CLIPCRAFT_APP_URL` (default `http://localhost:5173/`) plus `?social=return` → browser goes to `authUrl` → comes back with `connected`/`accountId` or `error`/`error_message` → app opens Settings, shows a toast, reloads accounts. If a connection is `awaiting_selection`, Settings shows its `options` as a pick list and completes it.
- **Publish**: Editor shows **Post to social** once a render is completed and current. Dialog: accounts (checkboxes, connected only), caption, YouTube title (if YouTube picked, default project title), TikTok privacy + allow comment/duet/stitch + "I've previewed this video" consent (if TikTok picked), Post now / Schedule (local date-time → ISO with offset). Submit → `publish` job → worker uploads the MP4 to Zernio, creates the post with `Idempotency-Key: <jobId>`, stores a `social_posts` row → dialog shows per-destination results with links; **Refresh status** re-reads the post.

## Left to the builder

Exact `platformOptions` field names for YouTube/Instagram beyond those listed (read from the spec), UI layout details, and how errors are worded beyond the copy pinned in the plan.
