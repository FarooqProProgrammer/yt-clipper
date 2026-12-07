import math

import pytest

from storyboard import validate_storyboard


def sample():
    return {
        "summary": "A quick product introduction",
        "aspectRatio": "9:16",
        "beats": [{"id": "intro", "title": "Opening", "purpose": "Establish context",
                   "start": 0, "end": 4, "caption": "Meet the team"}],
    }


def test_valid_storyboard_clamps_end_to_duration():
    data = sample()
    data["beats"][0]["end"] = 11
    result = validate_storyboard(data, 10)
    assert result["beats"][0]["end"] == 10.0
    assert result["beats"][0]["start"] == 0.0
    assert result["aspectRatio"] == "9:16"


@pytest.mark.parametrize("change", [
    lambda d: d.update(aspectRatio="2:3"),
    lambda d: d.update(beats=[]),
    lambda d: d["beats"][0].update(start=-1),
    lambda d: d["beats"][0].update(start=10),
    lambda d: d["beats"][0].update(end=0),
    lambda d: d["beats"][0].update(end=math.inf),
    lambda d: d["beats"][0].update(start=True),
    lambda d: d["beats"][0].update(caption=None),
    lambda d: d["beats"].append(dict(d["beats"][0])),
])
def test_invalid_storyboards_are_rejected(change):
    data = sample()
    change(data)
    with pytest.raises(ValueError):
        validate_storyboard(data, 10)


def test_base_url_defaults_to_openai_and_honours_env(monkeypatch):
    import storyboard

    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert storyboard.openai_base_url() == "https://api.openai.com/v1"
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:3425/v1/")
    assert storyboard.openai_base_url() == "http://127.0.0.1:3425/v1"


def _stub_storyboard_media(monkeypatch, transcription_status):
    import json

    import storyboard

    sent = {}
    monkeypatch.setattr(storyboard, "extract_frames", lambda *_: [])
    monkeypatch.setattr(storyboard, "extract_audio", lambda *_: None)

    def fail_transcription(*_):
        raise storyboard.AIError("AI service request failed", status=transcription_status)

    def fake_post(endpoint, key, **kwargs):
        sent["endpoint"] = endpoint
        sent["text"] = kwargs["json"]["messages"][1]["content"][0]["text"]
        return {"choices": [{"message": {"content": json.dumps(sample())}}]}

    monkeypatch.setattr(storyboard, "transcribe_audio", fail_transcription)
    monkeypatch.setattr(storyboard, "_post_openai", fake_post)
    return sent


@pytest.mark.parametrize("status", [404, 405, 501])
def test_storyboard_continues_without_transcript_when_transcription_fails(monkeypatch, tmp_path, status):
    import storyboard

    sent = _stub_storyboard_media(monkeypatch, status)
    result = storyboard.create_storyboard(tmp_path / "v.mp4", tmp_path, "cut it", 10, True, "k", "m")
    assert result["aspectRatio"] == "9:16"
    assert result["warnings"] == ["no_transcript"]
    assert sent["endpoint"] == "chat/completions"
    assert sent["text"].endswith("Audio transcript (may be empty or truncated): ")


@pytest.mark.parametrize("status", [401, 429, 500, 503, None])
def test_storyboard_raises_when_transcription_fails_otherwise(monkeypatch, tmp_path, status):
    import storyboard

    sent = _stub_storyboard_media(monkeypatch, status)
    with pytest.raises(storyboard.AIError):
        storyboard.create_storyboard(tmp_path / "v.mp4", tmp_path, "cut it", 10, True, "k", "m")
    assert "endpoint" not in sent


def test_storyboard_with_transcript_has_no_warnings(monkeypatch, tmp_path):
    import storyboard

    _stub_storyboard_media(monkeypatch, 404)
    monkeypatch.setattr(storyboard, "transcribe_audio", lambda *_: "hello")
    result = storyboard.create_storyboard(tmp_path / "v.mp4", tmp_path, "cut it", 10, True, "k", "m")
    assert not result.get("warnings")


@pytest.mark.parametrize("status", [404, 429])
def test_post_openai_carries_http_status(monkeypatch, status):
    import httpx

    import storyboard

    real_client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json={}))
    monkeypatch.setattr(storyboard.httpx, "Client", lambda **kw: real_client(transport=transport))
    with pytest.raises(storyboard.AIError) as info:
        storyboard._post_openai("audio/transcriptions", "k", data={})
    assert info.value.status == status
    assert str(info.value) == "AI service request failed"


def test_post_openai_network_error_has_no_status(monkeypatch):
    import httpx

    import storyboard

    def boom(request):
        raise httpx.ConnectError("down")

    real_client = httpx.Client
    monkeypatch.setattr(storyboard.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(boom)))
    with pytest.raises(storyboard.AIError) as info:
        storyboard._post_openai("audio/transcriptions", "k", data={})
    assert info.value.status is None


def test_missing_key_returns_configuration_error(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    response = TestClient(app).post(
        "/api/storyboard", data={"prompt": "Make a short intro"},
        files={"video": ("test.mp4", b"invalid data", "video/mp4")},
    )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "ai_not_configured"
