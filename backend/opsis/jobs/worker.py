"""Job execution shared by both runners.

JOB_RUNNER=worker: `run_forever` is the worker container's main loop.
JOB_RUNNER=inline: `InlineRunner` runs the same loop in a thread inside the api.
Either way one job runs at a time per process, through `run_one`, and the same
loop runs the scheduler (services/schedules.py) about every 30 seconds.

Python scripts (services/scripts.py) have a lane of their own beside it, in a second thread:
one may take an hour, most of it waiting for an API, and no refresh waits for that.
"""

from __future__ import annotations

import logging
import signal
import socket
import threading
import time
from collections.abc import Callable, Collection
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from opsis.db.models import Job
from opsis.errors import JobError
from opsis.jobs import queue
from opsis.settings import Settings
from opsis.storage import raw, snapshots

log = logging.getLogger("opsis.jobs")
TICK_SECONDS = 30.0
_stopping = threading.Event()

# A handler does the work and returns the job result. It must not commit its
# final writes: run_one commits them together with the job status.
Handler = Callable[[Session, Job, Settings], dict[str, Any] | None]
# Runs after that commit, for cleanup that must not affect the job outcome.
AfterCommit = Callable[[Session, Job, Settings], None]

HANDLERS: dict[str, Handler] = {}
AFTER_COMMIT: dict[str, AfterCommit] = {}
# Runs after a failed job is recorded (a transform chain carrying on without it).
AFTER_FAILURE: dict[str, AfterCommit] = {}


def register_handlers() -> None:
    """Register every job type. Imported lazily to avoid import cycles."""
    from opsis.services import (
        backups,
        demo,
        maintenance,
        refresh,
        schedules,
        scripts,
        subscriptions,
        transforms,
    )
    from opsis.services.datasets import REFRESH_JOB

    HANDLERS.setdefault(REFRESH_JOB, refresh.run_refresh)
    AFTER_COMMIT.setdefault(REFRESH_JOB, transforms.after_refresh)
    AFTER_FAILURE.setdefault(REFRESH_JOB, transforms.after_failure)
    HANDLERS.setdefault(transforms.BUILD_JOB, transforms.run_build_job)
    AFTER_COMMIT.setdefault(transforms.BUILD_JOB, transforms.after_build)
    AFTER_FAILURE.setdefault(transforms.BUILD_JOB, transforms.after_failure)
    HANDLERS.setdefault(schedules.BACKUP_JOB, backups.run_backup)
    HANDLERS.setdefault(schedules.CLEANUP_JOB, maintenance.run_cleanup)
    HANDLERS.setdefault(schedules.SNAPSHOT_JOB, subscriptions.run_snapshot)
    HANDLERS.setdefault(demo.DEMO_JOB, demo.run_demo)
    HANDLERS.setdefault(scripts.RUN_JOB, scripts.run_script)
    AFTER_COMMIT.setdefault(scripts.RUN_JOB, scripts.after_run)


def stopping() -> bool:
    """Whether this process is shutting down. A handler that waits for long asks now and then."""
    return _stopping.is_set()


def run_one(
    db: Session,
    worker_id: str,
    settings: Settings,
    *,
    only: Collection[str] | None = None,
    but: Collection[str] = (),
) -> bool:
    """Claim and run a single job. Returns False when the queue is empty."""
    job = queue.claim_next(db, worker_id, only=only, but=but)
    if job is None:
        return False
    handler = HANDLERS.get(job.type)
    if handler is None:
        queue.finish(db, job, error=f"No handler is registered for job type {job.type!r}.")
        return True
    try:
        result = handler(db, job, settings)
        queue.finish(db, job, result=result)  # one commit: handler writes + job status
    except JobError as exc:
        db.rollback()
        queue.finish(db, job, error=str(exc), result=exc.result)
        _after_failure(db, job, settings)
        return True
    except Exception as exc:  # a failing job must never stop the runner
        db.rollback()
        log.exception("Job %s (%s) failed", job.id, job.type)
        queue.finish(db, job, error=f"Unexpected error ({type(exc).__name__}): {exc}")
        _after_failure(db, job, settings)
        return True
    after = AFTER_COMMIT.get(job.type)
    if after is not None:
        try:
            after(db, job, settings)
        except Exception:
            db.rollback()
            log.exception("Cleanup after job %s (%s) failed", job.id, job.type)
    return True


def _after_failure(db: Session, job: Job, settings: Settings) -> None:
    after = AFTER_FAILURE.get(job.type)
    if after is None:
        return
    try:
        after(db, job, settings)
    except Exception:
        db.rollback()
        log.exception("Follow-up after failed job %s (%s) failed", job.id, job.type)


def _tick(session_factory: sessionmaker[Session], settings: Settings) -> None:
    from opsis.services import schedules

    try:
        with session_factory() as db:
            schedules.tick(db, settings)
    except Exception:  # a broken schedule must never stop the runner
        log.exception("Scheduler error; trying again later")


def _script_lane(
    sessions: sessionmaker[Session],
    settings: Settings,
    worker_id: str,
    stop: threading.Event,
    idle_seconds: float,
) -> None:
    from opsis.services.scripts import RUN_JOB

    while not stop.is_set():
        try:
            with sessions() as db:
                worked = run_one(db, f"{worker_id}:scripts", settings, only=(RUN_JOB,))
        except Exception:
            log.exception("Script runner error; retrying")
            worked = False
        if not worked:
            stop.wait(idle_seconds)


def _loop(settings: Settings, worker_id: str, stop: threading.Event, idle_seconds: float) -> None:
    from opsis.services import history, raw_data, schedules
    from opsis.services.scripts import RUN_JOB

    engine = create_engine(settings.sqlalchemy_url, pool_pre_ping=True)
    session_factory = sessionmaker(engine, expire_on_commit=False)
    register_handlers()
    _stopping.clear()
    scripts_lane: threading.Thread | None = None
    try:
        with session_factory() as db:
            stale = queue.fail_stale(db)
            schedules.ensure_system(db, settings)
            raw_data.forget_missing(db, settings)
            history.forget_missing(db, settings)
        if stale:
            log.warning("Marked %d interrupted job(s) as failed", stale)
        snapshots.sweep_temp(settings)
        raw.sweep_temp(settings)
        if settings.feature_scripts:
            scripts_lane = threading.Thread(
                target=_script_lane,
                args=(session_factory, settings, worker_id, stop, idle_seconds),
                name="opsis-script-runner",
                daemon=True,
            )
            scripts_lane.start()
        log.info("Job runner %s started", worker_id)
        last_tick = 0.0
        while not stop.is_set():
            if time.monotonic() - last_tick >= TICK_SECONDS:
                last_tick = time.monotonic()
                _tick(session_factory, settings)
            try:
                with session_factory() as db:
                    worked = run_one(
                        db, worker_id, settings, but=(RUN_JOB,) if scripts_lane else ()
                    )
            except Exception:  # for example the database restarting
                log.exception("Job runner error; retrying")
                worked = False
            if not worked:
                stop.wait(idle_seconds)
    finally:
        _stopping.set()
        if scripts_lane is not None:
            scripts_lane.join(timeout=8)
        engine.dispose()
        log.info("Job runner %s stopped", worker_id)


def run_forever(settings: Settings) -> None:
    """Main loop of the worker container."""
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    _loop(settings, f"worker:{socket.gethostname()}", stop, idle_seconds=2.0)


class InlineRunner:
    """Runs jobs in a background thread of the api process (JOB_RUNNER=inline)."""

    def __init__(self, settings: Settings) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=_loop,
            args=(settings, f"inline:{socket.gethostname()}", self._stop, 1.0),
            name="opsis-inline-runner",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)
