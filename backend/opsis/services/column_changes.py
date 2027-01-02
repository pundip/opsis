"""What happens to a table's columns in the source: new ones, ones that are gone, and ones that
hold another type of value. It is found out at each load and kept with the snapshots, so that it
can still be seen after the next one, with what uses a column that is gone.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.db.models import Dataset, Snapshot
from opsis.services import column_use
from opsis.storage.snapshots import BuiltSnapshot

KEY = "columnChanges"  # in Snapshot.report: {"missing": [names], "log": [newest first]}
KEPT = 10


def _of(snapshot: Snapshot | None) -> dict[str, Any]:
    found = (snapshot.report or {}).get(KEY) if snapshot is not None else None
    return found or {"missing": [], "log": []}


def carried(before: Snapshot | None) -> dict[str, Any]:
    """For a table that was made again without asking the source."""
    return _of(before)


def after(
    before: Snapshot | None,
    built: BuiltSnapshot,
    *,
    full: bool,
    on_purpose: bool = False,
    partial: bool = False,
) -> dict[str, Any]:
    """What to keep with the snapshot that follows `before`. `full`: every row was loaded, so
    the table has the columns that the source has now. `on_purpose`: somebody chose other
    columns or types, which is no news from the source. `partial`: the rows that were added
    need not have every column, so one that they lack is not gone for that."""
    known = _of(before)
    if before is None or on_purpose:
        return {"missing": [], "log": known["log"]}
    had = {c["name"].lower(): c for c in before.columns}
    have = {c["name"].lower(): c for c in built.columns}
    was_missing = {name.lower() for name in known["missing"]}
    if full:
        names = [*(c["name"] for c in before.columns), *known["missing"]]
        missing = [name for name in names if name.lower() not in have]
    elif partial:
        missing = [name for name in known["missing"] if name.lower() not in have]
    else:
        missing = list(built.missing)
    missing = list(dict.fromkeys(missing))
    still = {name.lower() for name in missing}
    change = {
        "new": [
            column["name"]
            for lower, column in have.items()
            if lower not in had or (lower in was_missing and lower not in still)
        ],
        "gone": [name for name in missing if name.lower() not in was_missing],
        "types": [
            {"name": column["name"], "from": had[lower]["type"], "to": column["type"]}
            for lower, column in have.items()
            if lower in had and had[lower]["type"] != column["type"]
        ],
    }
    log = known["log"]
    if any(change.values()):
        log = [{"at": datetime.now(UTC).isoformat(), **change}, *log][:KEPT]
    return {"missing": missing, "log": log}


def describe(
    db: Session, principal: Principal, dataset: Dataset, snapshot: Snapshot | None
) -> dict[str, Any] | None:
    """For the dataset's page: what changed, and what uses the columns that are gone."""
    found = _of(snapshot)
    if snapshot is None or not (found["missing"] or found["log"]):
        return None
    used = column_use.uses(db, principal, dataset, found["missing"])
    stored = {column["name"].lower() for column in snapshot.columns}
    return {
        "missing": [
            # A table that is added to keeps the column, with the values of older rows.
            {"column": name, "kept": name.lower() in stored, **used[name]}
            for name in found["missing"]
        ],
        "log": found["log"],
    }
