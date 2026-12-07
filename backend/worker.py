"""Standalone Clipcraft job worker. Run with `python worker.py` from this directory.

Use with CLIPCRAFT_EMBEDDED_WORKER=0 on the API so jobs are processed only here.
Several workers can run at once; claiming uses FOR UPDATE SKIP LOCKED.
"""

from __future__ import annotations

import logging
import threading

from job_queue import default_worker_id, recover_stale_jobs, run_worker

log = logging.getLogger("clipcraft.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    worker_id = default_worker_id()
    stop = threading.Event()
    log.info("starting worker %s", worker_id)
    recovered = recover_stale_jobs()
    if recovered:
        log.info("recovered %d stale job(s) on startup", recovered)
    try:
        run_worker(stop, worker_id=worker_id)
    except KeyboardInterrupt:
        stop.set()
        log.info("worker %s stopped", worker_id)


if __name__ == "__main__":
    main()
