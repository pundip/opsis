"""MCP tools for transforms, SQL Lab and lineage (BUILD_BRIEF_V2 4.4, ADR-040).

Each handler takes (ctx, db, args) like the others in `opsis.mcp.tools`, which lists
them in its catalogue. Failures are ApiErrors, which `tools.call` turns into text the
model can act on. Every read is the caller's: previews and SQL read their own rows
of each input (R5), and transforms they may not use do not exist for them (R6).
"""

from __future__ import annotations

import difflib
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsis.dashboards import patch as patches
from opsis.db.models import Dataset
from opsis.errors import ApiError
from opsis.services import access, datasets, sql_lab, transforms

if TYPE_CHECKING:
    from opsis.mcp.tools import ToolContext

MAX_STEP_ROWS = 100
DEFAULT_STEP_ROWS = 20
MAX_SQL_ROWS = 1000
DEFAULT_SQL_ROWS = 100

# What a model should do next, by error code (added to tools.GENERAL_HINTS).
HINTS = {
    "invalid_transform": (
        "Nothing was saved. Fix each problem at its path and call again. A step is one SELECT "
        "that reads datasets and transforms by name (list_datasets, list_transforms) and "
        "`prev`, the step before it."
    ),
    "transform_cycle": (
        "Nothing was saved. A transform may not read itself, through others or directly. "
        "Read the datasets those transforms read instead."
    ),
    "name_taken": "Choose another name: list_datasets and list_transforms show the names in use.",
    "step_off": "Switch the step on (enabled: true) or preview another step.",
    "dataset_in_use": ("Nothing was deleted or renamed. Change the transforms that read it first."),
    "dataset_forbidden": (
        "You may not use one of the datasets named. Tell the user; an admin can give access. "
        "Do not retry with that dataset."
    ),
    "sql_failed": (
        "Fix the SQL where the error points and call again. describe_dataset and "
        "get_transform list each table's columns. Only one SELECT is allowed, over dataset "
        "and transform names."
    ),
}


def _known_transforms(db: Session, blocked: set[str]) -> list[str]:
    names = db.scalars(
        select(Dataset.name).where(Dataset.kind == "transform").order_by(Dataset.name)
    ).all()
    return [n for n in names if n not in blocked]


def _transform(ctx: ToolContext, db: Session, name: Any) -> Dataset:
    """A transform by name, if the caller may use it."""
    wanted = str(name).strip()
    blocked = access.blocked_datasets(db, ctx.principal)
    found = transforms.by_name(db, wanted)
    if found is not None and found.kind == "transform" and found.name in blocked:
        raise ApiError(
            403,
            "dataset_forbidden",
            f"You may not use the transform {found.name!r}: it reads a dataset you may not use.",
        )
    if found is None or found.kind != "transform":
        known = _known_transforms(db, blocked)
        close = difflib.get_close_matches(wanted, known, n=3, cutoff=0.5)
        hint = f" Did you mean {' or '.join(repr(c) for c in close)}?" if close else ""
        listed = f" Transforms: {', '.join(known[:30])}." if known else " There are none yet."
        raise ApiError(404, "not_found", f"There is no transform called {wanted!r}.{hint}{listed}")
    return found


def _next(next_: dict[str, Any]) -> str:
    if next_.get("problem"):
        problem = next_["problem"]
        where = f" ({problem['stepName']})" if problem.get("stepName") else ""
        return (
            f"Saved, but it does not build: step {(problem.get('step') or 0) + 1}{where} fails "
            f"with: {problem.get('message')}. Fix that step with patch_transform."
        )
    if next_.get("waiting"):
        return (
            f"Saved. It builds once {', '.join(next_['waiting'])} has data: refresh it with "
            "trigger_refresh."
        )
    if next_.get("job"):
        return "Saved, and its build is queued: call get_job_status with buildJobId."
    return "Saved."


def _saved(dataset: Dataset, next_: dict[str, Any]) -> dict[str, Any]:
    job = next_.get("job") or {}
    return {
        "id": str(dataset.id),
        "transform": dataset.name,
        "version": dataset.transform_version,
        "buildJobId": job.get("id"),
        "doesNotBuild": next_.get("problem"),
        "waitingFor": next_.get("waiting") or [],
        "next": _next(next_),
    }


def list_transforms(ctx: ToolContext, db: Session, args: dict[str, Any]) -> Any:
    blocked = access.blocked_datasets(db, ctx.principal)
    edges = transforms.graph(db)
    found = []
    for row in datasets.list_datasets(db):
        if row["kind"] != "transform" or row["name"] in blocked:
            continue
        snapshot = row.get("snapshot") or {}
        job = row.get("lastJob") or {}
        found.append(
            {
                "transform": row["name"],
                "label": row["label"],
                "version": row["transformVersion"],
                "reads": list(edges.get(row["name"], ())),
                "hasData": bool(snapshot),
                "builtAt": snapshot.get("createdAt"),
                "lastBuild": {"status": job.get("status"), "error": job.get("error")}
                if job
                else None,
            }
        )
    return {
        "transforms": found,
        "next": "Call get_transform with a name for its steps, or get_lineage for what it feeds.",
    }


def get_transform(ctx: ToolContext, db: Session, args: dict[str, Any]) -> Any:
    dataset = _transform(ctx, db, args["transform"])
    found = transforms.detail(db, ctx.settings, ctx.principal, dataset)
    definition = found["definition"]
    if args.get("version"):
        definition = transforms.get_version(db, dataset, int(args["version"]))["definition"]
    snapshot = found.get("snapshot") or {}
    job = found.get("lastJob") or {}
    failure = (job.get("result") or {}).get("failure") if job.get("status") == "failed" else None
    return {
        "id": found["id"],
        "transform": dataset.name,
        "version": found["version"],
        "definition": definition,
        "builtFromVersion": found["builtVersion"],
        "reads": found["inputs"],
        "readBy": found["readBy"],
        "columns": [{"name": c["name"], "type": c["type"]} for c in snapshot.get("columns") or []],
        "lastBuild": {
            "status": job.get("status"),
            "error": job.get("error"),
            "failedStep": failure,
        }
        if job
        else None,
        "next": (
            "To change it, call patch_transform with base_version set to `version`. Paths "
            "point into `definition`, for example /steps/1/sql."
        ),
    }


def create_transform(ctx: ToolContext, db: Session, args: dict[str, Any]) -> Any:
    dataset, next_ = transforms.save(
        db,
        ctx.settings,
        ctx.principal,
        args["definition"],
        message=args.get("message"),
        author_type=ctx.author_type,
    )
    return _saved(dataset, next_)


def patch_transform(ctx: ToolContext, db: Session, args: dict[str, Any]) -> Any:
    dataset = _transform(ctx, db, args["transform"])
    base = int(args["base_version"])
    if base != dataset.transform_version:
        raise ApiError(
            409,
            "version_conflict",
            f"{dataset.name} is at version {dataset.transform_version}, not {base}.",
        )
    row = transforms.current_version(db, dataset)
    if row is None:
        raise ApiError(404, "not_found", f"{dataset.name} has no saved definition.")
    document = patches.apply(row.definition, args["ops"])
    saved, next_ = transforms.save(
        db,
        ctx.settings,
        ctx.principal,
        document,
        dataset=dataset,
        base_version=base,
        message=args.get("message"),
        author_type=ctx.author_type,
    )
    return _saved(saved, next_)


def _sql_failure(error: dict[str, Any], what: str) -> ApiError:
    where = ""
    if error.get("line"):
        where = f" at line {error['line']}" + (
            f", column {error['column']}" if error.get("column") else ""
        )
    return ApiError(
        400,
        "sql_failed",
        f"{what} failed{where}: {error.get('message')}",
        [{"path": "/sql", "message": str(error.get("title") or error.get("kind") or "")}],
    )


def preview_transform_step(ctx: ToolContext, db: Session, args: dict[str, Any]) -> Any:
    if args.get("definition") is not None:
        document = args["definition"]
    elif args.get("transform"):
        dataset = _transform(ctx, db, args["transform"])
        row = transforms.current_version(db, dataset)
        if row is None:
            raise ApiError(404, "not_found", f"{dataset.name} has no saved definition.")
        document = row.definition
    else:
        raise ApiError(
            422,
            "invalid_request",
            "Give `transform` (a saved transform) or `definition` (a draft).",
        )
    limit = max(1, min(int(args.get("limit") or DEFAULT_STEP_ROWS), MAX_STEP_ROWS))
    found = transforms.preview_step(
        db, ctx.settings, ctx.runtime, ctx.principal, document, args.get("step_id"), limit=limit
    )
    step = found.get("step") or {}
    if found.get("error"):
        error = found["error"]
        name = error.get("stepName") or step.get("name") or "The step"
        raise _sql_failure(error, f"Step {name!r}")
    result = {
        "step": step,
        "columns": found["columns"],
        "rows": found["rows"],
        "rowsShown": len(found["rows"]),
        "rowCount": found["rowCount"],
        "note": f"The step returns {found['rowCount']} rows in all.",
    }
    if found.get("rlsApplied"):
        result["note"] += (
            " Row-level security applies to you: these are worked out from the rows you may "
            "see of each input, so others may see different rows."
        )
    return result


def run_sql(ctx: ToolContext, db: Session, args: dict[str, Any]) -> Any:
    limit = max(1, min(int(args.get("limit") or DEFAULT_SQL_ROWS), MAX_SQL_ROWS))
    found = sql_lab.run(
        db, ctx.settings, ctx.runtime, ctx.principal, str(args["sql"]), limit=limit, keep=False
    )
    if found.get("error"):
        raise _sql_failure(found["error"], "The query")
    result = {
        "columns": found["columns"],
        "rows": found["rows"],
        "rowsShown": len(found["rows"]),
        "truncated": found["truncated"],
    }
    notes = []
    if found["truncated"]:
        notes.append(
            f"Only the first {len(found['rows'])} rows are shown. Aggregate, filter or sort "
            "to get the rows that matter."
        )
    if found.get("rlsApplied"):
        notes.append("Row-level security applies to you: only rows you may see were read.")
    if notes:
        result["note"] = " ".join(notes)
    return result


def get_lineage(ctx: ToolContext, db: Session, args: dict[str, Any]) -> Any:
    return transforms.lineage_of(db, ctx.principal, str(args["name"]).strip())
