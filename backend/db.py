"""Shared PostgreSQL helpers."""

from __future__ import annotations

import os

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise HTTPException(503, detail={"code": "database_not_configured", "message": "DATABASE_URL is required"})
    return url


def connect():
    try:
        return psycopg.connect(database_url(), connect_timeout=5, row_factory=dict_row)
    except psycopg.Error as exc:
        raise HTTPException(503, detail={"code": "database_unavailable", "message": "Database unavailable"}) from exc
