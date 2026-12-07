"""Project and clip persistence."""

from __future__ import annotations

import json
import secrets
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from db import connect


class TimelinePayload(BaseModel):
    segments: list[dict[str, Any]] = Field(default_factory=list)
    captions: list[dict[str, Any]] = Field(default_factory=list)
    overlays: list[dict[str, Any]] = Field(default_factory=list)
    audio: dict[str, Any] | None = None
    aspectRatio: str = "16:9"


class ProjectCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    sourceType: str = "upload"
    sourceUrl: str | None = None
    mediaPath: str | None = None
    posterPath: str | None = None
    durationSec: float = 0
    status: str = "ready"
    aspectRatio: str = "16:9"
    timeline: TimelinePayload = Field(default_factory=TimelinePayload)


class ProjectUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: str | None = None
    aspectRatio: str | None = None
    durationSec: float | None = None
    mediaPath: str | None = None
    posterPath: str | None = None
    timeline: TimelinePayload | None = None
    clips: list[dict[str, Any]] | None = None


def _public_project(row: dict, clips: list[dict] | None = None) -> dict:
    timeline = json.loads(row["timeline_json"] or "{\"segments\":[],\"captions\":[]}")
    media = row.get("media_path")
    poster = row.get("poster_path")
    return {
        "id": row["id"],
        "title": row["title"],
        "sourceType": row["source_type"],
        "sourceUrl": row.get("source_url"),
        "mediaUrl": f"/media/{media}" if media else None,
        "posterUrl": f"/media/{poster}" if poster else None,
        "durationSec": float(row["duration_sec"] or 0),
        "status": row["status"],
        "aspectRatio": row["aspect_ratio"],
        "timeline": timeline,
        "clips": clips or [],
        "createdAt": row["created_at"].isoformat() if row.get("created_at") else None,
        "updatedAt": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


def list_projects() -> list[dict]:
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM projects ORDER BY updated_at DESC")
            rows = cursor.fetchall() or []
            return [_public_project(row) for row in rows]


def get_project(project_id: str) -> dict:
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM projects WHERE id = %s", (project_id,))
            row = cursor.fetchone()
            if not row:
                raise HTTPException(404, detail="Project not found")
            cursor.execute(
                "SELECT id, title, start_sec, end_sec, caption, purpose, sort_order FROM clips WHERE project_id = %s ORDER BY sort_order ASC",
                (project_id,),
            )
            clips = [
                {
                    "id": clip["id"],
                    "title": clip["title"],
                    "start": float(clip["start_sec"]),
                    "end": float(clip["end_sec"]),
                    "caption": clip["caption"],
                    "purpose": clip["purpose"],
                    "sortOrder": clip["sort_order"],
                }
                for clip in (cursor.fetchall() or [])
            ]
            return _public_project(row, clips)


def create_project(payload: ProjectCreate) -> dict:
    project_id = f"prj_{secrets.token_urlsafe(10)}"
    timeline = payload.timeline.model_dump()
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO projects (id, title, source_type, source_url, media_path, poster_path, duration_sec, status, aspect_ratio, timeline_json, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())",
                (
                    project_id,
                    payload.title.strip(),
                    payload.sourceType,
                    payload.sourceUrl,
                    payload.mediaPath,
                    payload.posterPath,
                    payload.durationSec,
                    payload.status,
                    payload.aspectRatio,
                    json.dumps(timeline),
                ),
            )
    return get_project(project_id)


def replace_clips(cursor, project_id: str, clips: list[dict[str, Any]]) -> None:
    cursor.execute("DELETE FROM clips WHERE project_id = %s", (project_id,))
    for index, clip in enumerate(clips[:40]):
        cursor.execute(
            "INSERT INTO clips (id, project_id, title, start_sec, end_sec, caption, purpose, sort_order, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())",
            (
                clip.get("id") or f"clip_{secrets.token_urlsafe(8)}",
                project_id,
                str(clip.get("title") or f"Clip {index + 1}")[:120],
                float(clip.get("start") or 0),
                float(clip.get("end") or 0),
                str(clip.get("caption") or "")[:300],
                str(clip.get("purpose") or "")[:300],
                int(clip.get("sortOrder") or index),
            ),
        )


def update_project(project_id: str, payload: ProjectUpdate) -> dict:
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM projects WHERE id = %s", (project_id,))
            row = cursor.fetchone()
            if not row:
                raise HTTPException(404, detail="Project not found")
            title = payload.title.strip() if payload.title is not None else row["title"]
            status = payload.status or row["status"]
            aspect = payload.aspectRatio or row["aspect_ratio"]
            duration = row["duration_sec"] if payload.durationSec is None else payload.durationSec
            media_path = payload.mediaPath if payload.mediaPath is not None else row["media_path"]
            poster_path = payload.posterPath if payload.posterPath is not None else row["poster_path"]
            timeline = payload.timeline.model_dump() if payload.timeline is not None else json.loads(row["timeline_json"])
            cursor.execute(
                "UPDATE projects SET title = %s, status = %s, aspect_ratio = %s, duration_sec = %s, media_path = %s, poster_path = %s, timeline_json = %s, updated_at = NOW() WHERE id = %s",
                (title, status, aspect, duration, media_path, poster_path, json.dumps(timeline), project_id),
            )
            if payload.clips is not None:
                replace_clips(cursor, project_id, payload.clips)
    return get_project(project_id)
