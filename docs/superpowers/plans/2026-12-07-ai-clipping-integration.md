# AI Storyboard Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a creator request a storyboard, review source based scenes, and apply cuts, text, and aspect ratio to the video editor.

**Architecture:** Vue posts a local video and prompt to FastAPI. Python samples video frames and optionally transcribes audio, asks a configured model for structured JSON, and validates the result. PostgreSQL stores AI configuration; Prisma owns the schema and migrations while Python uses psycopg for queries. The editor maps the approved storyboard to its existing timeline model.

**Tech Stack:** Vue 3, TypeScript, shadcn style/Reka UI, pnpm, FastAPI, FFmpeg, OpenAI compatible model API, Prisma schema/migrations, PostgreSQL, psycopg, pytest, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-07-ai-storyboard-design.md`

## Global Constraints

- The browser never receives or persists the AI API key.
- The AI result is reviewed before Apply changes the timeline.
- AI media is temporary and removed after analysis.
- The local timing draft is labeled as content unaware.
- Bind the Python API to localhost for this single workspace prototype.

## Review Focus

- An invalid or too large upload returns a useful error and leaves no temp file.
- A model result with negative, reversed, or overlong time ranges cannot corrupt the timeline.
- An API key never appears in settings GET output or server logs.
- A video with no audio still yields a storyboard from sampled frames.
- Applying a second plan replaces the previous planned cuts and captions without duplicating layers.

---

### Task 1: Storyboard contract and timeline conversion

**Files:** Create `src/lib/storyboard.ts`; test `src/lib/storyboard.test.ts`; modify `src/components/VideoEditor.vue`.

**Interfaces:** `normalizeStoryboard(value: unknown, sourceDuration: number): Storyboard`; `storyboardEdits(storyboard: Storyboard): {segments: Segment[], captions: {text,start,end}[]}`.

- [x] Write tests for time clamping, invalid beats, ordered cuts, and output caption timing.
- [x] Run tests red against stubs.
- [x] Implement normalized storyboard and conversion.
- [x] Run focused tests green.
- [ ] Connect Apply to editor state, seek zero, and verify replacement behavior.

### Task 2: Python analysis endpoint

**Files:** Create `backend/app.py` and focused helpers/tests under `backend/` (final module names may follow the backend package structure).

**Interfaces:** `POST /api/storyboard` multipart `video`, `prompt` → `{summary,aspectRatio,beats:[{id,title,purpose,start,end,caption}]}`.

- [ ] Test missing key, invalid upload, model JSON boundaries, and no audio media.
- [ ] Probe media with FFprobe; sample frames and optional audio with FFmpeg; call model; validate returned beats against duration.
- [ ] Delete temporary media in success and failure paths.
- [ ] Run backend tests.

### Task 3: Prisma schema and Python settings API

**Files:** Create `prisma/schema.prisma`, `prisma/migrations/.../migration.sql`, `backend/settings.py`, tests; modify `package.json` for Prisma scripts and backend app routes.

**Interfaces:** `GET /api/ai-settings` → `{provider,model,hasApiKey}`; `PUT /api/ai-settings` accepts `{provider,model,apiKey?}` and returns the same safe shape. Single row `AiConfiguration` with encrypted key.

- [ ] Test safe GET response, validated PUT, key encryption, and model lookup for storyboard generation.
- [ ] Add Prisma schema/migration and run `pnpm prisma validate` / generate or migration validation without requiring a live DB.
- [ ] Implement Python settings service using psycopg and a server side encryption key.
- [ ] Run tests; check that missing database reports a clear configuration error.

### Task 4: AI agent and Settings UI

**Files:** Create `src/components/AiAgentPanel.vue`, `src/components/AiSettings.vue`; modify `src/components/VideoEditor.vue`, `src/App.vue`, `src/editor.css`, `vite.config.ts`, `README.md`.

**Interfaces:** Agent emits `apply(Storyboard)`; settings calls `/api/ai-settings`; editor applies cuts and captions with `storyboardEdits`.

- [ ] Add right side shadcn style agent panel with prompt, loading/error, summary, ordered beat cards, and Apply.
- [ ] Add local timing draft fallback marked content unaware when the backend is unavailable.
- [ ] Add AI Settings page with masked API key input, model selection, save feedback, and no key echo.
- [ ] Proxy `/api` to local FastAPI in Vite and document Python/Postgres setup.
- [ ] Run `pnpm test`, `pnpm build`, backend tests, and a practical storyboard apply check.
