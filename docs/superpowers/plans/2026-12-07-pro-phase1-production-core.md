# Clipcraft Pro — Phase 1: Production Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jobs survive restarts and can run in a separate worker process, and "Export video" produces a server-rendered MP4 (cuts, aspect crop, burned-in captions, audio volume) that matches the editor preview.

**Architecture:** Replace the in-memory `queue.Queue` in `backend/jobs.py` with a Postgres-backed queue (`SELECT … FOR UPDATE SKIP LOCKED`) plus stale-job recovery; a `worker.py` entrypoint runs the same loop out of process. A new pure module `backend/render.py` builds an FFmpeg `filter_complex` command and an ASS subtitle file from the saved timeline; a `render` job type runs it. The editor saves, enqueues a render, polls with the existing `pollJob`, and offers the MP4 for download, keeping browser export as the offline fallback.

**Tech Stack:** FastAPI, psycopg 3, PostgreSQL, Prisma migrations, FFmpeg/FFprobe, Vue 3, Vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-pro-roadmap-design.md` (Phase 1)

## Global Constraints

- Output sizes: `16:9` → 1920×1080, `9:16` → 1080×1920, `1:1` → 1080×1080, `4:5` → 1080×1350.
- Video fills the canvas and is center-cropped (same as editor `drawFrame`): `scale=W:H:force_original_aspect_ratio=increase,crop=W:H`.
- Encoding: `libx264 -preset veryfast -crf 20 -pix_fmt yuv420p`, `aac -b:a 160k`, `-movflags +faststart`, 30 fps.
- Caption font size in output = `round(caption.size * H / 720)` (matches editor). Bold, semi-transparent black box (`BorderStyle=3`, back colour `&H58000000`).
- Caption times in the timeline are already **output** time; do not remap.
- Renders live at `backend/media/<projectId>/renders/<jobId>.mp4`, served as `/media/<projectId>/renders/<jobId>.mp4`.
- `MAX_ATTEMPTS = 3`; a `running` job whose `locked_at` is older than `STALE_AFTER_SEC = 900` is stale.
- `CLIPCRAFT_EMBEDDED_WORKER` env var, default `"1"`: API starts an in-process worker; `"0"` means run `python worker.py` separately.
- Run FFmpeg with `cwd` set to the job temp dir and reference subtitles as `subtitles=captions.ass` (avoids Windows drive-letter escaping in filter strings).
- No auth yet; localhost trust boundary unchanged.

## Review Focus

- **Windows paths in FFmpeg filters:** `D:\...` inside `subtitles=` breaks the filter parser → pinned by running with `cwd` and a bare filename (Task 2 test `test_command_uses_relative_subtitles`).
- **Source without audio track:** concat with `a=1` fails → command uses `-an` and video-only concat (Task 2 `test_no_audio_drops_audio_stream`).
- **API restarts mid-job:** job stays `running` forever → stale recovery requeues or fails it (Task 1 `test_recover_stale_jobs_requeues_then_fails`).
- **Two workers grab the same job:** duplicate renders → `SKIP LOCKED` claim (Task 1 `test_claim_is_exclusive`).
- **Timeline has image overlays the server can't render yet:** silent mismatch is an anti-goal → job result carries `warnings: ["overlays_skipped"]` and the editor tells the user (Task 3 `test_render_job_reports_overlay_warning`, Task 4 UI step).

---

### Task 1: Durable Postgres job queue + standalone worker

**Files:**
- Modify: `prisma/schema.prisma` (model `Job`)
- Create: `prisma/migrations/20261208_durable_jobs/migration.sql`
- Create: `backend/job_queue.py`
- Create: `backend/worker.py`
- Modify: `backend/jobs.py` (remove `_job_queue`, `_enqueue`, `_worker_loop`; `create_job` only inserts)
- Modify: `backend/main.py:54-56` (startup respects `CLIPCRAFT_EMBEDDED_WORKER`)
- Test: `backend/tests/test_job_queue.py`

**Interfaces:**
- Produces:
  - Columns on `jobs`: `attempts INTEGER NOT NULL DEFAULT 0`, `locked_at TIMESTAMP(3) NULL`, `worker_id TEXT NULL`. Prisma: `attempts Int @default(0)`, `lockedAt DateTime? @map("locked_at")`, `workerId String? @map("worker_id")`.
  - `job_queue.MAX_ATTEMPTS = 3`, `job_queue.STALE_AFTER_SEC = 900`
  - `job_queue.claim_next_job(worker_id: str) -> str | None` — in one transaction: `SELECT id FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED`, then set `status='running', locked_at=NOW(), worker_id=%s, attempts=attempts+1`; returns job id.
  - `job_queue.recover_stale_jobs(stale_after_sec: int = STALE_AFTER_SEC) -> int` — stale running jobs with `attempts < MAX_ATTEMPTS` → `queued`; otherwise → `failed` with error `"Job timed out after 3 attempts"` and their project `status='ready'`. Returns rows changed.
  - `job_queue.run_worker(stop: threading.Event, poll_interval: float = 1.0, worker_id: str | None = None) -> None` — loop: every 60 s call `recover_stale_jobs`; `claim_next_job`; if id, call `jobs.process_job(id)`; else `stop.wait(poll_interval)`.
  - `jobs.process_job(job_id: str) -> None` (rename of `_process`; unchanged behaviour). `jobs.ensure_worker()` keeps its name but starts a thread running `run_worker`.
  - `worker.py`: `python worker.py` runs `recover_stale_jobs()` once then `run_worker(threading.Event())`, logging the worker id; Ctrl+C exits cleanly.

- [ ] **Step 1: Write failing tests** in `backend/tests/test_job_queue.py`. Mark the module `pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs Postgres")` and set `DATABASE_URL` from it in a fixture that also creates a project row and truncates `jobs` between tests.

```python
def test_claim_returns_oldest_queued_and_marks_running(project_id):
    a = insert_job(project_id); b = insert_job(project_id)
    assert claim_next_job("w1") == a
    row = fetch(a)
    assert row["status"] == "running" and row["attempts"] == 1 and row["worker_id"] == "w1"

def test_claim_is_exclusive(project_id):
    insert_job(project_id)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(claim_next_job, ["w1", "w2", "w3", "w4"]))
    assert sum(r is not None for r in results) == 1

def test_claim_returns_none_when_empty(project_id):
    assert claim_next_job("w1") is None

def test_recover_stale_jobs_requeues_then_fails(project_id):
    job = insert_job(project_id, status="running", attempts=1, locked_age_sec=1000)
    assert recover_stale_jobs(900) == 1 and fetch(job)["status"] == "queued"
    set_job(job, status="running", attempts=3, locked_age_sec=1000)
    recover_stale_jobs(900)
    assert fetch(job)["status"] == "failed"
    assert fetch(job)["error"] == "Job timed out after 3 attempts"

def test_fresh_running_job_is_not_recovered(project_id):
    insert_job(project_id, status="running", attempts=1, locked_age_sec=10)
    assert recover_stale_jobs(900) == 0

def test_create_job_persists_queued_without_memory_queue(project_id):
    job = create_job(project_id, "storyboard", "x")
    assert job["status"] == "queued"
    assert not hasattr(jobs_module, "_job_queue")
```

- [ ] **Step 2: Run to verify failure**

Run: `cd backend; $env:TEST_DATABASE_URL='postgresql://postgres:postgres@localhost:5432/clipcraft_test'; python -m pytest tests/test_job_queue.py -v`
Expected: FAIL (`ModuleNotFoundError: job_queue`)

- [ ] **Step 3: Add migration + Prisma fields**, then `pnpm db:validate` → valid.
- [ ] **Step 4: Implement `job_queue.py`, `worker.py`, refactor `jobs.py`, gate startup in `main.py`** per Interfaces. Default worker id: `f"{socket.gethostname()}-{os.getpid()}"`.
- [ ] **Step 5: Run** `python -m pytest -q` (all backend) → PASS; with `TEST_DATABASE_URL` unset the new module is skipped and the rest pass.
- [ ] **Step 6: Commit** `feat(jobs): durable postgres job queue with stale recovery and standalone worker`

---

### Task 2: FFmpeg render command + ASS captions (pure module)

**Files:**
- Create: `backend/render.py`
- Test: `backend/tests/test_render.py`

**Interfaces:**
- Produces:
  - `class RenderError(Exception)`
  - `OUTPUT_SIZES: dict[str, tuple[int, int]]` (values in Global Constraints)
  - `normalize_segments(segments: list[dict], duration: float) -> list[tuple[float, float]]` — clamp to `[0, duration]`, drop `end - start < 0.05`, keep order; raise `RenderError("Timeline has no segments to render")` if empty.
  - `ass_color(hex_color: str) -> str` — `"#RRGGBB"` → `"&H00BBGGRR"`; invalid → `"&H00FFFFFF"`.
  - `ass_time(seconds: float) -> str` — `H:MM:SS.cc`.
  - `build_ass(captions: list[dict], width: int, height: int) -> str` — `PlayResX/PlayResY` = output size; one style per caption via inline overrides: `\an2` for `bottom` (MarginV = `round(height*0.12)`), `\an5` for `center`; `\c` from `ass_color`; `\fs` = `round(size*height/720)`; text escaped: `\` → `\\`, `{`/`}` → `\{`/`\}`, newlines → `\N`. Skips captions with empty text or `end <= start`.
  - `build_render_command(source: Path, timeline: dict, duration: float, has_audio: bool, output_name: str, subtitles_name: str | None) -> list[str]` — inputs `-i <source>`; per segment `[0:v]trim=start=S:end=E,setpts=PTS-STARTPTS[vN]` and (if audio kept) `[0:a]atrim=…,asetpts=PTS-STARTPTS[aN]`; `concat=n=K:v=1:a=1|0`; then `scale…,crop…,fps=30` and `subtitles=<subtitles_name>` when given; audio `volume=V` where `V = timeline.audio.volume/100` (default 1.0). Audio is dropped (`-an`) when `has_audio` is false or `timeline.audio.muted` is true. Ends with encoding flags from Global Constraints, `-progress pipe:1 -nostats -y <output_name>`.
  - `render_project(source: Path, timeline: dict, duration: float, has_audio: bool, output: Path, on_progress: Callable[[float], None]) -> list[str]` — creates temp dir, writes `captions.ass` if any captions, runs the command with `cwd=temp`, output to temp then moves to `output`; parses `out_time_ms=` lines to call `on_progress(fraction)` with fraction of total output duration; raises `RenderError` with last 500 chars of stderr on non-zero exit. Returns warnings: `["overlays_skipped"]` if `timeline.get("overlays")` is non-empty, else `[]`.

- [ ] **Step 1: Write failing tests** (pure, no FFmpeg needed except the last, which is skipped when `shutil.which("ffmpeg")` is None):

```python
def test_normalize_segments_clamps_and_drops():
    assert normalize_segments([{"start": -1, "end": 2}, {"start": 5, "end": 5.01}, {"start": 8, "end": 99}], 10) == [(0, 2), (8, 10)]

def test_normalize_segments_empty_raises():
    with pytest.raises(RenderError): normalize_segments([], 10)

def test_ass_color_and_time():
    assert ass_color("#ff8000") == "&H000080FF"
    assert ass_color("red") == "&H00FFFFFF"
    assert ass_time(3661.5) == "1:01:01.50"

def test_build_ass_positions_size_and_escaping():
    text = build_ass([{"text": "Hi {x}\nthere", "start": 1, "end": 2.5, "color": "#ffffff", "size": 44, "position": "center"}], 1080, 1920)
    assert "PlayResX: 1080" in text and "PlayResY: 1920" in text
    assert "0:00:01.00,0:00:02.50" in text
    assert "\\an5" in text and "\\fs117" in text
    assert "Hi \\{x\\}\\Nthere" in text

def test_command_has_trim_concat_crop_for_each_segment():
    cmd = build_render_command(Path("src.mp4"), {"segments": [{"start": 0, "end": 2}, {"start": 4, "end": 6}], "aspectRatio": "9:16"}, 10, True, "out.mp4", None)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.count("trim=start=") == 2 and "concat=n=2:v=1:a=1" in graph
    assert "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920" in graph
    assert cmd[-1] == "out.mp4"

def test_command_uses_relative_subtitles():
    cmd = build_render_command(Path("D:/m/src.mp4"), {"segments": [{"start": 0, "end": 2}]}, 10, True, "out.mp4", "captions.ass")
    assert "subtitles=captions.ass" in cmd[cmd.index("-filter_complex") + 1]

def test_no_audio_drops_audio_stream():
    cmd = build_render_command(Path("s.mp4"), {"segments": [{"start": 0, "end": 2}]}, 10, False, "o.mp4", None)
    assert "-an" in cmd and "atrim" not in " ".join(cmd)

def test_muted_drops_audio_and_volume_scales():
    muted = build_render_command(Path("s.mp4"), {"segments": [{"start": 0, "end": 2}], "audio": {"muted": True}}, 10, True, "o.mp4", None)
    assert "-an" in muted
    half = build_render_command(Path("s.mp4"), {"segments": [{"start": 0, "end": 2}], "audio": {"volume": 50}}, 10, True, "o.mp4", None)
    assert "volume=0.5" in half[half.index("-filter_complex") + 1]

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_render_project_produces_mp4(tmp_path):
    # generate 4s testsrc+sine with ffmpeg, render two 1s segments at 1:1 with one caption
    # assert output exists, probe_video(output)[0] ≈ 2.0 (±0.15), and progress callback reached ≥ 0.9
```

- [ ] **Step 2: Run** `python -m pytest tests/test_render.py -v` → FAIL (`ModuleNotFoundError: render`)
- [ ] **Step 3: Implement `backend/render.py`** per Interfaces.
- [ ] **Step 4: Run** `python -m pytest tests/test_render.py -v` → PASS
- [ ] **Step 5: Commit** `feat(render): ffmpeg timeline renderer with ASS captions`

---

### Task 3: Render job type + API

**Files:**
- Modify: `backend/jobs.py` (add `enqueue_render`, `_run_render`, dispatch in `process_job`)
- Modify: `backend/main.py` (route)
- Modify: `backend/README.md` (worker + render docs)
- Test: `backend/tests/test_render_job.py`

**Interfaces:**
- Consumes: `render.render_project`, `render.RenderError`, `job_queue` (Task 1), `probe_video`.
- Produces:
  - `POST /api/projects/{project_id}/render` → `202`-style body = public job (`type: "render"`). `422 "Project has no media to render"` when `mediaUrl` missing; `422 "Timeline has no segments to render"` when segments empty.
  - `jobs.enqueue_render(project_id: str) -> dict` — does **not** set project status to `processing` (editing stays possible during export).
  - `_run_render(job)`: progress 5 → `render_project` mapped into 10–95 → completed with `result = {"outputUrl": "/media/<pid>/renders/<jobId>.mp4", "durationSec": float, "aspectRatio": str, "warnings": list[str]}`. `RenderError` is caught by `process_job` like `MediaError` (add to the except tuple) and becomes `status="failed"`.

- [ ] **Step 1: Write failing tests** using `TestClient` and monkeypatching `jobs.get_project`, `jobs.create_job`, `jobs._set_job`, `jobs.render_project`, `jobs.probe_video` (no DB/FFmpeg):

```python
def test_render_route_rejects_project_without_media(monkeypatch): ...  # 422, detail "Project has no media to render"
def test_render_route_rejects_empty_timeline(monkeypatch): ...        # 422, detail "Timeline has no segments to render"
def test_render_route_enqueues_render_job(monkeypatch): ...           # create_job called with (pid, "render", ""), returns job json
def test_render_job_reports_overlay_warning(monkeypatch, tmp_path):
    # render_project stub returns ["overlays_skipped"]; MEDIA_ROOT -> tmp_path
    # assert final _set_job call: status="completed", result["warnings"] == ["overlays_skipped"],
    # result["outputUrl"] == f"/media/{pid}/renders/{job_id}.mp4"
def test_render_error_marks_job_failed(monkeypatch): ...              # stub raises RenderError("boom") → _set_job(status="failed", error="boom")
```

- [ ] **Step 2: Run** `python -m pytest tests/test_render_job.py -v` → FAIL
- [ ] **Step 3: Implement** per Interfaces; document `python worker.py`, `CLIPCRAFT_EMBEDDED_WORKER`, and render output location in `backend/README.md`.
- [ ] **Step 4: Run** `python -m pytest -q` → PASS
- [ ] **Step 5: Commit** `feat(api): server-side render jobs`

---

### Task 4: Editor export via server render

**Files:**
- Modify: `src/lib/api.ts` (add `startRender`)
- Modify: `src/lib/api.test.ts`
- Modify: `src/components/VideoEditor.vue` (`exportVideo` at ~line 452 and the export dialog at ~line 549)
- Modify: `README.md` ("Export" bullet in *Editor and AI agent*)

**Interfaces:**
- Consumes: `POST /api/projects/{id}/render` (Task 3), `pollJob` (`src/lib/jobPoller.ts`), `saveCurrentProject` (`VideoEditor.vue:171`).
- Produces:
  - `startRender(projectId: string): Promise<ServerJob>` — throws `Error(detail)` when `detail` is a string, else `Error('render_enqueue_failed')`.
  - Editor behaviour: when `projectId` is set, "Export video" → `await saveCurrentProject()` → `startRender` → dialog shows server progress ("Rendering on server — you can keep editing or close this dialog") with `job.progress`; on `completed` shows a **Download MP4** link (`result.outputUrl`, `download` attribute) and, if `warnings` includes `overlays_skipped`, the notice "Image overlays aren't in server exports yet — use Browser export to include them." On `failed` shows `job.error` plus a **Try browser export** button that calls the existing browser export (rename current function to `exportInBrowser`). When `projectId` is unset or `startRender` rejects because the API is offline, fall back to `exportInBrowser` directly.

- [ ] **Step 1: Write failing tests** in `src/lib/api.test.ts` using `vi.stubGlobal('fetch', vi.fn(...))`:

```ts
it('startRender posts to the project render endpoint', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: 'job_1', status: 'queued', progress: 0 }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(startRender('prj_1')).resolves.toMatchObject({ id: 'job_1' })
  expect(fetchMock).toHaveBeenCalledWith('/api/projects/prj_1/render', expect.objectContaining({ method: 'POST' }))
})

it('startRender surfaces server detail messages', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'Project has no media to render' }), { status: 422 })))
  await expect(startRender('prj_1')).rejects.toThrow('Project has no media to render')
})
```

- [ ] **Step 2: Run** `pnpm test` → FAIL (`startRender` not exported)
- [ ] **Step 3: Implement `startRender`** → `pnpm test` PASS
- [ ] **Step 4: Wire `VideoEditor.vue`** per Interfaces; stop the poller in `onBeforeUnmount`.
- [ ] **Step 5: Verify** `pnpm test`, `pnpm build` → PASS. Manual: with API + worker running, upload a clip, cut two segments, add a caption, set 9:16, export → downloaded MP4 is 1080×1920 with the caption visible at the right time; stop the API mid-render, restart → job resumes or fails cleanly within 15 min (no endless spinner).
- [ ] **Step 6: Commit** `feat(editor): export through server render with browser fallback`
