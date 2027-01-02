"""A lock in Postgres, which holds between threads and processes.

A backup copies the files of each dataset's current snapshot, and a dump of the database that
points to them. Nothing may point to new files in between, or the restored database would point
to files that the backup does not have. The job runner once did one job at a time, which was
enough. Scripts have a lane of their own now (ADR-046), so a swap and a backup say so here.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

FILES = 5_151_001  # any number, as long as nothing else locks it


def before_swap(db: Session) -> None:
    """Wait for a backup that is being written, and hold off the next one until this
    transaction ends. Called right before a dataset is pointed to its new snapshot."""
    db.execute(select(func.pg_advisory_xact_lock_shared(FILES)))


def for_backup(db: Session) -> None:
    """Wait for swaps that are about to be committed, and hold off others until this
    transaction ends."""
    db.execute(select(func.pg_advisory_xact_lock(FILES)))
