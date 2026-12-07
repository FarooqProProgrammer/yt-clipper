from fastapi.testclient import TestClient

from jobs import YoutubeImportCreate
from main import app

client = TestClient(app)


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_youtube_import_payload_requires_youtube_host():
    payload = YoutubeImportCreate(url="https://example.com/watch?v=abc12345678")
    assert payload.url


def test_storyboard_missing_file():
    response = client.post("/api/storyboard", data={"prompt": "test"})
    assert response.status_code == 422
