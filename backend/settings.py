"""PostgreSQL-backed AI settings. The encryption secret lives only in the environment."""

import os
import re

import psycopg
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, Field
from psycopg.rows import dict_row

MODEL_PATTERN = re.compile(r"^[a-zA-Z0-9._:/-]{1,100}$")


class SettingsUpdate(BaseModel):
    provider: str = "openai"
    model: str = Field(min_length=1, max_length=100)
    apiKey: str | None = Field(default=None, max_length=512)


def _cipher() -> Fernet:
    secret = os.getenv("AI_CONFIG_ENCRYPTION_KEY")
    if not secret:
        raise HTTPException(503, detail={"code": "ai_settings_not_configured", "message": "AI_CONFIG_ENCRYPTION_KEY is required"})
    try:
        return Fernet(secret.encode())
    except (ValueError, TypeError) as exc:
        raise HTTPException(503, detail={"code": "ai_settings_not_configured", "message": "Invalid AI_CONFIG_ENCRYPTION_KEY"}) from exc


def _database_url() -> str | None:
    return os.getenv("DATABASE_URL")


def _load_row() -> dict | None:
    url = _database_url()
    if not url:
        return None
    try:
        with psycopg.connect(url, connect_timeout=5, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT provider, model, encrypted_api_key FROM ai_configuration WHERE id = 'default'")
                return cursor.fetchone()
    except psycopg.Error as exc:
        raise HTTPException(503, detail={"code": "ai_settings_unavailable", "message": "AI settings database unavailable"}) from exc


def resolve_settings() -> tuple[str, str, str | None]:
    """Return provider, model and plaintext key for use inside the server only."""
    row = _load_row()
    model = (row and row["model"]) or os.getenv("OPENAI_MODEL") or "gpt-4.1-mini"
    provider = (row and row["provider"]) or "openai"
    key = os.getenv("OPENAI_API_KEY")
    if row and row["encrypted_api_key"]:
        try:
            key = _cipher().decrypt(row["encrypted_api_key"].encode()).decode()
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise HTTPException(503, detail={"code": "ai_settings_unavailable", "message": "Stored AI key could not be decrypted"}) from exc
    return provider, model, key


def public_settings() -> dict:
    provider, model, key = resolve_settings()
    return {"provider": provider, "model": model, "hasApiKey": bool(key)}


def save_settings(update: SettingsUpdate) -> dict:
    if update.provider != "openai" or not MODEL_PATTERN.fullmatch(update.model):
        raise HTTPException(422, detail="Only OpenAI and a valid model identifier are supported")
    url = _database_url()
    if not url:
        raise HTTPException(503, detail={"code": "ai_settings_not_configured", "message": "DATABASE_URL is required"})
    cipher = _cipher()
    encrypted = None if update.apiKey is None else cipher.encrypt(update.apiKey.encode()).decode() if update.apiKey else None
    try:
        with psycopg.connect(url, connect_timeout=5) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO ai_configuration (id, provider, model, encrypted_api_key, created_at, updated_at) "
                    "VALUES ('default', %s, %s, %s, NOW(), NOW()) "
                    "ON CONFLICT (id) DO UPDATE SET provider = EXCLUDED.provider, model = EXCLUDED.model, "
                    "encrypted_api_key = CASE WHEN %s THEN EXCLUDED.encrypted_api_key ELSE ai_configuration.encrypted_api_key END, "
                    "updated_at = NOW()", 
                    (update.provider, update.model, encrypted, update.apiKey is not None),
                )
    except psycopg.Error as exc:
        raise HTTPException(503, detail={"code": "ai_settings_unavailable", "message": "AI settings database unavailable"}) from exc
    return public_settings()
