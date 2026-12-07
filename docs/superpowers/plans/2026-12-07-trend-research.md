# Trend Research Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Research page where an AI agent, driving a headless Chromium, finds this week's fast-growing YouTube videos for a niche and region and returns 8–12 evidence-backed content ideas.

**Architecture:** A `research` job on the Phase 1 Postgres queue runs `backend/research/agent.py`: AI plans queries → `browser.py` (Playwright) loads YouTube search pages and parses cards → AI refines (≤3 rounds) → optional hook analysis of the top 5 (yt-dlp first 20 s + auto-captions, frames to the vision model) → AI writes ideas → `validate.py` keeps only ideas whose evidence was actually collected. Results live in three tables and are shown on a new Vue Research page.

**Tech Stack:** Python 3, Playwright (sync API, Chromium), FastAPI, psycopg 3, httpx (existing `_post_openai`), yt-dlp, FFmpeg, Vue 3 + TypeScript, Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-trend-research-design.md` (including "Decisions after builder review")

## Global Constraints

- Platform: YouTube only. Regions (exact ids → locale): `kr` → `hl=ko`, `gl=KR`, browser locale `ko-KR`, query language Korean; `global` → `hl=en`, `gl=US`, locale `en-US`, English.
- Caps per run (constants in `backend/research/limits.py`): `MAX_PAGE_LOADS = 12`, `MIN_SECONDS_BETWEEN_LOADS = 2.0`, `MAX_ROUNDS = 3`, `MAX_QUERIES_FIRST_ROUND = 6`, `MAX_EXTRA_QUERIES_PER_ROUND = 4`, `CARDS_PER_PAGE = 20`, `MAX_HOOK_VIDEOS = 5`, `HOOK_SECONDS = 20`, `BROWSER_LOCK_WAIT_SEC = 600`.
- Velocity: `views / max(age_hours, 6)`.
- Ideas: target 8–12; idea kept if ≥1 evidence URL is in the run's collected set; one repair prompt if < 8 survive; ≥3 → `completed` with `stats.note = "Only N ideas had real evidence"` (only when N < 8); <3 → `failed` "Not enough evidence-backed ideas — try a broader niche".
- Idea fields: `title` (≤120), `hook` (≤200), `trend` (≤160), `whyNow` (≤300), `format` (`short`|`long`), `targetLengthSec` (int 10–1800), `score` (int 0–100), `evidenceUrls` (1–5).
- Research jobs are never retried: stale recovery / worker release mark them `failed` with "Research was interrupted — start a new run" and set the run row `failed` with the same message.
- Browser phase is system-wide exclusive via `pg_try_advisory_lock(842_001)`; wait up to `BROWSER_LOCK_WAIT_SEC` polling every 5 s, then fail "Another research run is using the browser".
- Failure copy (exact): Playwright missing → "Playwright Chromium is not installed — run: python -m playwright install chromium"; nothing parsed on every page → "YouTube page could not be read — layout may have changed"; AI not configured → reuse existing "AI is not configured".
- Hook analysis is skipped (run still succeeds, `stats.hooks = "skipped: <reason>"`) when `yt-dlp` is missing or downloads fail.
- No API key, raw HTML, or frames are persisted; temp files live in a `TemporaryDirectory`.
- AI calls go through the existing `storyboard._post_openai` + `settings.resolve_settings()` (respects `OPENAI_BASE_URL`); JSON responses validated, invalid JSON → one retry then `AIError`.

## Review Focus

- **Invented evidence** (AI cites URLs never seen) → validation drops them; test feeds an idea with one fake + one real URL and one with only fakes (Task 3 `test_validate_drops_unseen_urls`).
- **Korean number/age text** ("조회수 120만회", "1.2만", "3일 전", "스트리밍 시간: 2시간 전") mis-parsed → wrong ranking (Task 1 `test_parse_views_korean`, `test_parse_age_korean`).
- **YouTube consent wall / layout change** → empty results must fail loudly, not return zero ideas (Task 2 `test_all_pages_empty_raises_layout_error` with fixture HTML).
- **Worker restart mid-run** → run must end `failed` "Research was interrupted…", not requeue and re-hit YouTube (Task 1 `test_stale_research_job_fails_not_requeued`).
- **Two runs at once** (embedded + standalone worker) → advisory lock serialises the browser phase (Task 2 `test_browser_lock_times_out` with a short wait).

---

### Task 1: Schema, nullable job project, run/video/idea storage, parsing helpers

**Files:**
- Modify: `prisma/schema.prisma`; Create: `prisma/migrations/20261210_research/migration.sql`
- Modify: `backend/jobs.py`, `backend/job_queue.py` (null-safe project; research never retried)
- Create: `backend/research/__init__.py`, `backend/research/limits.py`, `backend/research/store.py`, `backend/research/parse.py`
- Test: `backend/tests/test_research_store.py`, `backend/tests/test_research_parse.py`, additions to `backend/tests/test_job_queue.py`

**Interfaces:**
- Produces:
  - Migration: `ALTER TABLE jobs ALTER COLUMN project_id DROP NOT NULL`; tables `research_runs(id TEXT PK, job_id TEXT NULL, niche TEXT, platform TEXT DEFAULT 'youtube', region TEXT, status TEXT DEFAULT 'queued', error TEXT NULL, queries_json TEXT DEFAULT '[]', stats_json TEXT DEFAULT '{}', created_at, updated_at)`, `research_videos(id TEXT PK, run_id FK→research_runs ON DELETE CASCADE, url TEXT, title TEXT, channel TEXT, views BIGINT NULL, age_hours DOUBLE PRECISION NULL, duration_sec INT NULL, is_short BOOLEAN DEFAULT false, thumbnail_url TEXT NULL, query TEXT, hook_json TEXT NULL, UNIQUE(run_id, url))`, `research_ideas(id TEXT PK, run_id FK CASCADE, rank INT, title, hook, trend, why_now, format, target_length_sec INT, score INT, evidence_urls_json TEXT, starred BOOLEAN DEFAULT false)`; Prisma models match.
  - `jobs.create_job(project_id: str | None, job_type, prompt="", initial_result=None)` — skips `get_project` when `None`; `_public_job` returns `projectId: None`; `_reset_project_status` no-op when `None`.
  - `job_queue`: `recover_stale_jobs` and `release_worker_jobs` mark `type = 'research'` jobs `failed` with "Research was interrupted — start a new run" (never requeue), and update the matching `research_runs` row (via `research_runs.job_id`).
  - `research/store.py`: `create_run(niche, region) -> dict`, `get_run(run_id) -> dict` (with `videos` and `ideas`), `list_runs(limit=30) -> list[dict]`, `set_run(run_id, *, status=None, error=None, queries=None, stats=None, job_id=None)`, `add_videos(run_id, videos: list[dict]) -> int` (dedupe on url), `set_hook(run_id, url, hook: dict)`, `replace_ideas(run_id, ideas: list[dict])`, `star_idea(idea_id, starred: bool)`. Public shapes camelCase.
  - `research/parse.py`: `parse_views(text: str) -> int | None`, `parse_age_hours(text: str) -> float | None`, `parse_duration(text: str) -> int | None`, `velocity(views, age_hours) -> float`.

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.parametrize("text,expected", [("1.2M views", 1_200_000), ("845K views", 845_000), ("12,345 views", 12_345),
    ("조회수 120만회", 1_200_000), ("조회수 1.2만회", 12_000), ("조회수 3.4억회", 340_000_000), ("No views", 0), ("", None)])
def test_parse_views_korean(text, expected): assert parse_views(text) == expected

@pytest.mark.parametrize("text,expected", [("3 days ago", 72), ("1 hour ago", 1), ("2 weeks ago", 336), ("Streamed 5 hours ago", 5),
    ("3일 전", 72), ("2시간 전", 2), ("스트리밍 시간: 2시간 전", 2), ("1주 전", 168), ("방금", 0.5), ("garbage", None)])
def test_parse_age_korean(text, expected): assert parse_age_hours(text) == expected

def test_parse_duration(): assert parse_duration("1:02:03") == 3723 and parse_duration("0:45") == 45 and parse_duration("SHORTS") is None
def test_velocity_floors_age(): assert velocity(600, 1) == 100 and velocity(None, 5) == 0
# DB tests (skip without TEST_DATABASE_URL):
def test_create_job_without_project(...): job = create_job(None, "research", "run_x"); assert job["projectId"] is None
def test_stale_research_job_fails_not_requeued(...): # running research job stale → status failed, error exact, run row failed
def test_add_videos_dedupes_and_get_run_returns_children(...)
```

- [ ] **Step 2: Run** `cd backend; python -m pytest tests/test_research_parse.py tests/test_research_store.py tests/test_job_queue.py -v` (with `TEST_DATABASE_URL`) → FAIL
- [ ] **Step 3: Migration + Prisma**, `pnpm db:validate`, apply to `clipcraft_test`.
- [ ] **Step 4: Implement** per Interfaces.
- [ ] **Step 5: Run** full backend suite (with and without `TEST_DATABASE_URL`) → PASS
- [ ] **Step 6: Commit** `feat(research): storage, parsing, project-less jobs`

---

### Task 2: Headless YouTube browser

**Files:**
- Create: `backend/research/browser.py`, `backend/tests/fixtures/youtube_search_en.html`, `backend/tests/fixtures/youtube_search_ko.html`, `backend/tests/fixtures/youtube_consent.html`
- Modify: `backend/requirements.txt` (`playwright`), `backend/README.md` (install command + ToS/low-volume note)
- Test: `backend/tests/test_research_browser.py`

**Interfaces:**
- Consumes: `limits`, `parse` (Task 1), `db.connect`.
- Produces:
  - `class BrowserUnavailable(Exception)`, `class LayoutChanged(Exception)`, `class BrowserBusy(Exception)` (messages = exact copy from Global Constraints).
  - `search_url(query: str, region: str) -> str` — `https://www.youtube.com/results?search_query=<urlencoded>&sp=<THIS_WEEK_BY_VIEWS>&hl=..&gl=..` with the filter token as module constant `THIS_WEEK_BY_VIEWS` (builder finds and pins it).
  - `parse_search_html(html: str, query: str) -> list[dict]` — pure; reads the page's embedded `ytInitialData` JSON (preferred over CSS selectors), returns up to `CARDS_PER_PAGE` dicts `{url, title, channel, views, ageHours, durationSec, isShort, thumbnailUrl, query}` using `parse.*`; includes Shorts shelf items with `isShort=True`; returns `[]` on consent pages.
  - `class YouTubeBrowser` (context manager): `__init__(region, max_loads=MAX_PAGE_LOADS, min_interval=MIN_SECONDS_BETWEEN_LOADS, clock=time.monotonic, sleep=time.sleep)`; `search(query) -> list[dict]` (enforces cap → raises `RuntimeError("page load cap reached")`, enforces interval via injected sleep, clicks a standard consent "Accept all"/"모두 수락" button once if present, returns `parse_search_html(page.content(), query)`); `loads_used: int`. Launch failure → `BrowserUnavailable`.
  - `browser_lock(wait_sec=BROWSER_LOCK_WAIT_SEC, poll=5.0, sleep=time.sleep)` context manager using `pg_try_advisory_lock(842001)` / `pg_advisory_unlock` on a dedicated connection → `BrowserBusy` on timeout.

- [ ] **Step 1: Capture fixtures** — save real search result pages (en + ko) and a consent page HTML with Playwright once (trim to keep `ytInitialData`), commit them as fixtures.
- [ ] **Step 2: Write failing tests**

```python
def test_parse_en_fixture_returns_cards(): cards = parse_search_html(EN, "q"); assert 5 <= len(cards) <= 20; assert all(c["url"].startswith("https://www.youtube.com/") for c in cards); assert any(c["views"] for c in cards)
def test_parse_ko_fixture_parses_korean_numbers(): assert any(c["views"] and c["ageHours"] for c in parse_search_html(KO, "q"))
def test_consent_page_parses_empty(): assert parse_search_html(CONSENT, "q") == []
def test_search_url_has_region_and_filter(): u = search_url("김치", "kr"); assert "hl=ko" in u and "gl=KR" in u and "sp=" in u
def test_browser_enforces_cap_and_interval(): # fake page object; 3 loads with cap 2 → RuntimeError; sleep called with ≥ min_interval gaps
def test_all_pages_empty_raises_layout_error(): # covered in Task 3 agent; here: helper `ensure_parsed(results_per_page)` raises LayoutChanged when every page empty
@pytest.mark.skipif(no TEST_DATABASE_URL) def test_browser_lock_times_out(): # hold lock on conn A, browser_lock(wait_sec=0.2, poll=0.05) → BrowserBusy
@pytest.mark.skipif(not playwright chromium installed or not RUN_LIVE_YOUTUBE) def test_live_search_smoke(): ...
```

- [ ] **Step 3: Run** → FAIL; **Step 4: Implement**; **Step 5: Run** → PASS (+ full suite)
- [ ] **Step 6: Commit** `feat(research): headless youtube search with caps and lock`

---

### Task 3: Agent loop, hook analysis, validation, job + API

**Files:**
- Create: `backend/research/agent.py`, `backend/research/hooks.py`, `backend/research/validate.py`, `backend/research/prompts.py`
- Modify: `backend/jobs.py` (dispatch `research`), `backend/main.py` (routes)
- Test: `backend/tests/test_research_agent.py`, `backend/tests/test_research_validate.py`, `backend/tests/test_research_api.py`

**Interfaces:**
- Consumes: Tasks 1–2; `storyboard._post_openai`, `storyboard.extract_frames`-style sampling, `settings.resolve_settings`.
- Produces:
  - `validate.clean_ideas(raw: object, collected_urls: set[str]) -> list[dict]` — schema per Global Constraints (trim/clamp lengths, drop invalid), drop unseen URLs, keep ideas with ≥1 URL, rank by score desc, cap 12.
  - `hooks.analyze_hooks(videos: list[dict], region: str, ai: Callable) -> tuple[dict[str, dict], str | None]` — returns `{url: {"hook": str, "onScreenText": [str], "pacing": str, "format": str, "captionSnippet": str | None}}` and a skip reason (`None` if ran). Uses `yt-dlp --download-sections "*0-20" -f "worst[ext=mp4]/worst"` and `--write-auto-subs --sub-langs <ko|en>,en --skip-download`; frames at 0.5/1.5/3/6/10/15 s scaled to 480 px.
  - `agent.run_research(run_id: str, *, browser_factory=YouTubeBrowser, ai=None, progress: Callable[[int, str], None]) -> None` — Plan (≤6 queries) → lock → browse → refine (≤3 rounds, ≤4 extra queries each, stop when caps hit) → `LayoutChanged` if every page empty → rank by velocity → hooks (top 5) → write ideas → `clean_ideas` → one repair prompt if < 8 → apply ≥3/<3 rule → store. Progress steps/messages: 5 "Planning searches", 10–60 "Searching YouTube (n/12)", 60–80 "Analysing hooks (n/5)", 85 "Writing ideas", 100 "Done".
  - Job type `research`: `jobs.process_job` → `_run_research(job)` (run id in `job["prompt"]`); maps exceptions to run `failed` with their message; job result `{runId, ideas: count}`.
  - Routes: `POST /api/research/runs` body `{niche: str 2..120, region: "kr"|"global"}` → creates run + job (`create_job(None, "research", run_id)`), returns `{run, job}`; `GET /api/research/runs` → recent runs (no children); `GET /api/research/runs/{id}` → run with `videos` (sorted by velocity) and `ideas` (by rank); `POST /api/research/ideas/{id}/star` body `{starred: bool}`.

- [ ] **Step 1: Write failing tests** (fake AI returning scripted JSON, fake browser returning fixture-parsed cards; no network):

```python
def test_validate_drops_unseen_urls(): # idea A [real, fake] kept with [real]; idea B [fake] dropped
def test_validate_clamps_and_schema(): # score 140→100, format "video"→dropped idea or coerced? → dropped; title >120 trimmed
def test_agent_happy_path_stores_ideas(): # 10 valid ideas → run completed, 10 ideas, stats has loads used ≤ 12
def test_agent_repairs_once_when_too_few(): # first write 5 valid → repair prompt sent once → 9 valid → completed, no note
def test_agent_completes_with_note_when_3_to_7(): # 4 valid after repair → completed, stats.note "Only 4 ideas had real evidence"
def test_agent_fails_when_under_3(): # → failed exact message
def test_agent_layout_changed(): # browser returns [] for every query → failed "YouTube page could not be read — layout may have changed"
def test_agent_respects_round_and_query_caps(): # AI keeps asking for 10 queries → ≤6 first round, ≤4 extra, ≤3 rounds, loads ≤12
def test_hooks_skipped_without_ytdlp(monkeypatch): # shutil.which → None → skip reason, run still completes
def test_api_create_validates_region_and_niche(): # "xx" region → 422; niche "a" → 422
def test_api_create_enqueues_research_job(monkeypatch): # create_job called with (None, "research", run_id)
```

- [ ] **Step 2: Run** → FAIL; **Step 3: Implement**; **Step 4: Run** full suite → PASS
- [ ] **Step 5: Live smoke (controller-run, not CI):** with gateway + Chromium installed, start a run for "Korean street food" / `kr` via the API and confirm ≥3 ideas with real YouTube URLs.
- [ ] **Step 6: Commit** `feat(research): agent loop, hook analysis and research api`

---

### Task 4: Research page

**Files:**
- Create: `src/lib/research.ts`, `src/lib/research.test.ts`, `src/components/ResearchPage.vue`, `src/research.css`
- Modify: `src/App.vue` (sidebar item "Research" opening the page like Settings), `src/main.ts` (css import if that's the pattern), `README.md`

**Interfaces:**
- Consumes: Task 3 routes; `pollJob`.
- Produces:
  - `research.ts`: types `ResearchRun`, `ResearchIdea`, `ResearchVideo`; `startResearch(niche, region)`, `fetchRuns()`, `fetchRun(id)`, `starIdea(id, starred)`; pure `formatViews(n, locale)` ("1.2M", "12만"), `formatAge(hours)` ("3d ago"), `ideaToMarkdown(idea, videos)`.
  - Page: form (niche input, region segmented control "Korea" / "Worldwide", Start research); live progress (step text + bar from job progress); results: ranked idea cards (title, hook in quotes, trend, why now, format + length, score badge, star toggle, "Copy as Markdown"), each with evidence video chips (thumbnail, title, views, age, opens YouTube in a new tab) and a collapsible "Why it works" hook breakdown when present; `stats.note` shown as an info banner; failed runs show the error; left column lists past runs (niche, region, date, status).

- [ ] **Step 1: Write failing tests** for `formatViews` (1_200_000 → "1.2M"; 1_200_000 with "ko" → "120만"), `formatAge` (2 → "2h ago", 72 → "3d ago"), `ideaToMarkdown` (contains title, hook, and every evidence URL).
- [ ] **Step 2: Run** `pnpm test` → FAIL; **Step 3: Implement helpers** → PASS
- [ ] **Step 4: Build the page + nav**; `pnpm build` → PASS; README "Research" section (Playwright install, what it does, limits, ToS note).
- [ ] **Step 5: Commit** `feat(research): research page`
