# Trend Research Agent — Design

## Intent

Give Clipcraft a research module where an AI agent finds what is going viral in a chosen niche and hands the user a ranked list of content ideas grounded in real, current videos. Example from the user: "YouTube, Korean niche — what's trending?". It is the "research" half of the "social team" direction; the editor (make) and Zernio (publish, separate plan) are the other halves.

What the user said: they want "a list of ideas, viral trends about a social niche", e.g. "YouTube Korean niche what trends"; research should use "native AI and browser" (not claude-eye, not an API key-based data source); they picked approach A (headless browser inside Clipcraft). Everything else below marked *(assistant's call)* is the assistant's proposal.

## Goals

1. A **Research** page: the user enters a niche (free text, e.g. "Korean street food", "K-drama recaps"), picks platform **YouTube** and a region/language (**Korea (ko-KR)** or **Worldwide (en-US)**), and starts a run.
2. A `research` background job (Phase 1 Postgres queue) runs an agent loop: the AI plans search queries → a headless Chromium (Playwright) searches YouTube and collects video cards → the AI reviews results and refines queries (max 3 rounds) → the AI writes the idea list.
3. Optional **hook analysis** *(assistant's call, on by default for the top 5 videos)*: download the first 20 s of the top evidence videos with `yt-dlp`, sample frames + audio with the existing `storyboard.py` helpers, and have the vision model describe the hook (first 3 s), on-screen text, pacing and format.
4. Output: 8–12 **ideas**, each with: working title, 3-second hook line, trend it rides, why now (1–2 sentences), suggested format (Short ≤60 s / long-form + target length), "trend score" 0–100, and 2–5 **evidence videos** (title, channel, views, age, URL, thumbnail) plus the hook breakdown when available.
5. Runs and ideas are saved; the page lists past runs; an idea can be **copied as Markdown** or **starred**. *(Opening an idea as a new editor project is a later step.)*

## Non-goals

- Facebook, Instagram, TikTok research in this version (no browser plan for them yet; YouTube first).
- Generating videos, scripts beyond the hook line, or thumbnails.
- Logged-in browsing, personalised feeds, or bypassing CAPTCHAs/consent walls beyond clicking a standard consent button.
- Downloading full videos or re-uploading anyone's content.

## Anti-goals

- **Made-up trends.** Every idea must cite evidence videos actually seen by the browser in this run; ideas with no evidence are dropped by validation, never shown.
- **Hammering YouTube.** Strict caps: ≤ 12 search page loads per run, ≥ 2 s between page loads, one run at a time per worker, ≤ 5 short downloads.
- **Silent failure.** If YouTube shows a consent wall, blocks, or the page layout changed so nothing can be parsed, the run fails with a clear message ("YouTube page could not be read — layout may have changed"), not an empty list.
- **Leaking the AI key** or storing raw HTML/frames longer than the run.

## Constraints

- Backend: Python FastAPI + Postgres job queue from Phase 1; jobs run in the embedded worker or `python worker.py`. New dependency: `playwright` (Python) with Chromium installed via `python -m playwright install chromium`; the job fails with "Playwright Chromium is not installed" if missing.
- AI: the existing OpenAI-compatible configuration (`resolve_settings()`, `OPENAI_BASE_URL`, e.g. the local gateway with `group/never-stuck`), chat completions with JSON output; vision for hook analysis. No web access from the model itself — all facts come from the browser.
- `yt-dlp` and FFmpeg already used by the project; `yt-dlp` is optional — without it hook analysis is skipped with a note, the run still succeeds.
- YouTube is automated against its terms; usage is low-volume research for the user's own content planning. README must say so.
- Localhost single-user trust boundary; no auth yet.

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **A. Headless Playwright browser in the worker + AI agent loop** | Free, no keys, fits the job system; scraping is brittle and against YouTube ToS | **Chosen by the user** |
| B. User's real Chrome via Browser MCP | Real signed-in browsing; only works inside an assistant session, not as an app feature | Rejected |
| C. Hosted browser (Browserbase etc.) | Robust vs blocking; paid, extra key, third party sees research | Rejected |
| (earlier) YouTube Data API | Official and stable; needs a Google API key — user asked for AI + browser instead | Rejected by user; could be a fallback later |

## How it works

1. **Plan** — AI gets niche + region and returns 4–6 search queries in the region's language (e.g. Korean for ko-KR) *(assistant's call)*.
2. **Browse** — for each query, Playwright opens `https://www.youtube.com/results?search_query=…&sp=<filter>` with the filter "Upload date: This week" + "Sort by: View count" *(assistant's call; the exact `sp` token is the builder's to find and pin in a constant)*, locale/`hl`/`gl` set from the region, and parses the first ~20 video cards (title, channel, views text, age text, duration, URL, thumbnail). Shorts shelf items are captured too, marked `isShort`. View/age text is normalised to numbers (handles "1.2M views", "조회수 120만회", "3 days ago", "3일 전").
3. **Refine** — AI sees the deduplicated results (compact JSON), may ask for up to 4 more queries per round, max 3 rounds total.
4. **Score** — per video `velocity = views / max(age_hours, 6)`; the backend ranks candidates; the AI clusters them into trends.
5. **Hooks** (optional) — top 5 by velocity: `yt-dlp --download-sections "*0-20"` low-res, frames at 0.5/1.5/3/6/10/15 s + transcript if audio is available, vision prompt → hook breakdown JSON.
6. **Write** — AI returns ideas JSON; backend validates (schema, 8–12 ideas, every evidence URL must be in the run's collected set, scores 0–100) and stores them.
7. **Progress** shown as steps: Planning → Searching (n/12) → Analysing hooks (n/5) → Writing ideas → Done.

## Data

- `research_runs(id, niche, platform, region, status, error, queries_json, stats_json, created_at, updated_at, job_id)`
- `research_videos(id, run_id, url, title, channel, views, age_hours, duration_sec, is_short, thumbnail_url, query, hook_json)`
- `research_ideas(id, run_id, rank, title, hook, trend, why_now, format, target_length_sec, score, evidence_urls_json, starred)`

## Decisions after builder review *(all assistant's calls; user said "proceed to add all")*

1. **Jobs without a project.** `jobs.project_id` becomes nullable (migration). `create_job` accepts `project_id=None`; stale recovery, `_reset_project_status` and `_public_job` are null-safe (`projectId: null`). Research jobs carry their run id in `prompt`/`result`, and `research_runs.job_id` points back. Existing project-scoped behaviour is unchanged.
2. **Too few valid ideas.** Validation drops only the evidence URLs not collected in this run; an idea is kept if ≥ 1 valid evidence URL remains. If fewer than 8 ideas survive, the AI gets **one** repair prompt listing the valid URLs. After that, ≥ 3 ideas → run `completed` with `stats.note = "Only N ideas had real evidence"`; < 3 → run `failed` with "Not enough evidence-backed ideas — try a broader niche".
3. **Caps and retries.** Caps are per run. Research jobs are **not retried**: stale recovery and worker release mark a `research` job `failed` with "Research was interrupted — start a new run" (and the run row likewise) instead of requeueing. Page-load/download counters live in `research_runs.stats_json`.
4. **Sharing the worker.** Research shares the FIFO queue with renders (a render may wait a few minutes; documented). "One run at a time" is **system-wide** for the browser phase via a Postgres advisory lock (`pg_try_advisory_lock`); if held, the run waits (polls every 5 s, max 10 min) then fails with "Another research run is using the browser".
5. **Hook transcript.** Use YouTube's own captions via `yt-dlp --write-auto-subs --sub-langs <region lang>,en --skip-download` (VTT, first 20 s) when available; otherwise frames only. No transcription endpoint is needed.

## Left to the builder

Playwright selectors and the YouTube filter token; exact prompts; page layout and styling of the Research page; how numbers like "1.2만" are parsed (with tests); retry/back-off details inside the caps above.
