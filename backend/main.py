"""Clipcraft local API. Run with uvicorn main:app from this directory."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from jobs import (
    StoryboardJobCreate,
    YoutubeImportCreate,
    enqueue_render,
    enqueue_storyboard,
    ensure_worker,
    get_job,
    import_youtube,
    list_project_jobs,
)
from jobs import MEDIA_ROOT
from asset_catalog import (
    AssetError,
    AssetNotFound,
    AssetProviderError,
    fetch_asset,
    search_assets,
)
from projects import ProjectCreate, ProjectUpdate, create_project, get_project, list_projects, update_project
from settings import SettingsUpdate, public_settings, resolve_settings, save_settings
import social
from social import ConnectionComplete, ConnectionCreate, SocialSettingsUpdate
from storyboard import AIError, MAX_UPLOAD_BYTES, MediaError, create_storyboard, probe_video

app = FastAPI(title="Clipcraft API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in os.getenv(
        "STORYBOARD_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",") if origin.strip()],
    allow_methods=["GET", "PUT", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

ALLOWED_TYPES = {
    "video/mp4", "video/quicktime", "video/webm", "video/x-matroska",
    "video/x-msvideo", "application/octet-stream",
}

MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=str(MEDIA_ROOT)), name="media")


@app.on_event("startup")
def _startup() -> None:
    # CLIPCRAFT_EMBEDDED_WORKER=0 means jobs are processed by a separate `python worker.py`.
    if os.getenv("CLIPCRAFT_EMBEDDED_WORKER", "1") != "0":
        ensure_worker()


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/assets/search")
def api_search_assets(q: str, kind: str = "image", limit: int = 10) -> list[dict]:
    try:
        return search_assets(q, kind=kind, limit=limit)
    except AssetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AssetProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/assets/{asset_id:path}")
def api_fetch_asset(asset_id: str) -> dict:
    if asset_id.startswith("search"):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        return fetch_asset(asset_id)
    except AssetNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AssetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AssetProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/ai-settings")
def get_ai_settings() -> dict:
    return public_settings()


@app.put("/api/ai-settings")
def put_ai_settings(update: SettingsUpdate) -> dict:
    return save_settings(update)


@app.get("/api/social/settings")
def get_social_settings() -> dict:
    return social.public_settings()


@app.put("/api/social/settings")
def put_social_settings(update: SocialSettingsUpdate) -> dict:
    return social.save_settings(update)


@app.get("/api/social/accounts")
def api_social_accounts() -> list[dict]:
    return social.list_accounts()


@app.delete("/api/social/accounts/{account_id}")
def api_delete_social_account(account_id: str) -> dict:
    return social.delete_account(account_id)


@app.post("/api/social/connections")
def api_create_social_connection(payload: ConnectionCreate) -> dict:
    return social.create_connection(payload)


@app.get("/api/social/connections/{connection_id}")
def api_get_social_connection(connection_id: str) -> dict:
    return social.get_connection(connection_id)


@app.post("/api/social/connections/{connection_id}/complete")
def api_complete_social_connection(connection_id: str, payload: ConnectionComplete) -> dict:
    return social.complete_connection(connection_id, payload)


@app.get("/api/projects")
def api_list_projects() -> list[dict]:
    return list_projects()


@app.post("/api/projects")
def api_create_project(payload: ProjectCreate) -> dict:
    return create_project(payload)


@app.get("/api/projects/{project_id}")
def api_get_project(project_id: str) -> dict:
    return get_project(project_id)


@app.put("/api/projects/{project_id}")
def api_update_project(project_id: str, payload: ProjectUpdate) -> dict:
    return update_project(project_id, payload)


@app.post("/api/projects/upload")
async def api_upload_project(
    video: UploadFile = File(...),
    title: str = Form("Uploaded video"),
) -> dict:
    if video.content_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported upload type")
    project = create_project(ProjectCreate(title=title.strip() or "Uploaded video", sourceType="upload", status="processing"))
    folder = MEDIA_ROOT / project["id"]
    folder.mkdir(parents=True, exist_ok=True)
    suffix = Path(video.filename or "video.mp4").suffix or ".mp4"
    target = folder / f"source{suffix}"
    size = 0
    try:
        with target.open("wb") as handle:
            while chunk := await video.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Video exceeds 300 MB upload limit")
                handle.write(chunk)
        if not size:
            raise HTTPException(status_code=415, detail="Video is empty")
        duration, _has_audio = probe_video(target)
        relative = f"{project['id']}/{target.name}"
        return update_project(project["id"], ProjectUpdate(
            status="ready",
            mediaPath=relative,
            durationSec=duration,
            timeline={
                "segments": [{"id": "full", "start": 0, "end": duration}],
                "captions": [],
                "aspectRatio": "16:9",
            },
        ))
    except MediaError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    finally:
        await video.close()


@app.post("/api/projects/{project_id}/storyboard")
def api_enqueue_storyboard(project_id: str, payload: StoryboardJobCreate) -> dict:
    return enqueue_storyboard(project_id, payload)


@app.post("/api/projects/{project_id}/render")
def api_enqueue_render(project_id: str) -> dict:
    return enqueue_render(project_id)


@app.post("/api/projects/import-youtube")
def api_import_youtube(payload: YoutubeImportCreate) -> dict:
    return import_youtube(payload)


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict:
    return get_job(job_id)


@app.get("/api/projects/{project_id}/jobs")
def api_list_jobs(project_id: str) -> list[dict]:
    return list_project_jobs(project_id)


@app.post("/api/storyboard")
def storyboard(video: UploadFile = File(...), prompt: str = Form(...)) -> dict:
    """Sync storyboard for the editor agent when no persisted project is selected."""
    provider, model, key = resolve_settings()
    if provider != "openai":
        raise HTTPException(status_code=422, detail="Unsupported AI provider")
    if not key:
        raise HTTPException(status_code=503, detail={"code": "ai_not_configured", "message": "OPENAI_API_KEY is required"})
    if not prompt.strip() or len(prompt) > 2000:
        raise HTTPException(status_code=422, detail="Prompt must contain 1 to 2000 characters")
    if video.content_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported upload type")
    try:
        with tempfile.TemporaryDirectory(prefix="clipcraft-storyboard-") as temp:
            directory = Path(temp)
            source = directory / "source.upload"
            size = 0
            with source.open("wb") as target:
                while chunk := video.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail="Video exceeds 300 MB upload limit")
                    target.write(chunk)
            if not size:
                raise HTTPException(status_code=415, detail="Video is empty")
            duration, has_audio = probe_video(source)
            return create_storyboard(source, directory, prompt.strip(), duration, has_audio, key, model)
    except MediaError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except AIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    finally:
        video.file.close()
