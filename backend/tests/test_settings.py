from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import settings
from main import app


def test_get_settings_uses_env_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "fallback-secret")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o")
    response = TestClient(app).get("/api/ai-settings")
    assert response.status_code == 200
    assert response.json() == {"provider": "openai", "model": "gpt-4o", "hasApiKey": True}
    assert "fallback-secret" not in response.text


def test_stored_key_overrides_env_and_is_not_exposed(monkeypatch):
    encryption_key = Fernet.generate_key()
    monkeypatch.setenv("AI_CONFIG_ENCRYPTION_KEY", encryption_key.decode())
    monkeypatch.setenv("OPENAI_API_KEY", "fallback-secret")
    monkeypatch.setattr(settings, "_load_row", lambda: {
        "provider": "openai", "model": "gpt-4.1-mini",
        "encrypted_api_key": Fernet(encryption_key).encrypt(b"stored-secret").decode(),
    })
    assert settings.resolve_settings() == ("openai", "gpt-4.1-mini", "stored-secret")
    assert settings.public_settings() == {"provider": "openai", "model": "gpt-4.1-mini", "hasApiKey": True}


def test_put_encrypts_secret_and_returns_redacted_settings(monkeypatch):
    encryption_key = Fernet.generate_key()
    monkeypatch.setenv("AI_CONFIG_ENCRYPTION_KEY", encryption_key.decode())
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/clipcraft")
    captured = {}

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, sql, params):
            captured["sql"] = sql
            captured["params"] = params

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def cursor(self):
            return Cursor()

    monkeypatch.setattr(settings.psycopg, "connect", lambda *args, **kwargs: Connection())
    monkeypatch.setattr(settings, "public_settings", lambda: {"provider": "openai", "model": "gpt-4o", "hasApiKey": True})
    response = TestClient(app).put("/api/ai-settings", json={
        "provider": "openai", "model": "gpt-4o", "apiKey": "private-key"
    })
    assert response.status_code == 200
    assert "private-key" not in response.text
    assert captured["params"][2] != "private-key"
    assert Fernet(encryption_key).decrypt(captured["params"][2].encode()) == b"private-key"
    assert captured["params"][3] is True
    assert "ai_configuration" in captured["sql"]
    assert "updated_at = NOW()" in captured["sql"]


def test_put_without_database_reports_configuration_error(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    response = TestClient(app).put("/api/ai-settings", json={"model": "gpt-4o"})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "ai_settings_not_configured"


def test_model_pattern_accepts_gateway_routed_names():
    from settings import MODEL_PATTERN

    assert MODEL_PATTERN.fullmatch("group/never-stuck")
    assert MODEL_PATTERN.fullmatch("gpt-4.1-mini")
    assert not MODEL_PATTERN.fullmatch("bad model")

