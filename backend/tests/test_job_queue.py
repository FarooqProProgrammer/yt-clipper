import os
import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs Postgres")

import jobs as jobs_module  # noqa: E402
from db import connect  # noqa: E402
from job_queue import claim_next_job, recover_stale_jobs  # noqa: E402
from jobs import create_job  # noqa: E402


@pytest.fixture
def project_id(monkeypatch):
    # Truncates `jobs`: TEST_DATABASE_URL must only ever point at a disposable test database.
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    pid = f"proj_test_{secrets.token_hex(6)}"
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE jobs")
            cursor.execute(
                "INSERT INTO projects (id, title, status, updated_at) VALUES (%s, 'queue test', 'processing', NOW())",
                (pid,),
            )
    yield pid
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE jobs")
            cursor.execute("DELETE FROM projects WHERE id = %s", (pid,))


def insert_job(project_id, status="queued", attempts=0, locked_age_sec=None):
    job_id = f"job_{secrets.token_hex(8)}"
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO jobs (id, project_id, type, status, attempts, locked_at, created_at, updated_at) "
                "VALUES (%s, %s, 'storyboard', %s, %s, "
                "CASE WHEN %s::int IS NULL THEN NULL ELSE NOW() - make_interval(secs => %s::int) END, "
                "clock_timestamp(), NOW())",
                (job_id, project_id, status, attempts, locked_age_sec, locked_age_sec),
            )
    return job_id


def set_job(job_id, status, attempts, locked_age_sec):
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE jobs SET status = %s, attempts = %s, locked_at = NOW() - make_interval(secs => %s::int) WHERE id = %s",
                (status, attempts, locked_age_sec, job_id),
            )


def fetch(job_id):
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM jobs WHERE id = %s", (job_id,))
            return cursor.fetchone()


def fetch_project_status(project_id):
    with connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT status FROM projects WHERE id = %s", (project_id,))
            return cursor.fetchone()["status"]


def test_claim_returns_oldest_queued_and_marks_running(project_id):
    a = insert_job(project_id)
    insert_job(project_id)
    assert claim_next_job("w1") == a
    row = fetch(a)
    assert row["status"] == "running" and row["attempts"] == 1 and row["worker_id"] == "w1"
    assert row["locked_at"] is not None


def test_claim_is_exclusive(project_id):
    insert_job(project_id)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(claim_next_job, ["w1", "w2", "w3", "w4"]))
    assert sum(r is not None for r in results) == 1


def test_claim_returns_none_when_empty(project_id):
    assert claim_next_job("w1") is None


def test_recover_stale_jobs_requeues_then_fails(project_id):
    job = insert_job(project_id, status="running", attempts=1, locked_age_sec=1000)
    assert recover_stale_jobs(900) == 1 and fetch(job)["status"] == "queued"
    set_job(job, status="running", attempts=3, locked_age_sec=1000)
    recover_stale_jobs(900)
    assert fetch(job)["status"] == "failed"
    assert fetch(job)["error"] == "Job timed out after 3 attempts"
    assert fetch_project_status(project_id) == "ready"


def test_fresh_running_job_is_not_recovered(project_id):
    insert_job(project_id, status="running", attempts=1, locked_age_sec=10)
    assert recover_stale_jobs(900) == 0


def test_running_job_without_lock_is_recovered(project_id):
    job = insert_job(project_id, status="running", attempts=0)
    assert fetch(job)["locked_at"] is None
    assert recover_stale_jobs(900) == 1
    assert fetch(job)["status"] == "queued"


def test_create_job_persists_queued_without_memory_queue(project_id):
    job = create_job(project_id, "storyboard", "x")
    assert job["status"] == "queued"
    assert not hasattr(jobs_module, "_job_queue")
