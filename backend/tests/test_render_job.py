from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import jobs
from main import app
from render import RenderError

PID = "proj_render"
JOB_ID = "job_render1"


def _project(media_url="/media/proj_render/source.mp4", segments=None, overlays=None):
    timeline = {
        "segments": [{"id": "a", "start": 0, "end": 4}] if segments is None else segments,
        "captions": [],
        "aspectRatio": "9:16",
    }
    if overlays is not None:
        timeline["overlays"] = overlays
    return {"id": PID, "mediaUrl": media_url, "durationSec": 10.0, "aspectRatio": "9:16", "timeline": timeline}


def _job_body(**extra):
    return {"id": JOB_ID, "projectId": PID, "type": "render", "status": "queued", "progress": 0, "prompt": "",
            "error": None, "result": None, "createdAt": None, "updatedAt": None, **extra}


def _record_set_job(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "_set_job", lambda job_id, **kwargs: calls.append((job_id, kwargs)))
    return calls


def test_render_route_rejects_project_without_media(monkeypatch):
    monkeypatch.setattr(jobs, "get_project", lambda pid: _project(media_url=None))
    monkeypatch.setattr(jobs, "create_job", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no job")))
    response = TestClient(app).post(f"/api/projects/{PID}/render")
    assert response.status_code == 422
    assert response.json()["detail"] == "Project has no media to render"


def test_render_route_rejects_empty_timeline(monkeypatch):
    monkeypatch.setattr(jobs, "get_project", lambda pid: _project(segments=[]))
    monkeypatch.setattr(jobs, "create_job", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no job")))
    response = TestClient(app).post(f"/api/projects/{PID}/render")
    assert response.status_code == 422
    assert response.json()["detail"] == "Timeline has no segments to render"


def test_render_route_enqueues_render_job(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "get_project", lambda pid: _project())
    monkeypatch.setattr(jobs, "update_project", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no status")))

    def fake_create_job(*args, **kwargs):
        calls.append(args)
        return _job_body()

    monkeypatch.setattr(jobs, "create_job", fake_create_job)
    response = TestClient(app).post(f"/api/projects/{PID}/render")
    assert response.status_code == 200
    assert calls == [(PID, "render", "")]
    assert response.json() == _job_body()


def _setup_run(monkeypatch, tmp_path, render_stub):
    media = tmp_path / PID
    media.mkdir()
    (media / "source.mp4").write_bytes(b"fake")
    monkeypatch.setattr(jobs, "MEDIA_ROOT", tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda job_id: _job_body())
    monkeypatch.setattr(jobs, "get_project", lambda pid: _project(overlays=[{"id": "img"}]))
    monkeypatch.setattr(jobs, "update_project", lambda *a, **k: None)
    monkeypatch.setattr(jobs, "probe_video", lambda path: (10.0, True))
    monkeypatch.setattr(jobs, "render_project", render_stub)
    return _record_set_job(monkeypatch)


def test_render_job_reports_overlay_warning(monkeypatch, tmp_path):
    seen = {}

    def fake_render(source, timeline, duration, has_audio, output, on_progress):
        seen.update(source=Path(source), output=Path(output), duration=duration, has_audio=has_audio)
        for value in (0.0, 0.001, 0.5, 0.501, 1.0):
            on_progress(value)
        return ["overlays_skipped"]

    calls = _setup_run(monkeypatch, tmp_path, fake_render)
    jobs.process_job(JOB_ID)

    assert seen["source"] == tmp_path / PID / "source.mp4"
    assert seen["output"] == tmp_path / PID / "renders" / f"{JOB_ID}.mp4"
    assert (seen["duration"], seen["has_audio"]) == (10.0, True)
    final_id, final = calls[-1]
    assert final_id == JOB_ID
    assert final["status"] == "completed"
    assert final["progress"] == 100
    assert final["result"] == {
        "outputUrl": f"/media/{PID}/renders/{JOB_ID}.mp4",
        "durationSec": 4.0,
        "aspectRatio": "9:16",
        "warnings": ["overlays_skipped"],
    }
    progress = [kwargs["progress"] for _, kwargs in calls[:-1]]
    assert progress[0] == 5
    assert progress[1:] == [10, 52, 95]  # one DB write per distinct integer value


def _forbid_update_project(monkeypatch):
    # Record rather than raise: process_job swallows exceptions from the status reset.
    updates = []
    monkeypatch.setattr(jobs, "update_project", lambda *a, **k: updates.append((a, k)))
    return updates


def test_render_error_marks_job_failed(monkeypatch, tmp_path):
    def failing_render(*args, **kwargs):
        raise RenderError("boom")

    calls = _setup_run(monkeypatch, tmp_path, failing_render)
    updates = _forbid_update_project(monkeypatch)
    jobs.process_job(JOB_ID)
    assert calls[-1] == (JOB_ID, {"status": "failed", "error": "boom"})
    assert updates == []


def test_unexpected_render_error_does_not_reset_project_status(monkeypatch, tmp_path):
    def crashing_render(*args, **kwargs):
        raise ValueError("kaboom")

    calls = _setup_run(monkeypatch, tmp_path, crashing_render)
    updates = _forbid_update_project(monkeypatch)
    jobs.process_job(JOB_ID)
    assert calls[-1] == (JOB_ID, {"status": "failed", "error": "Unexpected job failure: kaboom"})
    assert updates == []


@pytest.mark.parametrize("media_url", [
    "/media/../../outside.mp4",
    "/media/C:/elsewhere/x.mp4",
    "/media/D:/elsewhere/x.mp4",
])
def test_render_route_rejects_media_outside_media_root(monkeypatch, media_url):
    monkeypatch.setattr(jobs, "get_project", lambda pid: _project(media_url=media_url))
    monkeypatch.setattr(jobs, "create_job", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no job")))
    response = TestClient(app).post(f"/api/projects/{PID}/render")
    assert response.status_code == 422
    assert response.json()["detail"] == "Project media path is invalid"


def test_run_render_rejects_media_outside_media_root(monkeypatch, tmp_path):
    def must_not_render(*args, **kwargs):
        raise AssertionError("must not render")

    calls = _setup_run(monkeypatch, tmp_path, must_not_render)
    outside = tmp_path.parent / "outside.mp4"
    outside.write_bytes(b"fake")
    monkeypatch.setattr(jobs, "get_project", lambda pid: _project(media_url="/media/../outside.mp4"))
    updates = _forbid_update_project(monkeypatch)
    jobs.process_job(JOB_ID)
    assert calls[-1] == (JOB_ID, {"status": "failed", "error": "Project media path is invalid"})
    assert updates == []


def test_storyboard_rejects_media_outside_media_root(monkeypatch, tmp_path):
    outside = tmp_path.parent / "outside.mp4"
    outside.write_bytes(b"fake")
    monkeypatch.setattr(jobs, "MEDIA_ROOT", tmp_path)
    monkeypatch.setattr(jobs, "get_project", lambda pid: _project(media_url="/media/../outside.mp4"))
    with pytest.raises(jobs.MediaError, match="Project media path is invalid"):
        jobs._run_storyboard({"id": JOB_ID, "projectId": PID, "prompt": "x"})
