import os

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient

import social
from main import app
from zernio import ZernioError

SECRET = "zk_live_private_key_123"


class FakeClient:
    def __init__(self, profiles=None, error=None):
        self.profiles = profiles if profiles is not None else []
        self.error = error
        self.calls = []

    def _maybe_fail(self):
        if self.error:
            raise self.error

    def list_profiles(self):
        self.calls.append(("list_profiles",))
        self._maybe_fail()
        return self.profiles

    def create_profile(self, name, idempotency_key=None):
        self.calls.append(("create_profile", name))
        self._maybe_fail()
        return {"id": "created", "name": name}

    def create_connection(self, platform, profile_id, redirect_url):
        self.calls.append(("create_connection", platform, profile_id, redirect_url))
        self._maybe_fail()
        return {"id": "c1", "platform": platform, "profileId": profile_id, "status": "pending",
                "authUrl": "https://auth.example/x", "options": [], "accountIds": []}

    def list_accounts(self, profile_id):
        self.calls.append(("list_accounts", profile_id))
        self._maybe_fail()
        return [{"id": "a1", "platform": "tiktok", "profileId": profile_id, "username": "u",
                 "displayName": "U", "profilePicture": None, "status": "active"}]

    def close(self):
        pass


def _encryption(monkeypatch):
    key = Fernet.generate_key()
    monkeypatch.setenv("AI_CONFIG_ENCRYPTION_KEY", key.decode())
    return Fernet(key)


def test_settings_get_never_returns_key(monkeypatch):
    fernet = _encryption(monkeypatch)
    monkeypatch.setattr(social, "_load_row", lambda: {
        "encrypted_api_key": fernet.encrypt(SECRET.encode()).decode(), "profile_id": "p1"})
    response = TestClient(app).get("/api/social/settings")
    assert response.status_code == 200
    assert response.json() == {"hasApiKey": True, "profileId": "p1"}
    assert "apiKey" not in response.json()
    assert SECRET not in response.text


def test_settings_get_uses_env_key_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ZERNIO_API_KEY", SECRET)
    response = TestClient(app).get("/api/social/settings")
    assert response.status_code == 200
    assert response.json() == {"hasApiKey": True, "profileId": None}
    assert SECRET not in response.text


def _capture_store(monkeypatch):
    stored = {}

    def store(encrypted, profile_id):
        stored["encrypted"] = encrypted
        stored["profile_id"] = profile_id

    monkeypatch.setattr(social, "_store", store)
    monkeypatch.setattr(social, "_load_row", lambda: (
        {"encrypted_api_key": stored["encrypted"], "profile_id": stored["profile_id"]} if stored else None))
    return stored


def test_put_settings_picks_default_profile(monkeypatch):
    fernet = _encryption(monkeypatch)
    stored = _capture_store(monkeypatch)
    fake = FakeClient(profiles=[{"id": "p1", "isDefault": False}, {"id": "p2", "isDefault": True}])
    seen_keys = []
    monkeypatch.setattr(social, "ZernioClient", lambda key, **_: seen_keys.append(key) or fake)
    response = TestClient(app).put("/api/social/settings", json={"apiKey": SECRET})
    assert response.status_code == 200
    assert response.json() == {"hasApiKey": True, "profileId": "p2"}
    assert SECRET not in response.text
    assert seen_keys == [SECRET]
    assert stored["profile_id"] == "p2"
    assert stored["encrypted"] != SECRET and SECRET not in stored["encrypted"]
    assert fernet.decrypt(stored["encrypted"].encode()).decode() == SECRET


def test_put_settings_falls_back_to_first_profile(monkeypatch):
    _encryption(monkeypatch)
    stored = _capture_store(monkeypatch)
    fake = FakeClient(profiles=[{"id": "p1", "isDefault": False}, {"id": "p2", "isDefault": False}])
    monkeypatch.setattr(social, "ZernioClient", lambda key, **_: fake)
    response = TestClient(app).put("/api/social/settings", json={"apiKey": SECRET})
    assert response.status_code == 200
    assert stored["profile_id"] == "p1"


def test_put_settings_creates_profile_when_none(monkeypatch):
    _encryption(monkeypatch)
    stored = _capture_store(monkeypatch)
    fake = FakeClient(profiles=[])
    monkeypatch.setattr(social, "ZernioClient", lambda key, **_: fake)
    response = TestClient(app).put("/api/social/settings", json={"apiKey": SECRET})
    assert response.status_code == 200
    assert ("create_profile", "Clipcraft") in fake.calls
    assert stored["profile_id"] == "created"
    assert response.json()["profileId"] == "created"


def test_put_settings_null_clears_key_and_profile(monkeypatch):
    _encryption(monkeypatch)
    monkeypatch.delenv("ZERNIO_API_KEY", raising=False)
    stored = _capture_store(monkeypatch)
    response = TestClient(app).put("/api/social/settings", json={"apiKey": None})
    assert response.status_code == 200
    assert stored == {"encrypted": None, "profile_id": None}
    assert response.json() == {"hasApiKey": False, "profileId": None}


def test_put_settings_bad_key_is_400(monkeypatch):
    _encryption(monkeypatch)
    stored = _capture_store(monkeypatch)
    fake = FakeClient(error=ZernioError(401, "unauthorized", "bad key"))
    monkeypatch.setattr(social, "ZernioClient", lambda key, **_: fake)
    response = TestClient(app).put("/api/social/settings", json={"apiKey": SECRET})
    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "zernio_auth", "message": "Zernio rejected the API key"}
    assert SECRET not in response.text
    assert stored == {}


def test_put_settings_without_database_is_503(monkeypatch):
    _encryption(monkeypatch)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(social, "ZernioClient", lambda key, **_: FakeClient(profiles=[{"id": "p1"}]))
    response = TestClient(app).put("/api/social/settings", json={"apiKey": SECRET})
    assert response.status_code == 503
    assert SECRET not in response.text


def test_connect_rejects_unsupported_platform():
    response = TestClient(app).post("/api/social/connections", json={"platform": "bluesky"})
    assert response.status_code == 422


def test_connect_uses_app_return_url(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(social, "resolve_client", lambda: (fake, "p9"))
    monkeypatch.setenv("CLIPCRAFT_APP_URL", "http://localhost:5173/")
    response = TestClient(app).post("/api/social/connections", json={"platform": "tiktok"})
    assert response.status_code == 200
    assert fake.calls[-1] == ("create_connection", "tiktok", "p9", "http://localhost:5173/?social=return")
    assert response.json() == {"id": "c1", "status": "pending", "authUrl": "https://auth.example/x", "options": []}


def test_accounts_requires_configuration(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ZERNIO_API_KEY", raising=False)
    response = TestClient(app).get("/api/social/accounts")
    assert response.status_code == 503
    assert response.json()["detail"] == {"code": "social_not_configured", "message": "Add a Zernio API key in Settings"}


def test_accounts_lists_public_fields(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(social, "resolve_client", lambda: (fake, "p9"))
    response = TestClient(app).get("/api/social/accounts")
    assert response.status_code == 200
    assert response.json() == [{"id": "a1", "platform": "tiktok", "username": "u", "displayName": "U",
                                "profilePicture": None, "status": "active"}]


def test_zernio_error_maps_to_502(monkeypatch):
    fake = FakeClient(error=ZernioError(422, "x", "msg"))
    monkeypatch.setattr(social, "resolve_client", lambda: (fake, "p9"))
    response = TestClient(app).get("/api/social/accounts")
    assert response.status_code == 502
    assert response.json()["detail"] == {"code": "x", "message": "msg"}


def test_resolve_client_env_key_discovers_profile(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ZERNIO_API_KEY", SECRET)
    fake = FakeClient(profiles=[{"id": "p1", "isDefault": True}])
    monkeypatch.setattr(social, "ZernioClient", lambda key, **_: fake)
    client, profile_id = social.resolve_client()
    assert client is fake and profile_id == "p1"


def test_resolve_client_raises_when_unconfigured(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ZERNIO_API_KEY", raising=False)
    try:
        social.resolve_client()
    except HTTPException as exc:
        assert exc.status_code == 503
        assert exc.detail["code"] == "social_not_configured"
    else:
        raise AssertionError("expected HTTPException")


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs Postgres")
def test_settings_round_trip_through_postgres(monkeypatch):
    # Overwrites the single social_configuration row: TEST_DATABASE_URL must be a disposable test database.
    fernet = _encryption(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    monkeypatch.delenv("ZERNIO_API_KEY", raising=False)
    monkeypatch.setattr(social, "ZernioClient", lambda key, **_: FakeClient(profiles=[{"id": "p7", "isDefault": True}]))
    client = TestClient(app)
    assert client.put("/api/social/settings", json={"apiKey": SECRET}).json() == {"hasApiKey": True, "profileId": "p7"}
    row = social._load_row()
    assert row["profile_id"] == "p7"
    assert SECRET not in row["encrypted_api_key"]
    assert fernet.decrypt(row["encrypted_api_key"].encode()).decode() == SECRET
    assert client.put("/api/social/settings", json={"apiKey": None}).json() == {"hasApiKey": False, "profileId": None}
    assert social._load_row() == {"encrypted_api_key": None, "profile_id": None}
