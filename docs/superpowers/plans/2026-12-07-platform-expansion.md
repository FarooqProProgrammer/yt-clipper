# Clipcraft Platform Expansion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Clipcraft a usable local product: persist projects, run AI/import jobs asynchronously, improve the editor with undo/auto-captions, and import YouTube sources when possible.

**Architecture:** Expand Prisma schema for projects, clips, and jobs. Python FastAPI owns CRUD, media files under `backend/media`, and a background worker thread for storyboard/import jobs. Vue loads projects from the API, polls job status, and saves timeline edits.

**Tech Stack:** Vue 3, FastAPI, PostgreSQL, Prisma migrations, psycopg, FFmpeg, yt-dlp (optional), Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-ai-storyboard-design.md` plus the approved platform roadmap (persist → async jobs → editor upgrades → YouTube import).

## Global Constraints

- No public auth yet: localhost trust boundary remains.
- AI keys stay encrypted server-side and never return in GET bodies.
- Uploaded/imported media lives under `backend/media/` and is referenced by project rows.
- YouTube import uses yt-dlp when installed; otherwise jobs fail with a clear message.
- Keep Vite `/api` proxy to `127.0.0.1:8000`.

## Review Focus

- Saving a project twice updates the same row and does not duplicate clips.
- A failed AI job marks `failed` with an error and never leaves the UI spinning forever.
- Undo restores the previous timeline after applying a storyboard.
- Auto captions map to output time, not source time.
- YouTube import without yt-dlp fails cleanly without corrupting project state.

---

### Task 1: Prisma schema for projects, clips, jobs

**Files:**
- Modify: `prisma/schema.prisma`
- Create: `prisma/migrations/20261207_platform_expansion/migration.sql`

**Interfaces:**
- Tables: `projects`, `clips`, `jobs` with snake_case columns matching Python queries.

- [ ] **Step 1: Extend Prisma schema** with Project, Clip, Job models.
- [ ] **Step 2: Write matching SQL migration**.
- [ ] **Step 3: Validate schema**

Run: `$env:DATABASE_URL='postgresql://postgres:postgres@localhost:5432/clipcraft'; pnpm exec prisma validate`
Expected: schema valid

### Task 2: Python persistence + job APIs

**Files:**
- Create/Modify under `backend/`: `db.py`, `projects.py`, `jobs.py`, `main.py`, tests

**Interfaces:**
- `GET /api/projects`, `POST /api/projects`, `GET /api/projects/{id}`, `PUT /api/projects/{id}`
- `POST /api/projects/{id}/storyboard` enqueues job
- `POST /api/projects/import-youtube` creates project + import job
- `GET /api/jobs/{id}`, `GET /api/projects/{id}/jobs`
- Project payload includes timeline JSON `{segments, captions, aspectRatio}` and media URL path `/media/...`

- [ ] **Step 1: Write failing API tests** for create/list/update project and job enqueue without DB when mocked, or validation paths that do not need Postgres.
- [ ] **Step 2: Implement DB helpers and routes** with background worker.
- [ ] **Step 3: Serve `/media` statically from media dir**.
- [ ] **Step 4: Run backend tests**

Run: `python -m pytest -q`
Expected: all pass

### Task 3: Frontend project sync + job progress

**Files:**
- Create: `src/lib/api.ts`, `src/lib/api.test.ts`
- Modify: `src/App.vue`, `src/components/VideoEditor.vue`, `src/components/AiAgentPanel.vue`

**Interfaces:**
- Dashboard loads `/api/projects` when available, falls back to demo data if API offline.
- Editor save button PUTs timeline.
- Agent can enqueue persisted storyboard job when project has server id + media.

- [ ] **Step 1: Write api client tests** for status mapping.
- [ ] **Step 2: Wire dashboard + editor save/load**.
- [ ] **Step 3: Poll jobs and show progress toasts/cards**.
- [ ] **Step 4: Run frontend tests/build**

Run: `pnpm test` then `pnpm build`
Expected: pass

### Task 4: Editor undo/redo + auto captions

**Files:**
- Create: `src/lib/history.ts`, `src/lib/history.test.ts`
- Modify: `src/components/VideoEditor.vue`, `src/lib/storyboard.ts` if needed

**Interfaces:**
- `pushHistory`, `undo`, `redo` over `{segments, captions, ratio}` snapshots
- Apply storyboard pushes history first
- Auto captions: when applying beats with captions, create text layers automatically (already partly done); add transcript-style auto caption generation helper that chunks prompt/captions

- [ ] **Step 1: History tests RED/GREEN**.
- [ ] **Step 2: Wire Ctrl+Z / Ctrl+Y and toolbar buttons**.
- [ ] **Step 3: Ensure Apply storyboard is undoable**.
- [ ] **Step 4: Verify suite**

Run: `pnpm test`
Expected: pass

### Task 5: YouTube import path

**Files:**
- Modify: `backend/jobs.py`, `backend/main.py`, `src/App.vue`, tests

**Interfaces:**
- Dashboard Create clips with valid YouTube URL calls `POST /api/projects/import-youtube`
- Job downloads via yt-dlp into media dir, probes duration, updates project, optional auto storyboard enqueue

- [ ] **Step 1: Tests for invalid URL and missing yt-dlp error mapping**.
- [ ] **Step 2: Implement import worker**.
- [ ] **Step 3: Wire dashboard form**.
- [ ] **Step 4: Full verification**

Run: `pnpm test` and `python -m pytest -q`
Expected: pass
