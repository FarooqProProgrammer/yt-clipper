# Zernio Social Publishing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Connect social accounts through Zernio and publish or schedule a completed, current server render to them from the editor.

**Architecture:** A small httpx client (`backend/zernio.py`) wraps Zernio API v2. `backend/social.py` owns the encrypted key/profile settings, account and connection endpoints, and a `publish` job type on the Phase 1 Postgres queue that uploads the render MP4 to Zernio and creates the post with an idempotency key. The Vue Settings page gets a Social accounts section; the editor gets a Post to social dialog that only offers current renders.

**Tech Stack:** FastAPI, httpx, psycopg 3, Prisma migrations, cryptography (Fernet), Vue 3 + TypeScript, Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-zernio-social-publishing-design.md`

## Global Constraints

- Zernio base URL: env `ZERNIO_BASE_URL`, default `https://api.zernio.com/v2`. Auth header `Authorization: Bearer <key>`. Contract: `https://zernio.com/openapi-v2.yaml` (operations listed in the spec's Constraints).
- Key resolution: stored encrypted key (Fernet via `settings._cipher()`, `AI_CONFIG_ENCRYPTION_KEY`) else env `ZERNIO_API_KEY`. The key never appears in any API response, job row, log line or exception message.
- App return URL: env `CLIPCRAFT_APP_URL`, default `http://localhost:5173/`; connection `redirectUrl` = that URL with query `social=return`.
- Supported connect platforms (exact strings): `tiktok`, `youtube`, `instagram`, `facebook`, `linkedin`, `twitter`, `threads`.
- HTTP timeouts: 30 s for JSON calls, 600 s for the media `PUT`.
- `POST /posts` always carries `Idempotency-Key: <clipcraft job id>`.
- `scheduledFor` sent to Zernio is ISO 8601 with an explicit offset and must be ≥ 2 minutes in the future at enqueue time.
- Caption (`content`) max 2200 chars; YouTube title max 100 chars, required when a YouTube destination is chosen (default: project title).
- Copy (exact): settings heading "Social accounts"; button "Post to social"; TikTok consent checkbox "I've previewed this video and agree to post it to TikTok"; disabled reason when the render is out of date "Render your latest edit before posting.".
- Errors from Zernio surface as `ZernioError(status, code, message, retryable, request_id)`; API routes map them to HTTP 502 with `detail = {"code": code, "message": message}` except 401/403 → 400 `{"code": "zernio_auth", "message": "Zernio rejected the API key"}`.

## Review Focus

- **Job retried after a crash mid-publish** (Phase 1 stale recovery re-runs it): must not create a second post → `Idempotency-Key` = job id; test asserts the same key is sent on both runs (Task 3 `test_publish_job_reuses_idempotency_key_on_retry`).
- **Zernio key leaking through an exception string** (httpx errors include request headers in some reprs) → `ZernioError` messages are built only from the response body; test asserts the key is absent from `str(error)` and from the job `error` (Task 1 `test_errors_never_include_api_key`, Task 3 `test_publish_failure_error_has_no_key`).
- **Stale render posted** after edits → backend requires the render job id to be the project's latest completed render AND the frontend gates on the fingerprint (Task 3 `test_publish_rejects_superseded_render`, Task 5 UI step).
- **TikTok chosen without consent** → 422 `"TikTok requires confirming the content preview"` (Task 3 `test_publish_requires_tiktok_consent`).
- **User returns from OAuth with `error`** (denied) → Settings shows `error_message` and does not claim success (Task 4 `parseSocialReturn` tests).

---

### Task 1: Zernio v2 HTTP client

**Files:**
- Create: `backend/zernio.py`
- Test: `backend/tests/test_zernio.py`

**Interfaces:**
- Produces:
  - `class ZernioError(Exception)` with attributes `status: int`, `code: str`, `message: str`, `retryable: bool`, `request_id: str | None`; `str(err)` = `f"{code}: {message}"`.
  - `class ZernioClient(api_key: str, base_url: str | None = None, transport: httpx.BaseTransport | None = None)` (`transport` for tests via `httpx.MockTransport`). Methods (each returns parsed JSON dicts/lists, unwrapping v2 list `data`):
    - `list_profiles() -> list[dict]`, `create_profile(name: str) -> dict`
    - `create_connection(platform: str, profile_id: str, redirect_url: str) -> dict` (returns Connection: `id, status, authUrl?, options, error, accountIds`)
    - `get_connection(connection_id: str) -> dict`, `complete_connection(connection_id: str, option_ids: list[str]) -> dict` (read body field name from the spec for `POST /connections/{id}/complete`)
    - `list_accounts(profile_id: str) -> list[dict]` (follows `pagination.nextCursor` until `hasMore` is false)
    - `delete_account(account_id: str) -> None`
    - `upload_media(path: Path, content_type: str = "video/mp4") -> str` — `POST /media/uploads {filename, contentType, size}` → `PUT uploadUrl` (no auth header, streamed file, `Content-Type` set) → `POST /media/uploads/{id}/complete` → returns completed `url`.
    - `create_post(body: dict, idempotency_key: str) -> dict`, `get_post(post_id: str) -> dict`
  - Non-2xx → `ZernioError` from the v2 error body (`error.code`, `error.message`, `error.retryable`, `error.requestId`); non-JSON body → `code="http_<status>"`. Network errors → `ZernioError(status=0, code="network_error", message="Could not reach Zernio", retryable=True)`.

- [ ] **Step 1: Write failing tests** with `httpx.MockTransport` handlers recording requests:

```python
def test_sends_bearer_key_and_base_url(): ...          # GET {base}/profiles, header Authorization == "Bearer sk_test"
def test_list_accounts_follows_cursor(): ...           # two pages (hasMore True then False) → 3 accounts, second request has cursor=
def test_upload_media_three_steps(tmp_path): ...       # order: POST /media/uploads (json filename/contentType/size), PUT uploadUrl without Authorization, POST /media/uploads/u1/complete; returns completed url
def test_create_post_sends_idempotency_key(): ...      # header Idempotency-Key == "job_1"
def test_v2_error_body_becomes_zernio_error(): ...     # 422 {"error":{"code":"invalid_field_value","message":"bad","retryable":false,"requestId":"r1"}} → status 422, code, message, request_id
def test_non_json_error_and_network_error(): ...       # 502 text → code "http_502"; transport raising httpx.ConnectError → code "network_error", retryable True
def test_errors_never_include_api_key(): ...           # for each error case, "sk_test" not in str(err) nor repr(err)
```

- [ ] **Step 2: Run** `cd backend; python -m pytest tests/test_zernio.py -v` → FAIL (`ModuleNotFoundError: zernio`)
- [ ] **Step 3: Implement `backend/zernio.py`** per Interfaces and Global Constraints (timeouts).
- [ ] **Step 4: Run** the same → PASS; full `python -m pytest -q` → PASS
- [ ] **Step 5: Commit** `feat(social): zernio v2 http client`

---

### Task 2: Social settings, accounts and connections API

**Files:**
- Modify: `prisma/schema.prisma`; Create: `prisma/migrations/20261209_social/migration.sql`
- Create: `backend/social.py`
- Modify: `backend/main.py` (routes; allow `DELETE` in CORS methods)
- Modify: `backend/README.md`
- Test: `backend/tests/test_social_api.py`

**Interfaces:**
- Consumes: `zernio.ZernioClient`, `ZernioError` (Task 1); `settings._cipher()`; `db.connect()`.
- Produces:
  - Tables: `social_configuration(id TEXT PK DEFAULT 'default', encrypted_api_key TEXT NULL, profile_id TEXT NULL, created_at, updated_at)`; `social_posts(id TEXT PK, project_id TEXT FK→projects ON DELETE CASCADE, job_id TEXT NOT NULL, render_job_id TEXT NOT NULL, zernio_post_id TEXT NULL, status TEXT NOT NULL DEFAULT 'pending', destinations_json TEXT NOT NULL DEFAULT '[]', content TEXT NOT NULL DEFAULT '', scheduled_for TIMESTAMP(3) NULL, error TEXT NULL, created_at, updated_at)` + index on `project_id`. (Prisma models `SocialConfiguration`, `SocialPost`.)
  - `social.resolve_client() -> tuple[ZernioClient, str]` (client, profile_id) — raises `HTTPException(503, {"code": "social_not_configured", "message": "Add a Zernio API key in Settings"})` when no key.
  - Routes:
    - `GET /api/social/settings` → `{"hasApiKey": bool, "profileId": str | None}`
    - `PUT /api/social/settings` body `{"apiKey": str | null}` → validates by `list_profiles()` (default profile → first → `create_profile("Clipcraft")`), stores encrypted key + profile id; `null` clears both; returns same shape as GET.
    - `GET /api/social/accounts` → `[{id, platform, username, displayName, profilePicture, status}]`
    - `POST /api/social/connections` body `{"platform": one of the 7}` → `{id, status, authUrl, options}`; 422 for other platforms.
    - `GET /api/social/connections/{id}` → `{id, status, options, error, accountIds}`
    - `POST /api/social/connections/{id}/complete` body `{"optionIds": [str]}` → same shape
    - `DELETE /api/social/accounts/{id}` → `{"ok": true}`
  - `ZernioError` mapping per Global Constraints.

- [ ] **Step 1: Write failing tests** (monkeypatch `social.resolve_client` / settings DB helpers; no network, no DB):

```python
def test_settings_get_never_returns_key(monkeypatch): ...         # response json has no "apiKey" and no key substring
def test_put_settings_picks_default_profile(monkeypatch): ...      # profiles [{id:p1,isDefault:false},{id:p2,isDefault:true}] → stored profile p2, key stored encrypted (not plaintext)
def test_put_settings_creates_profile_when_none(monkeypatch): ...  # create_profile("Clipcraft") called
def test_put_settings_bad_key_is_400(monkeypatch): ...             # ZernioError(401) → 400 code zernio_auth
def test_connect_rejects_unsupported_platform(): ...               # "bluesky" → 422
def test_connect_uses_app_return_url(monkeypatch): ...             # CLIPCRAFT_APP_URL=http://localhost:5173/ → redirect_url "http://localhost:5173/?social=return"
def test_accounts_requires_configuration(monkeypatch): ...         # no key → 503 social_not_configured
def test_zernio_error_maps_to_502(monkeypatch): ...                # ZernioError(422,"x","msg") → 502 {"code":"x","message":"msg"}
```

- [ ] **Step 2: Run** `python -m pytest tests/test_social_api.py -v` → FAIL
- [ ] **Step 3: Add migration + Prisma models**; `pnpm db:validate` → valid; apply to `clipcraft_test` with `pnpm db:migrate`.
- [ ] **Step 4: Implement `backend/social.py` + routes + README** (env vars `ZERNIO_API_KEY`, `ZERNIO_BASE_URL`, `CLIPCRAFT_APP_URL`).
- [ ] **Step 5: Run** full `python -m pytest -q` → PASS
- [ ] **Step 6: Commit** `feat(social): zernio settings, accounts and connections api`

---

### Task 3: Publish job

**Files:**
- Modify: `backend/social.py` (publish enqueue + runner + post refresh)
- Modify: `backend/jobs.py` (dispatch `publish` in `process_job`; `publish` failures must not reset project status, like `render`)
- Modify: `backend/main.py`
- Test: `backend/tests/test_social_publish.py`

**Interfaces:**
- Consumes: Task 2 tables/`resolve_client`; `jobs.create_job`, `jobs.get_job`, `jobs._set_job`, `jobs._project_media_file` pattern for containment; render job result `{outputUrl, ...}`.
- Produces:
  - `POST /api/projects/{project_id}/publish` body:
    `{"renderJobId": str, "content": str (≤2200), "destinations": [{"accountId": str, "platform": str}] (1..10, unique accountIds), "publishAt": str | null (ISO with offset), "youtubeTitle": str | null (≤100), "tiktok": {"privacyLevel": str, "allowComment": bool, "allowDuet": bool, "allowStitch": bool, "contentPreviewConfirmed": bool} | null}` → public job (type `publish`). 422s (exact detail strings): `"Render not found for this project"`, `"Render is not completed"`, `"Render is not the latest for this project"`, `"Choose at least one account"`, `"TikTok requires confirming the content preview"`, `"YouTube needs a title"`, `"Schedule time must be at least 2 minutes from now"`.
  - Runner `_run_publish(job)`: progress 10 → `upload_media(render file)` → 50 → `create_post(body, idempotency_key=job id)` where body = `{content, mediaItems: [{url, type: "video"}], platforms: [destinations with platformOptions], publishNow: true}` or `scheduledFor` → 90 → upsert `social_posts` row → completed with `result = {"socialPostId", "zernioPostId", "status", "destinations": [{"platform","accountId","status","url","error"}]}`. YouTube `platformOptions` gets the title; TikTok gets `privacyLevel, allowComment, allowDuet, allowStitch, contentPreviewConfirmed`.
  - `GET /api/projects/{project_id}/social-posts` → list of `social_posts` rows (public shape, newest first).
  - `POST /api/social-posts/{id}/refresh` → re-reads `get_post`, updates row, returns it.

- [ ] **Step 1: Write failing tests** (fake client object, monkeypatched DB helpers; no network/DB):

```python
def test_publish_rejects_superseded_render(monkeypatch): ...      # renderJobId completed but a newer completed render exists → 422 "Render is not the latest for this project"
def test_publish_requires_tiktok_consent(monkeypatch): ...         # tiktok destination, contentPreviewConfirmed False → 422 exact string
def test_publish_requires_youtube_title(monkeypatch): ...
def test_publish_rejects_near_schedule(monkeypatch): ...           # publishAt now+60s → 422
def test_publish_job_uploads_then_posts(monkeypatch, tmp_path): ...# order upload→create_post; body mediaItems url from upload; publishNow True; tiktok platformOptions keys; result destinations mapped
def test_publish_job_reuses_idempotency_key_on_retry(monkeypatch, tmp_path): ...  # run twice → both create_post calls idempotency_key == job id
def test_publish_failure_error_has_no_key(monkeypatch, tmp_path): ...  # ZernioError → job failed, error has no API key substring, project status untouched
def test_refresh_updates_row(monkeypatch): ...
```

- [ ] **Step 2: Run** `python -m pytest tests/test_social_publish.py -v` → FAIL
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4: Run** full `python -m pytest -q` → PASS
- [ ] **Step 5: Commit** `feat(social): publish renders to zernio as background jobs`

---

### Task 4: Settings — Social accounts

**Files:**
- Create: `src/lib/social.ts`, `src/lib/social.test.ts`, `src/components/SocialSettings.vue`
- Modify: `src/components/AiSettings.vue` (render `<SocialSettings />` below the AI section), `src/App.vue` (on load, if URL has `social=return`: open Settings, then `history.replaceState` to drop the params), `src/settings.css`

**Interfaces:**
- Consumes: Task 2 routes.
- Produces (`src/lib/social.ts`):
  - Types `SocialAccount {id, platform, username, displayName, profilePicture, status}`, `SocialConnection {id, status, authUrl?, options, error}`.
  - `fetchSocialSettings()`, `saveSocialKey(apiKey: string | null)`, `fetchSocialAccounts()`, `startConnection(platform)`, `fetchConnection(id)`, `completeConnection(id, optionIds)`, `disconnectAccount(id)` — throw `Error(detail.message ?? detail)` on non-2xx.
  - `parseSocialReturn(search: string): {kind: "connected", platform, username} | {kind: "error", message} | null` — `connected` param → connected; `error` param → error with `error_message` or `"Connection was cancelled"`; no `social=return` → null.
  - `SOCIAL_PLATFORMS: Array<{id, label}>` for the 7 platforms.
- UI: heading "Social accounts"; Zernio API key field (masked, "Saved" state, Remove); Connect buttons per platform (navigate `window.location.assign(authUrl)`); if a connection returns `awaiting_selection`, show its options with checkboxes and Complete; connected accounts list with avatar, platform, username, status pill (`disconnected` → "Reconnect" uses Connect again), Disconnect with confirm.

- [ ] **Step 1: Write failing tests** for `parseSocialReturn` (connected, error with message, error without message, unrelated query → null) and for one fetch helper surfacing `detail.message`.
- [ ] **Step 2: Run** `pnpm test` → FAIL
- [ ] **Step 3: Implement** `social.ts` → `pnpm test` PASS
- [ ] **Step 4: Build UI** per Interfaces; `pnpm build` → PASS
- [ ] **Step 5: Commit** `feat(social): social accounts settings`

---

### Task 5: Editor — Post to social

**Files:**
- Modify: `src/lib/social.ts` (+ tests), `src/components/VideoEditor.vue` (or a new `src/components/PublishDialog.vue` — preferred, to keep VideoEditor from growing), `src/editor.css`, `README.md`

**Interfaces:**
- Consumes: Task 3 routes; Phase 1 render state in `VideoEditor.vue` (`renderJob`, `renderStale` / `currentFingerprint`), `pollJob`.
- Produces:
  - `publishRender(projectId, body): Promise<ServerJob>`, `fetchSocialPosts(projectId)`, `refreshSocialPost(id)`, and pure `toPublishAt(localDateTime: string, now: Date): string | null` (returns ISO with the browser's offset; null for empty) and `validatePublishForm(form): string | null` (returns the first error message using the exact backend strings for consent/title/accounts).
  - **Post to social** button in the export dialog's completed state and in the editor toolbar; disabled with tooltip "Render your latest edit before posting." when there's no completed render or `renderStale` is true.
  - `PublishDialog`: account checkboxes (connected only; link "Connect accounts in Settings" when none), caption with char count /2200, YouTube title field when a YouTube account is checked (default project title), TikTok block when a TikTok account is checked (privacy select: PUBLIC_TO_EVERYONE / MUTUAL_FOLLOW_FRIENDS / SELF_ONLY; allow comment/duet/stitch toggles; consent checkbox with the exact copy), Post now / Schedule (datetime-local). Submit → `publishRender` → poll job → per-destination results (platform, status, "Open post" link when `url`, error text) + **Refresh status** button; recent posts for the project listed under it.

- [ ] **Step 1: Write failing tests** for `toPublishAt` (empty → null; `"2027-01-02T09:30"` → string ending in the local offset like `+05:00`/`Z`, parsing back to the same instant) and `validatePublishForm` (no accounts, TikTok without consent, YouTube without title, valid → null).
- [ ] **Step 2: Run** `pnpm test` → FAIL
- [ ] **Step 3: Implement helpers** → `pnpm test` PASS
- [ ] **Step 4: Build the dialog + wiring**; `pnpm build` → PASS; README "Post to social" section (Zernio key, connecting, posting, scheduling, limits).
- [ ] **Step 5: Commit** `feat(editor): post renders to social via zernio`
