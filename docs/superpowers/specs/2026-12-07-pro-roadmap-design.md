# Clipcraft Pro Roadmap — Design

## Intent

Take Clipcraft from a working local prototype to a product a creator can rely on daily, and that can later be hosted for many users. "Pro" here means: exports never depend on an open browser tab, jobs survive restarts, AI picks genuinely good clips, captions look like what creators post, and the system can be deployed and sold.

Direction chosen by the assistant (user skipped the question): **reliable creator tool first, multi-user SaaS-ready second.** Each phase ships on its own.

## Where the system is today

- Vue 3 editor with timeline, captions, ratios, undo/redo; AI agent panel produces storyboards.
- FastAPI + Postgres (projects, clips, jobs). Jobs run on an in-process thread fed by an in-memory `queue.Queue` (`backend/jobs.py:25`) — queued/running jobs are lost on restart.
- Export is browser-side `MediaRecorder` capture in real time (`src/components/VideoEditor.vue:452`) — slow, tab must stay open, WebM, quality varies.
- Storyboard samples 8 frames + whole-file transcript text; no word timestamps, so captions are one block per beat.
- No auth, single shared AI key, local disk media, 300 MB / 30 min limits.

## Goals

1. Server-side, frame-accurate MP4 export with burned-in captions.
2. Durable job system that survives restarts and can run as a separate worker process.
3. AI that returns multiple ranked clip candidates with word-level captions.
4. Pro editor features: animated caption styles, auto-reframe for 9:16, b-roll/music tracks, brand kits.
5. Accounts, workspaces, object storage, and deployable packaging.
6. Publishing and billing.

## Non-goals

- Native desktop/mobile apps.
- Real-time collaborative editing (multi-cursor).
- Training our own models; we call OpenAI-compatible APIs and local FFmpeg.

## Anti-goals

- Server export that silently differs from the editor preview (cuts, ratio crop, caption timing must match).
- Any feature that returns stored API keys to the browser.
- Jobs that spin forever in the UI.

## Approaches considered (job + render backbone)

| Approach | Trade-off | Decision |
|---|---|---|
| **Postgres-backed queue (`SELECT … FOR UPDATE SKIP LOCKED`) + standalone worker** | No new infra; Postgres already required; good to tens of concurrent jobs | **Chosen for Phase 1** |
| Redis + Celery/RQ | Mature, scales further; adds a service and ops burden now | Revisit in Phase 4 if throughput demands |
| Keep in-process thread, add restart recovery only | Cheapest; still blocks API process during renders, can't scale workers | Rejected |

Render engine: FFmpeg `filter_complex` (trim/atrim → concat → scale+crop → ASS subtitles). Rejected: headless-browser rendering of the editor canvas (slow, heavy, same quality problems as today).

## Phases

### Phase 1 — Production core (detailed plan: `docs/superpowers/plans/2026-12-07-pro-phase1-production-core.md`)
- Durable DB queue: claim with `SKIP LOCKED`, `attempts`, `locked_at`, stale-job recovery, `python worker.py` entrypoint (API can still start an embedded worker for local dev).
- `render` job type: FFmpeg MP4 (H.264/AAC) from the saved timeline, captions burned via ASS, output in `media/<project>/renders/`.
- Editor "Export video" saves the timeline, enqueues render, shows progress, offers download. Browser export stays as offline fallback.

### Phase 2 — AI clip quality
- Cached word-level transcript per project (`transcripts` table; Whisper `verbose_json` with word timestamps).
- "Find clips" job: LLM ranks N candidate clips (hook strength, self-contained, length 15–60 s) → `clips` rows with `score`, `reason`.
- Word-level captions mapped to output time; caption style presets (karaoke highlight, pop-in, boxed) rendered as ASS.
- Silence and filler-word removal as a one-click timeline operation.
- Auto-reframe for 9:16: face/subject tracking (MediaPipe/OpenCV) producing a crop path the renderer follows.

### Phase 3 — Editor pro
- Multi-track timeline: b-roll overlays (from existing asset catalog), music track with auto-ducking, logo watermark.
- Brand kits: fonts, colors, caption preset, intro/outro.
- Waveform and filmstrip thumbnails (server-generated sprites), keyboard shortcuts, snapping.
- Batch export: render all selected clip candidates in one action.

### Phase 4 — Accounts and hosting
- Auth (email + OAuth), users, workspaces; every project/job row scoped by `workspace_id`.
- Per-workspace encrypted AI settings; usage tracking per job.
- S3-compatible storage for media and renders, signed URLs; resumable uploads (tus) and higher limits.
- Docker Compose (api, worker, postgres, minio), CI (pytest, vitest, build), structured logging, Sentry, rate limits.

### Phase 5 — Distribution and monetization
- Publish to YouTube Shorts / TikTok / Instagram via OAuth; scheduling.
- Share/review links with timestamped comments.
- Stripe plans with credit metering (render minutes, AI minutes).

## Left to the builder

Library choices inside each phase (e.g., MediaPipe vs. OpenCV for reframing), UI layout details, and exact caption preset visuals — each later phase gets its own plan before work starts.
