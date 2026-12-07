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
HEARTBEAT_SEC = 60
MAX_BACKOFF_SEC = 60.0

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
                "AND attempts >= %s RETURNING project_id, type",
                (f"Job timed out after {MAX_ATTEMPTS} attempts", stale_after_sec, MAX_ATTEMPTS),
            )
            failed_rows = cursor.fetchall() or []
            # Same rule as jobs._reset_project_status: renders never set the project to "processing".
            for project_id in {row["project_id"] for row in failed_rows if row["type"] != "render"}:
                cursor.execute(
                    "UPDATE projects SET status = 'ready', updated_at = NOW() WHERE id = %s",
                    (project_id,),
                )
    return requeued + len(failed_rows)


def heartbeat(job_id: str, worker_id: str) -> bool:
    """Refresh the lock on a job this worker still owns. Returns True if refreshed."""
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE jobs SET locked_at = NOW() WHERE id = %s AND worker_id = %s AND status = 'running'",
                (job_id, worker_id),
            )
            return bool(cursor.rowcount)


def _heartbeat_loop(job_id: str, worker_id: str, stop: threading.Event, interval: float) -> None:
    while not stop.wait(interval):
        try:
            heartbeat(job_id, worker_id)
        except Exception:  # noqa: BLE001 - a missed heartbeat must never crash the worker
            log.exception("worker %s failed to heartbeat %s", worker_id, job_id)


def start_heartbeat(job_id: str, worker_id: str, interval: float = HEARTBEAT_SEC) -> tuple[threading.Event, threading.Thread]:
    """Keep `locked_at` fresh while a job runs. Set the returned event to stop."""
    stop = threading.Event()
    thread = threading.Thread(
        target=_heartbeat_loop, args=(job_id, worker_id, stop, interval),
        name=f"clipcraft-heartbeat-{job_id}", daemon=True,
    )
    thread.start()
    return stop, thread


def release_worker_jobs(worker_id: str) -> int:
    """Requeue every job this worker is running (used on shutdown/interrupt)."""
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE jobs SET status = 'queued', locked_at = NULL, worker_id = NULL, updated_at = NOW() "
                "WHERE worker_id = %s AND status = 'running'",
                (worker_id,),
            )
            return cursor.rowcount or 0


def backoff_delay(poll_interval: float, failures: int) -> float:
    """Wait after `failures` consecutive poll errors: poll_interval doubling, capped."""
    exponent = min(max(failures - 1, 0), 32)  # bounded so the float never overflows
    return min(poll_interval * (2 ** exponent), MAX_BACKOFF_SEC)


def run_worker(
    stop: threading.Event,
    poll_interval: float = 1.0,
    worker_id: str | None = None,
    heartbeat_interval: float = HEARTBEAT_SEC,
) -> None:
    """Claim and process jobs until `stop` is set. Never dies on a single error.

    On KeyboardInterrupt the jobs this worker holds are requeued, then the interrupt is re-raised.
    """
    worker_id = worker_id or default_worker_id()
    try:
        _worker_loop(stop, poll_interval, worker_id, heartbeat_interval)
    except KeyboardInterrupt:
        try:
            released = release_worker_jobs(worker_id)
            if released:
                log.info("worker %s released %d job(s) on interrupt", worker_id, released)
        except Exception:  # noqa: BLE001 - stale recovery is the fallback
            log.exception("worker %s failed to release jobs on interrupt", worker_id)
        raise


def _worker_loop(stop: threading.Event, poll_interval: float, worker_id: str, heartbeat_interval: float) -> None:
    import jobs  # local import: jobs imports this module for ensure_worker

    last_recover = float("-inf")
    failures = 0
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
            failures += 1
            if failures == 1:
                log.exception("worker %s failed to poll for jobs; backing off", worker_id)
            else:
                log.debug("worker %s poll failed again (%d in a row)", worker_id, failures)
            stop.wait(backoff_delay(poll_interval, failures))
            continue
        if failures:
            log.info("worker %s recovered after %d failed poll(s)", worker_id, failures)
            failures = 0
        if job_id:
            beat_stop, beat_thread = start_heartbeat(job_id, worker_id, heartbeat_interval)
            try:
                jobs.process_job(job_id)
            except Exception:  # noqa: BLE001 - stale recovery will handle the job
                log.exception("worker %s crashed processing %s", worker_id, job_id)
            finally:
                beat_stop.set()
                beat_thread.join(timeout=5)
        else:
            stop.wait(poll_interval)
