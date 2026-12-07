"""Durable Postgres-backed job queue: claiming, stale recovery, worker loop."""

from __future__ import annotations

import logging
import os
import socket
import threading
import time

from db import connect

MAX_ATTEMPTS = 3
STALE_AFTER_SEC = 900
RECOVER_INTERVAL_SEC = 60.0

log = logging.getLogger("clipcraft.worker")


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


def claim_next_job(worker_id: str) -> str | None:
    """Atomically claim the oldest queued job. Safe across concurrent workers."""
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM jobs WHERE status = 'queued' "
                "ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED"
            )
            row = cursor.fetchone()
            if not row:
                return None
            cursor.execute(
                "UPDATE jobs SET status = 'running', locked_at = NOW(), worker_id = %s, "
                "attempts = attempts + 1, updated_at = NOW() WHERE id = %s",
                (worker_id, row["id"]),
            )
            return row["id"]


def recover_stale_jobs(stale_after_sec: int = STALE_AFTER_SEC) -> int:
    """Requeue (or fail, once out of attempts) running jobs whose lock is stale.

    Running jobs with no lock (left over from the old in-memory worker) are always stale.
    """
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE jobs SET status = 'queued', locked_at = NULL, worker_id = NULL, updated_at = NOW() "
                "WHERE status = 'running' AND (locked_at IS NULL OR locked_at < NOW() - make_interval(secs => %s)) "
                "AND attempts < %s",
                (stale_after_sec, MAX_ATTEMPTS),
            )
            requeued = cursor.rowcount or 0
            cursor.execute(
                "UPDATE jobs SET status = 'failed', error = %s, locked_at = NULL, updated_at = NOW() "
                "WHERE status = 'running' AND (locked_at IS NULL OR locked_at < NOW() - make_interval(secs => %s)) "
                "AND attempts >= %s RETURNING project_id",
                (f"Job timed out after {MAX_ATTEMPTS} attempts", stale_after_sec, MAX_ATTEMPTS),
            )
            failed_rows = cursor.fetchall() or []
            for project_id in {row["project_id"] for row in failed_rows}:
                cursor.execute(
                    "UPDATE projects SET status = 'ready', updated_at = NOW() WHERE id = %s",
                    (project_id,),
                )
    return requeued + len(failed_rows)


def run_worker(stop: threading.Event, poll_interval: float = 1.0, worker_id: str | None = None) -> None:
    """Claim and process jobs until `stop` is set. Never dies on a single error."""
    import jobs  # local import: jobs imports this module for ensure_worker

    worker_id = worker_id or default_worker_id()
    last_recover = float("-inf")
    while not stop.is_set():
        try:
            now = time.monotonic()
            if now - last_recover >= RECOVER_INTERVAL_SEC:
                last_recover = now
                recovered = recover_stale_jobs()
                if recovered:
                    log.info("worker %s recovered %d stale job(s)", worker_id, recovered)
            job_id = claim_next_job(worker_id)
        except Exception:  # noqa: BLE001 - e.g. database briefly unavailable
            log.exception("worker %s failed to poll for jobs", worker_id)
            stop.wait(poll_interval)
            continue
        if job_id:
            try:
                jobs.process_job(job_id)
            except Exception:  # noqa: BLE001 - stale recovery will handle the job
                log.exception("worker %s crashed processing %s", worker_id, job_id)
        else:
            stop.wait(poll_interval)
