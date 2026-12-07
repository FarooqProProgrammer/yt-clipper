"""Zernio social settings, connected accounts and account connections.

The Zernio API key is stored Fernet-encrypted (``settings._cipher()``) in ``social_configuration`` and falls
back to ``ZERNIO_API_KEY``. It is only ever handed to ``ZernioClient``; it never appears in a response,
log line or exception message.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, Field
from psycopg.rows import dict_row

from settings import _cipher
from zernio import ZernioClient, ZernioError

SUPPORTED_PLATFORMS = ("tiktok", "youtube", "instagram", "facebook", "linkedin", "twitter", "threads")
Platform = Literal[SUPPORTED_PLATFORMS]  # type: ignore[valid-type]
DEFAULT_APP_URL = "http://localhost:5173/"
DEFAULT_PROFILE_NAME = "Clipcraft"

NOT_CONFIGURED = {"code": "social_not_configured", "message": "Add a Zernio API key in Settings"}
UNAVAILABLE = {"code": "social_settings_unavailable", "message": "Social settings database unavailable"}
ZERNIO_AUTH = {"code": "zernio_auth", "message": "Zernio rejected the API key"}


class SocialSettingsUpdate(BaseModel):
    apiKey: str | None = Field(min_length=1, max_length=512)


class ConnectionCreate(BaseModel):
    platform: Platform


class ConnectionComplete(BaseModel):
    optionIds: list[str] = Field(max_length=100)


# -- error mapping ---------------------------------------------------------------------------------

def zernio_http_error(exc: ZernioError) -> HTTPException:
    if exc.status in (401, 403):
        return HTTPException(400, detail=dict(ZERNIO_AUTH))
    return HTTPException(502, detail={"code": exc.code, "message": exc.message})


@contextmanager
def zernio_errors() -> Iterator[None]:
    try:
        yield
    except ZernioError as exc:
        raise zernio_http_error(exc) from None


# -- storage ---------------------------------------------------------------------------------------

def _database_url() -> str | None:
    return os.getenv("DATABASE_URL")


def _load_row() -> dict | None:
    url = _database_url()
    if not url:
        return None
    try:
        with psycopg.connect(url, connect_timeout=5, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT encrypted_api_key, profile_id FROM social_configuration WHERE id = 'default'")
                return cursor.fetchone()
    except psycopg.Error as exc:
        raise HTTPException(503, detail=dict(UNAVAILABLE)) from exc


def _store(encrypted_api_key: str | None, profile_id: str | None) -> None:
    url = _database_url()
    if not url:
        raise HTTPException(503, detail={"code": "social_settings_not_configured", "message": "DATABASE_URL is required"})
    try:
        with psycopg.connect(url, connect_timeout=5) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO social_configuration (id, encrypted_api_key, profile_id, created_at, updated_at) "
                    "VALUES ('default', %s, %s, NOW(), NOW()) "
                    "ON CONFLICT (id) DO UPDATE SET encrypted_api_key = EXCLUDED.encrypted_api_key, "
                    "profile_id = EXCLUDED.profile_id, updated_at = NOW()",
                    (encrypted_api_key, profile_id),
                )
    except psycopg.Error as exc:
        raise HTTPException(503, detail=dict(UNAVAILABLE)) from exc


def _resolve_key(row: dict | None) -> str | None:
    if row and row.get("encrypted_api_key"):
        try:
            return _cipher().decrypt(row["encrypted_api_key"].encode()).decode()
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise HTTPException(503, detail={"code": "social_settings_unavailable",
                                             "message": "Stored Zernio key could not be decrypted"}) from exc
    return os.getenv("ZERNIO_API_KEY") or None


def _choose_profile(client: ZernioClient) -> str:
    """Default profile, else the first one, else a new "Clipcraft" profile."""
    profiles = client.list_profiles()
    chosen = next((p for p in profiles if p.get("isDefault")), None) or (profiles[0] if profiles else None)
    if chosen is None:
        chosen = client.create_profile(DEFAULT_PROFILE_NAME)
    return chosen["id"]


# -- public API ------------------------------------------------------------------------------------

def resolve_client() -> tuple[ZernioClient, str]:
    """Return a Zernio client and the profile id to publish under. Server-side use only."""
    row = _load_row()
    key = _resolve_key(row)
    if not key:
        raise HTTPException(503, detail=dict(NOT_CONFIGURED))
    client = ZernioClient(key)
    profile_id = row.get("profile_id") if row else None
    if not profile_id:
        try:
            profile_id = _choose_profile(client)
        except BaseException:
            client.close()
            raise
    return client, profile_id


def public_settings() -> dict:
    row = _load_row()
    key = _resolve_key(row)
    return {"hasApiKey": bool(key), "profileId": (row.get("profile_id") if row else None) or None}


def save_settings(update: SocialSettingsUpdate) -> dict:
    if update.apiKey is None:
        _store(None, None)
        return public_settings()
    api_key = update.apiKey.strip()
    if not api_key:
        raise HTTPException(422, detail="API key must not be blank")
    cipher = _cipher()
    client = ZernioClient(api_key)
    try:
        with zernio_errors():
            profile_id = _choose_profile(client)
    finally:
        client.close()
    _store(cipher.encrypt(api_key.encode()).decode(), profile_id)
    return public_settings()


def app_return_url() -> str:
    parts = urlsplit(os.getenv("CLIPCRAFT_APP_URL") or DEFAULT_APP_URL)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "social"]
    query.append(("social", "return"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(query), ""))


def _connection_state(connection: dict) -> dict:
    return {
        "id": connection.get("id"),
        "status": connection.get("status"),
        "options": connection.get("options") or [],
        "error": connection.get("error"),
        "accountIds": connection.get("accountIds") or [],
    }


@contextmanager
def _zernio() -> Iterator[tuple[ZernioClient, str]]:
    """Configured client + profile id for a route; maps ZernioError to HTTP and always closes the client."""
    with zernio_errors():
        client, profile_id = resolve_client()
        try:
            yield client, profile_id
        finally:
            client.close()


def list_accounts() -> list[dict]:
    with _zernio() as (client, profile_id):
        accounts = client.list_accounts(profile_id)
    return [{
        "id": account.get("id"),
        "platform": account.get("platform"),
        "username": account.get("username"),
        "displayName": account.get("displayName"),
        "profilePicture": account.get("profilePicture"),
        "status": account.get("status"),
    } for account in accounts]


def create_connection(payload: ConnectionCreate) -> dict:
    with _zernio() as (client, profile_id):
        connection = client.create_connection(payload.platform, profile_id, app_return_url())
    return {
        "id": connection.get("id"),
        "status": connection.get("status"),
        "authUrl": connection.get("authUrl"),
        "options": connection.get("options") or [],
    }


def get_connection(connection_id: str) -> dict:
    with _zernio() as (client, _profile_id):
        return _connection_state(client.get_connection(connection_id))


def complete_connection(connection_id: str, payload: ConnectionComplete) -> dict:
    with _zernio() as (client, _profile_id):
        return _connection_state(client.complete_connection(connection_id, payload.optionIds))


def delete_account(account_id: str) -> dict:
    with _zernio() as (client, _profile_id):
        client.delete_account(account_id)
    return {"ok": True}
