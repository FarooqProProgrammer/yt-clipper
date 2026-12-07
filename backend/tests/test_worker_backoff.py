import logging

import jobs as jobs_module
import job_queue


class FakeStop:
    """Stands in for threading.Event: records wait timeouts instead of sleeping."""

    def __init__(self):
        self.waits = []
        self.stopped = False

    def is_set(self):
        return self.stopped

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return self.stopped


def run_failing_loop(monkeypatch, failures, poll_interval=1.0):
    stop = FakeStop()
    calls = {"n": 0}

    def claim(_worker_id):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise RuntimeError("database unavailable")
        stop.stopped = True
        return None

    monkeypatch.setattr(job_queue, "recover_stale_jobs", lambda *a, **k: 0)
    monkeypatch.setattr(job_queue, "claim_next_job", claim)
    job_queue._worker_loop(stop, poll_interval, "w-test", 60)
    return stop


def test_worker_backs_off_exponentially_and_caps(monkeypatch):
    stop = run_failing_loop(monkeypatch, failures=9, poll_interval=1.0)
    assert stop.waits[:9] == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0, 60.0]


def test_worker_backoff_does_not_overflow_after_many_failures(monkeypatch):
    stop = run_failing_loop(monkeypatch, failures=2000, poll_interval=1.0)
    assert stop.waits[1999] == 60.0


def test_worker_logs_traceback_once_and_info_on_recovery(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="clipcraft.worker")
    run_failing_loop(monkeypatch, failures=5)
    tracebacks = [r for r in caplog.records if r.exc_info]
    assert len(tracebacks) == 1
    recovered = [r for r in caplog.records if r.levelno == logging.INFO and "recovered" in r.getMessage()]
    assert len(recovered) == 1


def test_worker_resets_backoff_after_recovery(monkeypatch):
    stop = FakeStop()
    script = iter([RuntimeError, RuntimeError, None, RuntimeError, "stop"])

    def claim(_worker_id):
        step = next(script)
        if step is RuntimeError:
            raise RuntimeError("database unavailable")
        if step == "stop":
            stop.stopped = True
        return None

    monkeypatch.setattr(job_queue, "recover_stale_jobs", lambda *a, **k: 0)
    monkeypatch.setattr(job_queue, "claim_next_job", claim)
    job_queue._worker_loop(stop, 1.0, "w-test", 60)
    assert stop.waits[:4] == [1.0, 2.0, 1.0, 1.0]


def test_embedded_worker_not_started_without_database_url(monkeypatch, caplog):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(jobs_module, "_worker_started", False)
    started = []
    monkeypatch.setattr(jobs_module.threading, "Thread", lambda *a, **k: started.append(1))
    caplog.set_level(logging.INFO)
    jobs_module.ensure_worker()
    assert started == []
    assert jobs_module._worker_started is False
    assert any("DATABASE_URL" in r.getMessage() for r in caplog.records)
