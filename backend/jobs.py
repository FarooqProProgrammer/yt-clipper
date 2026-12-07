"""Background jobs for storyboard generation, YouTube import, and MP4 rendering."""

from __future__ import annotations

import json
import logging
import math
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel, Field

from db import connect
from job_queue import run_worker
from projects import ProjectCreate, ProjectUpdate, create_project, get_project, replace_clips, update_project
from render import DEFAULT_ASPECT, RenderError, normalize_segments, render_project
from settings import resolve_settings
from storyboard import AIError, MediaError, create_storyboard, probe_video

MEDIA_ROOT = Path(__file__).resolve().parent / "media"
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

_worker_started = False
_worker_lock = threading.Lock()
log = logging.getLogger("clipcraft.worker")


class StoryboardJobCreate(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)


class YoutubeImportCreate(BaseModel):
    url: str = Field(min_length=8, max_length=500)
    title: str | None = Field(default=None, max_length=200)
    prompt: str = Field(default="Create a concise highlight storyboard", max_length=2000)
    autoStoryboard: bool = True


def _public_job(row: dict) -> dict:
    return {
        "id": row["id"],
        "projectId": row["project_id"],
        "type": row["type"],
        "status": row["status"],
        "progress": int(row["progress"] or 0),
        "prompt": row.get("prompt") or "",
        "error": row.get("error"),
        "result": json.loads(row["result_json"]) if row.get("result_json") else None,
        "createdAt": row["created_at"].isoformat() if row.get("created_at") else None,
        "updatedAt": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


def get_job(job_id: str) -> dict:
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM jobs WHERE id = %s", (job_id,))
            row = cursor.fetchone()
            if not row:
                raise HTTPException(404, detail="Job not found")
            return _public_job(row)


def list_project_jobs(project_id: str) -> list[dict]:
    get_project(project_id)
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM jobs WHERE project_id = %s ORDER BY created_at DESC", (project_id,))
            return [_public_job(row) for row in (cursor.fetchall() or [])]


def _set_job(job_id: str, *, status: str | None = None, progress: int | None = None, error: str | None = None, result: dict | None = None) -> None:
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM jobs WHERE id = %s", (job_id,))
            row = cursor.fetchone()
            if not row:
                return
            cursor.execute(
                "UPDATE jobs SET status = %s, progress = %s, error = %s, result_json = %s, updated_at = NOW() WHERE id = %s",
                (
                    status if status is not None else row["status"],
                    progress if progress is not None else row["progress"],
                    error if error is not None else row.get("error"),
                    json.dumps(result) if result is not None else row.get("result_json"),
                    job_id,
                ),
            )


def create_job(project_id: str, job_type: str, prompt: str = "", initial_result: dict | None = None) -> dict:
    get_project(project_id)
    job_id = f"job_{secrets.token_urlsafe(10)}"
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO jobs (id, project_id, type, status, progress, prompt, result_json, created_at, updated_at) "
                "VALUES (%s, %s, %s, 'queued', 0, %s, %s, NOW(), NOW())",
                (job_id, project_id, job_type, prompt, json.dumps(initial_result) if initial_result else None),
            )
    return get_job(job_id)


def enqueue_storyboard(project_id: str, payload: StoryboardJobCreate) -> dict:
    project = get_project(project_id)
    if not project.get("mediaUrl"):
        raise HTTPException(422, detail="Project has no media to analyze")
    update_project(project_id, ProjectUpdate(status="processing"))
    return create_job(project_id, "storyboard", payload.prompt.strip())


def _project_media_file(project: dict) -> Path:
    """Resolve the project's media under MEDIA_ROOT; reject traversal and absolute paths (mediaPath is client-settable)."""
    name = (project.get("mediaUrl") or "").replace("/media/", "", 1)
    root = MEDIA_ROOT.resolve()
    path = (root / name).resolve()
    if not name or path == root or not path.is_relative_to(root):
        raise MediaError("Project media path is invalid")
    return path


def _render_duration_limit(project: dict) -> float:
    duration = float(project.get("durationSec") or 0)
    return duration if duration > 0 else math.inf


def enqueue_render(project_id: str) -> dict:
    """Queue an MP4 export. Leaves project status alone so editing stays possible during export."""
    project = get_project(project_id)
    if not project.get("mediaUrl"):
        raise HTTPException(422, detail="Project has no media to render")
    try:
        _project_media_file(project)
    except MediaError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    timeline = project.get("timeline") or {}
    try:
        normalize_segments(timeline.get("segments") or [], _render_duration_limit(project))
    except RenderError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    return create_job(project_id, "render", "")


def import_youtube(payload: YoutubeImportCreate) -> dict:
    url = payload.url.strip()
    if "youtube.com" not in url and "youtu.be" not in url:
        raise HTTPException(422, detail="Enter a valid YouTube URL")
    title = (payload.title or "YouTube import").strip() or "YouTube import"
    project = create_project(ProjectCreate(
        title=title,
        sourceType="youtube",
        sourceUrl=url,
        status="processing",
    ))
    initial = {"autoStoryboard": True, "prompt": payload.prompt.strip()} if payload.autoStoryboard else {"autoStoryboard": False}
    job = create_job(project["id"], "youtube_import", payload.prompt.strip(), initial_result=initial)
    return {"project": get_project(project["id"]), "job": get_job(job["id"])}


def _run_storyboard(job: dict) -> None:
    project = get_project(job["projectId"])
    source = _project_media_file(project)
    if not source.is_file():
        raise MediaError("Project media file is missing")
    _set_job(job["id"], status="running", progress=10)
    provider, model, key = resolve_settings()
    if provider != "openai" or not key:
        raise AIError("AI is not configured")
    duration, has_audio = probe_video(source)
    _set_job(job["id"], progress=35)
    with tempfile.TemporaryDirectory(prefix="clipcraft-job-") as temp:
        storyboard = create_storyboard(source, Path(temp), job["prompt"], duration, has_audio, key, model)
    _set_job(job["id"], progress=80)
    clips = [
        {
            "id": beat["id"],
            "title": beat["title"],
            "start": beat["start"],
            "end": beat["end"],
            "caption": beat.get("caption") or "",
            "purpose": beat.get("purpose") or "",
            "sortOrder": index,
        }
        for index, beat in enumerate(storyboard["beats"])
    ]
    segments = [{"id": beat["id"], "start": beat["start"], "end": beat["end"]} for beat in storyboard["beats"]]
    captions = []
    offset = 0.0
    for beat in storyboard["beats"]:
        length = beat["end"] - beat["start"]
        if beat.get("caption"):
            captions.append({
                "id": f"cap_{beat['id']}",
                "text": beat["caption"],
                "start": offset,
                "end": offset + length,
                "color": "#ffffff",
                "size": 44,
                "position": "bottom",
            })
        offset += length
    update_project(job["projectId"], ProjectUpdate(
        status="ready",
        aspectRatio=storyboard["aspectRatio"],
        durationSec=duration,
        timeline={"segments": segments, "captions": captions, "aspectRatio": storyboard["aspectRatio"]},
        clips=clips,
    ))
    _set_job(job["id"], status="completed", progress=100, result=storyboard, error=None)


def _run_youtube_import(job: dict) -> None:
    project = get_project(job["projectId"])
    url = project.get("sourceUrl")
    if not url:
        raise MediaError("Missing YouTube URL")
    if shutil.which("yt-dlp") is None:
        raise MediaError("yt-dlp is not installed on the server PATH")
    _set_job(job["id"], status="running", progress=5)
    target_dir = MEDIA_ROOT / project["id"]
    target_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(target_dir / "source.%(ext)s")
    command = [
        "yt-dlp",
        "-f", "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
        "--merge-output-format", "mp4",
        "-o", output_template,
        "--no-playlist",
        url,
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=900, check=False)
    if result.returncode:
        raise MediaError((result.stderr or result.stdout or "yt-dlp failed")[-500:])
    files = sorted(target_dir.glob("source.*"))
    if not files:
        raise MediaError("Download finished without a media file")
    source = files[0]
    relative = f"{project['id']}/{source.name}"
    duration, _has_audio = probe_video(source)
    _set_job(job["id"], progress=70)
    update_project(job["projectId"], ProjectUpdate(
        status="ready",
        mediaPath=relative,
        durationSec=duration,
        timeline={
            "segments": [{"id": "full", "start": 0, "end": duration}],
            "captions": [],
            "aspectRatio": project.get("aspectRatio") or "16:9",
        },
    ))
    follow = job.get("result") or {}
    auto = isinstance(follow, dict) and bool(follow.get("autoStoryboard"))
    follow_prompt = str(follow.get("prompt") or job.get("prompt") or "Create a concise highlight storyboard") if isinstance(follow, dict) else job.get("prompt")
    _set_job(job["id"], status="completed", progress=100, result={"mediaPath": relative, "durationSec": duration}, error=None)
    if auto:
        create_job(job["projectId"], "storyboard", str(follow_prompt or "Create a concise highlight storyboard"))


def _run_render(job: dict) -> None:
    project = get_project(job["projectId"])
    source = _project_media_file(project)
    if not source.is_file():
        raise MediaError("Project media file is missing")
    _set_job(job["id"], status="running", progress=5)
    duration, has_audio = probe_video(source)
    timeline = project.get("timeline") or {}
    aspect_ratio = timeline.get("aspectRatio") or project.get("aspectRatio") or DEFAULT_ASPECT
    timeline = {**timeline, "aspectRatio": aspect_ratio}
    output_duration = sum(end - start for start, end in normalize_segments(timeline.get("segments") or [], duration))
    output = MEDIA_ROOT / project["id"] / "renders" / f"{job['id']}.mp4"
    last_progress = [None]

    def on_progress(fraction: float) -> None:
        value = int(10 + 85 * min(1.0, max(0.0, fraction)))
        if value != last_progress[0]:  # FFmpeg reports many times a second; write only on change
            last_progress[0] = value
            _set_job(job["id"], progress=value)

    warnings = render_project(source, timeline, duration, has_audio, output, on_progress)
    _set_job(job["id"], status="completed", progress=100, error=None, result={
        "outputUrl": f"/media/{project['id']}/renders/{job['id']}.mp4",
        "durationSec": round(output_duration, 3),
        "aspectRatio": aspect_ratio,
        "warnings": list(warnings),
    })


def process_job(job_id: str) -> None:
    job = get_job(job_id)
    try:
        if job["type"] == "storyboard":
            _run_storyboard(job)
        elif job["type"] == "youtube_import":
            _run_youtube_import(job)
        elif job["type"] == "render":
            _run_render(job)
        else:
            _set_job(job_id, status="failed", error=f"Unknown job type: {job['type']}")
    except (AIError, MediaError, RenderError, HTTPException) as exc:
        message = str(exc.detail if isinstance(exc, HTTPException) else exc)
        if isinstance(exc, HTTPException) and isinstance(exc.detail, dict):
            message = str(exc.detail.get("message") or exc.detail)
        _set_job(job_id, status="failed", error=message[:800])
        _reset_project_status(job)
    except Exception as exc:  # noqa: BLE001 - worker must never die on one job
        _set_job(job_id, status="failed", error=f"Unexpected job failure: {exc}"[:800])
        _reset_project_status(job)


def _reset_project_status(job: dict) -> None:
    # Renders never set the project to "processing"; resetting here could clobber a running storyboard.
    if job["type"] == "render":
        return
    try:
        update_project(job["projectId"], ProjectUpdate(status="ready"))
    except Exception:
        pass


def ensure_worker() -> None:
    """Start the in-process worker thread (polls the durable Postgres queue)."""
    global _worker_started
    with _worker_lock:
        if _worker_started:
            return
        if not os.getenv("DATABASE_URL"):
            log.info("DATABASE_URL is not set; the embedded job worker was not started")
            return
        thread = threading.Thread(target=run_worker, args=(threading.Event(),), name="clipcraft-jobs", daemon=True)
        thread.start()
        _worker_started = True
