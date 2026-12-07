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
