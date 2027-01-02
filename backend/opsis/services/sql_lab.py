"""SQL Lab (BUILD_BRIEF_V2 4.3, ADR-040): read-only SQL over the datasets and
transforms a person may use, run as them.

The same gates as a transform's steps (ADR-032): one SELECT that names only datasets
and transforms the person may use (gate 1), rewritten onto their inputs (gate 2),
read again by DuckDB's parser (gate 3) and run on a locked connection (gate 4). Each
input is read through the person's row-level security (R5), in a table made before
their SQL runs, so their SQL never sees a row the rules hide. At most
SQL_LAB_MAX_ROWS rows come back. Every run is kept in the person's history.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.db.models import Dataset, Snapshot, SqlLabQuery
from opsis.errors import ApiError
from opsis.services import transforms
from opsis.settings import Settings
from opsis.transforms import compile, definition, gates
from opsis.transforms.gates import Refused
from opsis.transforms.run import RunFailed, StepError, diagnose

HISTORY_KEPT = 200
HISTORY_LISTED = 100


def run(
    db: Session,
    settings: Settings,
    runtime: Any,
    principal: Principal,
    sql: str,
    *,
    limit: int | None = None,
    preview_as: Mapping[str, Any] | None = None,
    keep: bool = True,
) -> dict[str, Any]:
    """Run a read-only query as the person; keep it in their history (`keep`)."""
    from opsis.services import query as queries  # avoids an import cycle

    cap = settings.sql_lab_max_rows
    rows = max(1, min(int(limit or cap), cap))
    try:
        checked = gates.check(sql, usable=transforms.usable_names(db, principal))
    except Refused as exc:
        result: dict[str, Any] = {"error": StepError("gate", exc.message).as_dict()}
        _keep(db, principal, sql, result, keep)
        return result
    workspace = queries.load_workspace(db, settings)
    user = queries.user_context(principal, preview_as, db=db)
    kept = transforms.pinned_kept(db, settings, checked.inputs)
    person = transforms.person_inputs(workspace, user, checked.inputs, kept)
    db.rollback()  # no transaction open while the query runs
    try:
        query, used = compile.chain([checked], person.inputs)
    except Refused as exc:
        result = {"error": StepError("gate", exc.message).as_dict()}
        _keep(db, principal, sql, result, keep)
        return result

    def locate(session: Any, error: StepError) -> dict[str, Any] | None:
        if not error.data_free:
            return None
        try:
            found = diagnose(session, [(0, sql, checked)], person.inputs)
        except RunFailed:
            return None
        return found[1].as_dict() if found else None

    result = transforms.run_as_person(
        settings, runtime, query, used, limit=rows, count=False, locate=locate
    )
    result["rlsApplied"] = bool(person.limited)
    result["rlsBypassed"] = person.bypassed
    result["limit"] = rows
    _keep(db, principal, sql, result, keep)
    return result


def _keep(
    db: Session, principal: Principal, sql: str, result: Mapping[str, Any], keep: bool
) -> None:
    if not keep:
        return
    error = result.get("error")
    db.add(
        SqlLabQuery(
            user_id=principal.user_id,
            sql=sql[: gates.MAX_LENGTH],
            row_count=None if error else len(result.get("rows") or []),
            elapsed_ms=result.get("elapsedMs"),
            error=str(error.get("message"))[:2000] if isinstance(error, dict) else None,
        )
    )
    db.flush()
    # Each person's history is kept to its newest entries.
    old = db.scalars(
        select(SqlLabQuery.id)
        .where(SqlLabQuery.user_id == principal.user_id)
        .order_by(SqlLabQuery.ran_at.desc())
        .offset(HISTORY_KEPT)
    ).all()
    if old:
        db.execute(delete(SqlLabQuery).where(SqlLabQuery.id.in_(list(old))))
    db.commit()


def history(db: Session, principal: Principal) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(SqlLabQuery)
        .where(SqlLabQuery.user_id == principal.user_id)
        .order_by(SqlLabQuery.ran_at.desc())
        .limit(HISTORY_LISTED)
    ).all()
    return [
        {
            "id": str(row.id),
            "sql": row.sql,
            "rowCount": row.row_count,
            "elapsedMs": row.elapsed_ms,
            "error": row.error,
            "ranAt": row.ran_at.isoformat(),
        }
        for row in rows
    ]


def forget(db: Session, principal: Principal, entry_id: uuid.UUID | None) -> None:
    """Remove one entry of the person's history, or all of it."""
    query = delete(SqlLabQuery).where(SqlLabQuery.user_id == principal.user_id)
    if entry_id is not None:
        query = query.where(SqlLabQuery.id == entry_id)
    db.execute(query)
    db.commit()


def schema(db: Session, principal: Principal) -> list[dict[str, Any]]:
    """The datasets and transforms the person may read in SQL, with their columns
    (for the editor's autocomplete)."""
    names = transforms.usable_names(db, principal)
    rows = db.execute(
        select(Dataset, Snapshot)
        .outerjoin(Snapshot, Snapshot.id == Dataset.current_snapshot_id)
        .order_by(Dataset.name)
    ).all()
    return [
        {
            "name": dataset.name,
            "label": dataset.label,
            "kind": dataset.kind,
            "hasData": snapshot is not None,
            "raw": gates.raw_name(dataset.name) in names,
            "history": gates.history_name(dataset.name) in names,
            "columns": [
                {"name": c["name"], "type": c["type"]}
                for c in (snapshot.columns if snapshot else [])
            ],
        }
        for dataset, snapshot in rows
        if dataset.name in names
    ]


def save_as_transform(
    db: Session,
    settings: Settings,
    actor: Principal,
    *,
    name: str,
    sql: str,
    label: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """A new transform whose one step is this query."""
    reason = definition.name_problem(name)
    if reason:
        raise ApiError(
            422,
            "invalid_transform",
            "The name is not valid.",
            [{"path": "/name", "message": reason}],
        )
    return transforms.save(db, settings, actor, definition.single(name, sql, label))
