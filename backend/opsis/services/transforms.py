"""Transforms (BUILD_BRIEF_V2 4.2, ADR-040): datasets defined in SQL over other
datasets and transforms.

- **Saving** checks every step (gate 1: one SELECT, allowed functions, and only the
  datasets and transforms the person may use), refuses a loop of transforms reading
  each other, and keeps every save as a version (diff, restore). When every input has
  data the steps are bound on empty tables of their inputs, so a mistake is reported
  at once at its place in the step; otherwise the save queues a build.
- **Builds** (`transform.build` jobs) read every row of their inputs (R5), on a locked
  connection with time and memory limits (`opsis.transforms.build`). A refresh or a
  build that changes a dataset queues the builds of the transforms reading it, in
  dependency order, as one chain (`jobs.chain_id`) that the Jobs page shows together.
- **Previews** of a step read the person's own rows of each input (R5), as SQL Lab
  does (`run_as_person`): an input whose rows are limited for them is put in a table
  first, so their SQL never sees a row the rules hide.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pyarrow as pa
from sqlalchemy import and_, select
from sqlalchemy.orm import Session
from sqlglot import exp

from opsis.auth.principal import Principal
from opsis.connectors.tabular import column_type_of
from opsis.db import locks
from opsis.db.models import Dashboard, Dataset, Job, Snapshot, TransformVersion, User
from opsis.errors import ApiError, JobError
from opsis.jobs import queue
from opsis.semantic import security
from opsis.semantic.security import UserContext
from opsis.semantic.workspace import Workspace
from opsis.services import access, audit, datasets, history, raw_data, refresh
from opsis.settings import Settings
from opsis.storage import snapshots
from opsis.transforms import build, compile, definition, gates
from opsis.transforms.definition import Checked, Definition
from opsis.transforms.gates import Refused
from opsis.transforms.run import RunFailed, StepError
from opsis.transforms.run import Session as LockedSession

BUILD_JOB = "transform.build"
REFRESH_JOB = "dataset.refresh"
MAX_VERSIONS_LISTED = 200


# ---- reading ---------------------------------------------------------------------------


def get(db: Session, dataset_id: uuid.UUID) -> Dataset:
    dataset = db.get(Dataset, dataset_id)
    if dataset is None or dataset.kind != "transform":
        raise ApiError(404, "not_found", "Transform not found.")
    return dataset


def by_name(db: Session, name: str) -> Dataset | None:
    return db.scalar(select(Dataset).where(Dataset.name == name))


def current_version(db: Session, dataset: Dataset) -> TransformVersion | None:
    return db.scalar(
        select(TransformVersion).where(
            TransformVersion.dataset_id == dataset.id,
            TransformVersion.version == dataset.transform_version,
        )
    )


def graph(db: Session) -> dict[str, tuple[str, ...]]:
    """Each transform and the datasets and transforms its newest version reads."""
    rows = db.execute(
        select(Dataset.name, TransformVersion.inputs)
        .join(
            TransformVersion,
            and_(
                TransformVersion.dataset_id == Dataset.id,
                TransformVersion.version == Dataset.transform_version,
            ),
        )
        .where(Dataset.kind == "transform")
    ).all()
    return {name: tuple(inputs or ()) for name, inputs in rows}


def dependents(edges: Mapping[str, Sequence[str]], name: str) -> list[str]:
    """The transforms that read `name` directly."""
    return sorted(t for t, inputs in edges.items() if name in inputs)


def downstream(edges: Mapping[str, Sequence[str]], name: str) -> list[str]:
    """Every transform that reads `name`, directly or through others, nearest first."""
    found: list[str] = []
    frontier = [name]
    while frontier:
        following: list[str] = []
        for item in frontier:
            for reader in dependents(edges, item):
                if reader not in found and reader != name:
                    found.append(reader)
                    following.append(reader)
        frontier = following
    return found


def upstream(edges: Mapping[str, Sequence[str]], name: str) -> set[str]:
    """Every dataset and transform `name` reads, directly or through others."""
    found: set[str] = set()
    stack = list(edges.get(name, ()))
    while stack:
        item = stack.pop()
        if item in found:
            continue
        found.add(item)
        stack.extend(edges.get(item, ()))
    return found


def cycle(edges: Mapping[str, Sequence[str]], name: str, inputs: Sequence[str]) -> list[str] | None:
    """The loop `name` would make by reading `inputs`, as a path back to it, or None."""
    changed = {**edges, name: tuple(inputs)}

    def walk(item: str, path: list[str]) -> list[str] | None:
        if item == name:
            return path
        if item in path[1:-1]:  # a loop that does not come back to name
            return None
        for following in changed.get(item, ()):
            found = walk(following, [*path, following])
            if found is not None:
                return found
        return None

    for item in inputs:
        found = walk(item, [name, item])
        if found is not None:
            return found
    return None


def all_names(db: Session) -> set[str]:
    return set(db.scalars(select(Dataset.name)).all())


def usable_names(db: Session, principal: Principal | None) -> set[str]:
    """The datasets and transforms this person may read in SQL (None: a build, which may read
    every one), and the raw data and the history of those that keep any."""
    names = all_names(db)
    if principal is not None:
        names -= access.blocked_datasets(db, principal)
    return names | raw_data.sql_names(db, names) | history.sql_names(db, names)


# ---- serializing ---------------------------------------------------------------------


def _author(db: Session, row: TransformVersion) -> str | None:
    if row.author_type == "system":
        return "Opsis"
    user = db.get(User, row.author_id) if row.author_id else None
    name = user.display_name if user else None
    if row.author_type == "agent":
        return f"Assistant (for {name})" if name else "Assistant"
    return name


def version_entry(db: Session, row: TransformVersion) -> dict[str, Any]:
    return {
        "version": row.version,
        "authorType": row.author_type,
        "author": _author(db, row),
        "message": row.message,
        "inputs": list(row.inputs or []),
        "createdAt": row.created_at.isoformat(),
    }


def detail(
    db: Session, settings: Settings, principal: Principal, dataset: Dataset
) -> dict[str, Any]:
    """A transform for its page: its definition, the version its data was built from,
    what it reads and what reads it, and its newest build."""
    from opsis.services import datasets  # avoids an import cycle

    found = datasets.detail(db, dataset, settings=settings, principal=principal)
    hidden = datasets.samples_hidden_from(db, settings, principal, {str(dataset.id)})
    if str(dataset.id) in hidden:
        found = datasets.without_samples(found)
    row = current_version(db, dataset)
    snapshot = (
        db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
    )
    provenance = snapshot.provenance if snapshot and isinstance(snapshot.provenance, dict) else {}
    edges = graph(db)
    blocked = access.blocked_datasets(db, principal)
    found.update(
        {
            "definition": row.definition if row else None,
            "version": dataset.transform_version,
            "versionEntry": version_entry(db, row) if row else None,
            "builtVersion": provenance.get("transformVersion"),
            "builtInputs": {
                name: (info or {}).get("snapshot")
                for name, info in (provenance.get("inputs") or {}).items()
            },
            "converted": provenance.get("converted") or [],
            "inputs": list(row.inputs or []) if row else [],
            "readBy": [name for name in dependents(edges, dataset.name) if name not in blocked],
            "inheritanceWaived": dataset.inheritance_waived,
        }
    )
    return found


# ---- saving --------------------------------------------------------------------------


def _invalid(problems: list[dict[str, Any]]) -> ApiError:
    return ApiError(422, "invalid_transform", "The transform is not valid.", problems)


def checked_for(db: Session, principal: Principal | None, document: Mapping[str, Any]) -> Checked:
    """A schema-valid definition through gate 1, for `principal` (None: a build, which
    may read every dataset)."""
    return definition.check(definition.parse(document), usable_names(db, principal))


def validate(
    db: Session,
    settings: Settings,
    principal: Principal,
    document: Any,
    *,
    dataset: Dataset | None,
) -> Checked:
    """Refuse a definition that cannot be saved; otherwise it through gate 1."""
    if not isinstance(document, dict):
        raise _invalid([{"path": "", "message": "A transform is a JSON object."}])
    problems = definition.schema_problems(settings.spec_dir, document)
    if not problems:
        problems += definition.problems(document)
    name = str(document.get("name", ""))
    if dataset is None:
        if not problems and by_name(db, name) is not None:
            raise ApiError(409, "name_taken", f"A dataset or transform called {name!r} exists.")
    elif name != dataset.name:
        problems.append(
            {
                "path": "/name",
                "message": f"A transform keeps its name: this one is {dataset.name!r}.",
            }
        )
    if problems:
        raise _invalid(problems)
    checked = checked_for(db, principal, document)
    if checked.problems:
        raise _invalid([p.as_problem(checked.definition.mode) for p in checked.problems])
    loop = cycle(graph(db), name, gates.base_names(checked.inputs))
    if loop is not None:
        raise ApiError(
            422,
            "transform_cycle",
            f"This would make transforms read each other in a loop: {' reads '.join(loop)}. "
            "Read the datasets they read instead.",
        )
    return checked


def save(
    db: Session,
    settings: Settings,
    actor: Principal,
    document: Any,
    *,
    dataset: Dataset | None = None,
    base_version: int | None = None,
    message: str | None = None,
    author_type: str = "user",
) -> tuple[Dataset, dict[str, Any]]:
    """Create a transform or save a new version of one, then check that it binds and
    queue its build. Returns the transform and what happened next."""
    checked = validate(db, settings, actor, document, dataset=dataset)
    parsed = checked.definition
    if dataset is not None:
        locked_row = db.scalar(select(Dataset).where(Dataset.id == dataset.id).with_for_update())
        if locked_row is None:
            raise ApiError(404, "not_found", "Transform not found.")
        dataset = locked_row
        if base_version is not None and base_version != dataset.transform_version:
            raise ApiError(
                409,
                "version_conflict",
                f"The transform changed since version {base_version}: it is at version "
                f"{dataset.transform_version} now. Reload it and make the change again.",
            )
    created = dataset is None
    if dataset is None:
        dataset = Dataset(
            name=parsed.name,
            label=parsed.label,
            kind="transform",
            connection_id=None,
            stream="",
            refresh_mode="full",
            primary_key=[],
            transform_version=0,
            created_by=actor.user_id,
        )
        db.add(dataset)
        db.flush()
    number = (dataset.transform_version or 0) + 1
    db.add(
        TransformVersion(
            dataset_id=dataset.id,
            version=number,
            definition=definition.as_document(document),
            inputs=list(gates.base_names(checked.inputs)),  # raw.gifts is gifts
            author_type=author_type,
            author_id=actor.user_id,
            message=(message or "").strip()[:500] or None,
        )
    )
    dataset.transform_version = number
    dataset.label = parsed.label
    audit.record(
        db,
        action="transform.created" if created else "transform.saved",
        actor=actor,
        target_type="dataset",
        target_id=str(dataset.id),
        detail={
            "name": parsed.name,
            "version": number,
            "inputs": list(checked.inputs),
            "steps": len(parsed.steps),
            "by": author_type,
        },
    )
    db.commit()
    return dataset, check_and_build(db, settings, actor, dataset)


def pin(
    db: Session, settings: Settings, names: Iterable[str]
) -> tuple[dict[str, build.Pinned], list[str]]:
    """Each input's current snapshot, or the raw data that it was made from, or its history,
    and the inputs with no data yet."""
    wanted = list(dict.fromkeys(names))
    rows = db.execute(
        select(Dataset, Snapshot)
        .join(Snapshot, Snapshot.id == Dataset.current_snapshot_id)
        .where(Dataset.name.in_(gates.base_names(wanted)))
    ).all()
    pinned = {}
    for dataset, snapshot in rows:
        path = snapshots.snapshot_dir(settings, dataset.id, snapshot.id)
        if dataset.name in wanted:
            pinned[dataset.name] = build.Pinned(
                dataset.name,
                dataset.id,
                snapshot.id,
                security.snapshot_files(str(path)),
                tuple(c["name"] for c in snapshot.columns),
            )
        raw_name = gates.raw_name(dataset.name)
        if raw_name in wanted:
            files, columns, unlike = raw_data.for_sql(db, settings, dataset, path)
            if files:
                pinned[raw_name] = build.Pinned(
                    raw_name,
                    dataset.id,
                    snapshot.id,
                    tuple(str(file) for file in files),
                    tuple(columns),
                    frozenset(unlike),
                )
        history_name = gates.history_name(dataset.name)
        if history_name in wanted:
            dated, columns, unlike = history.for_sql(db, settings, dataset, path)
            versions = tuple((day, tuple(map(str, files))) for day, files in dated)
            pinned[history_name] = build.Pinned(
                history_name,
                dataset.id,
                snapshot.id,
                tuple(file for _, files in versions for file in files),
                tuple(columns),
                frozenset(unlike),
                versions,
            )
    return pinned, [name for name in wanted if name not in pinned]


def pinned_kept(db: Session, settings: Settings, names: Iterable[str]) -> dict[str, build.Pinned]:
    """Of these inputs, those that are raw data or history, for `person_inputs`."""
    return pin(db, settings, [name for name in names if gates.schema_of(name)])[0]


def check_and_build(
    db: Session,
    settings: Settings,
    actor: Principal | None,
    dataset: Dataset,
    *,
    chain_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Bind the newest version's steps on empty tables of its inputs; if they bind,
    queue a build. {"problem": the step that does not bind, "waiting": inputs with no
    data yet (each one's refresh builds this), "job": the build queued}."""
    from opsis.services import datasets  # avoids an import cycle

    row = current_version(db, dataset)
    if row is None:
        return {"problem": None, "waiting": [], "job": None}
    checked = checked_for(db, None, row.definition)
    pinned, waiting = pin(db, settings, checked.inputs)
    if waiting:
        return {"problem": None, "waiting": waiting, "job": None}
    try:
        failure = build.check_binds(settings, checked, pinned)
    except Exception:  # the check is a convenience: the build will report it
        failure = None
    if failure is not None:
        return {"problem": failure.as_dict(), "waiting": [], "job": None}
    job = request_build(db, dataset, actor, chain_id=chain_id)
    return {"problem": None, "waiting": [], "job": datasets.job_dict(job)}


def request_build(
    db: Session,
    dataset: Dataset,
    actor: Principal | None,
    *,
    chain_id: uuid.UUID | None = None,
) -> Job:
    """Queue a build. A transform has at most one queued or running build."""
    return queue.enqueue(
        db,
        BUILD_JOB,
        {"dataset_id": str(dataset.id)},
        dedupe_key=f"transform:{dataset.id}",
        created_by=actor.user_id if actor else None,
        chain_id=chain_id,
    )


# ---- versions ------------------------------------------------------------------------


def list_versions(db: Session, dataset: Dataset) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(TransformVersion)
        .where(TransformVersion.dataset_id == dataset.id)
        .order_by(TransformVersion.version.desc())
        .limit(MAX_VERSIONS_LISTED)
    ).all()
    return [version_entry(db, row) for row in rows]


def _version(db: Session, dataset: Dataset, number: int) -> TransformVersion:
    row = db.scalar(
        select(TransformVersion).where(
            TransformVersion.dataset_id == dataset.id, TransformVersion.version == number
        )
    )
    if row is None:
        raise ApiError(404, "not_found", f"Version {number} of {dataset.name} does not exist.")
    return row


def get_version(db: Session, dataset: Dataset, number: int) -> dict[str, Any]:
    row = _version(db, dataset, number)
    return {**version_entry(db, row), "definition": row.definition}


def diff(db: Session, dataset: Dataset, first: int, second: int) -> dict[str, Any]:
    old = _version(db, dataset, first)
    new = _version(db, dataset, second)
    return {
        "from": first,
        "to": second,
        "changes": definition.step_diff(old.definition, new.definition),
    }


def restore(
    db: Session, settings: Settings, actor: Principal, dataset: Dataset, number: int
) -> tuple[Dataset, dict[str, Any]]:
    """Save an old version again, as the newest."""
    row = _version(db, dataset, number)
    return save(
        db,
        settings,
        actor,
        dict(row.definition),
        dataset=dataset,
        message=f"Restored version {number}",
    )


# ---- deleting ------------------------------------------------------------------------


def readers_of(db: Session, name: str) -> list[str]:
    return dependents(graph(db), name)


def refuse_if_read(db: Session, dataset: Dataset) -> None:
    """A dataset or transform that a transform reads is not deleted under it."""
    readers = readers_of(db, dataset.name)
    if readers:
        listed = ", ".join(readers)
        raise ApiError(
            409,
            "dataset_in_use",
            f"{dataset.name} cannot be deleted: the transform{'s' if len(readers) > 1 else ''} "
            f"{listed} read{'' if len(readers) > 1 else 's'} it. Change or delete "
            f"{'them' if len(readers) > 1 else 'it'} first.",
        )


# ---- builds (jobs) -------------------------------------------------------------------


def run_build_job(db: Session, job: Job, settings: Settings) -> dict[str, Any]:
    """The `transform.build` job: build the newest version from its inputs' current
    snapshots, and point the transform at the new snapshot."""
    started = time.monotonic()
    dataset = db.get(Dataset, uuid.UUID(str(job.payload["dataset_id"])))
    if dataset is None or dataset.kind != "transform":
        raise JobError("The transform no longer exists.")
    row = current_version(db, dataset)
    if row is None:
        raise JobError("The transform has no saved definition.")
    number = row.version
    checked = checked_for(db, None, row.definition)
    base: dict[str, Any] = {"transformVersion": number, "inputIds": [], "inputs": {}}
    if not checked.ok:
        problem = checked.problems[0]
        failure = build.Failure(
            StepError("gate", problem.message),
            problem.index,
            problem.step.id,
            problem.step.name,
            problem.step.sql,
        )
        raise JobError(failure.summary(), {**base, "failure": failure.as_dict()})
    loop = cycle(
        {k: v for k, v in graph(db).items() if k != dataset.name},
        dataset.name,
        gates.base_names(checked.inputs),
    )
    if loop is not None:
        raise JobError(f"Transforms read each other in a loop: {' reads '.join(loop)}.", base)
    pinned, waiting = pin(db, settings, checked.inputs)
    if waiting:
        raise JobError(
            f"{waiting[0]} has no data yet. When it has, this transform is built.",
            {**base, "waiting": waiting},
        )
    # By the name of the dataset: its raw data changes together with its table.
    read = {gates.base_name(name): item for name, item in pinned.items()}
    base["inputIds"] = [str(item.dataset_id) for item in read.values()]
    base["inputs"] = {name: str(item.snapshot_id) for name, item in read.items()}
    dataset_id = dataset.id
    db.commit()  # no transaction open during a long build
    try:
        built = build.run_build(settings, dataset_id, checked, pinned)
    except build.BuildFailed as exc:
        raise JobError(exc.failure.summary(), {**base, "failure": exc.failure.as_dict()}) from None
    locks.before_swap(db)
    locked_row = db.scalar(select(Dataset).where(Dataset.id == dataset_id).with_for_update())
    if locked_row is None:
        snapshots.remove_snapshot(settings, dataset_id, built.snapshot.snapshot_id)
        raise JobError("The transform was deleted while it was building.")
    provenance = {
        "transformVersion": number,
        "inputs": {
            name: {
                "snapshot": str(item.snapshot_id),
                "datasetId": str(item.dataset_id),
                "columns": list(item.columns),
            }
            for name, item in read.items()
        },
        "analysis": built.analysis,
        "converted": built.converted,
    }
    db.add(
        Snapshot(
            id=built.snapshot.snapshot_id,
            dataset_id=dataset_id,
            row_count=built.snapshot.row_count,
            size_bytes=built.snapshot.size_bytes,
            columns=built.snapshot.columns,
            report=None,
            mode="build",
            job_id=job.id,
            provenance=provenance,
        )
    )
    locked_row.current_snapshot_id = built.snapshot.snapshot_id
    db.flush()
    return {
        **base,
        "snapshotId": str(built.snapshot.snapshot_id),
        "rowCount": built.snapshot.row_count,
        "sizeBytes": built.snapshot.size_bytes,
        "mode": "build",
        "converted": built.converted,
        "seconds": round(time.monotonic() - started, 2),
    }


def _stale(db: Session, job: Job, dataset: Dataset) -> bool:
    """A build that read an older version or older input snapshots than there are now."""
    result = job.result if isinstance(job.result, dict) else {}
    if result.get("transformVersion") != dataset.transform_version:
        return True
    read = result.get("inputs") or {}
    if not read:
        return False
    rows = db.execute(
        select(Dataset.name, Dataset.current_snapshot_id).where(Dataset.name.in_(list(read)))
    ).all()
    now = {name: str(snapshot) if snapshot else None for name, snapshot in rows}
    return any(now.get(name) != snapshot for name, snapshot in read.items())


def _active(db: Session, names: Collection[str]) -> bool:
    """Whether any of these datasets has a refresh or build queued or running."""
    if not names:
        return False
    ids = [str(i) for i in db.scalars(select(Dataset.id).where(Dataset.name.in_(list(names))))]
    if not ids:
        return False
    found = db.scalar(
        select(Job.id)
        .where(
            Job.type.in_([REFRESH_JOB, BUILD_JOB]),
            Job.status.in_(queue.ACTIVE),
            Job.payload["dataset_id"].astext.in_(ids),
        )
        .limit(1)
    )
    return found is not None


def _changed_in_chain(db: Session, chain_id: uuid.UUID, names: Collection[str]) -> bool:
    """Whether a refresh or build of one of these datasets succeeded in this chain."""
    ids = [str(i) for i in db.scalars(select(Dataset.id).where(Dataset.name.in_(list(names))))]
    if not ids:
        return False
    found = db.scalar(
        select(Job.id)
        .where(Job.chain_id == chain_id, Job.status == "succeeded", datasets.jobs_of(ids))
        .limit(1)
    )
    return found is not None


def _datasets_of(db: Session, job: Job) -> list[Dataset]:
    """The datasets that a job refreshed or built. A script's run may have changed several,
    and leaves those alone that it gave nothing for."""
    if job.type == datasets.SCRIPT_JOB:
        result = job.result if isinstance(job.result, dict) else {}
        ids = [t["datasetId"] for t in result.get("tables") or [] if t.get("snapshotId")]
    else:
        ids = [job.payload["dataset_id"]] if job.payload.get("dataset_id") else []
    found = [db.get(Dataset, uuid.UUID(str(i))) for i in ids]
    return [dataset for dataset in found if dataset is not None]


def continue_chain(db: Session, job: Job, settings: Settings, *, succeeded: bool) -> list[Job]:
    """After a refresh or build: queue the builds that its change calls for.

    A build that read something older than there is now is queued again (a save or a
    refresh while it ran). Each transform reading the dataset is queued once every
    dataset upstream of it has finished its refresh or build: the last of them queues
    it, so a transform that reads two that this change rebuilds is built once, after
    both. After a failure, a transform is still built when another of its inputs changed
    in the same chain."""
    changed = _datasets_of(db, job)
    if not changed:
        return []
    queued: list[Job] = []
    if job.type == BUILD_JOB and changed[0].kind == "transform" and _stale(db, job, changed[0]):
        queued.append(request_build(db, changed[0], None, chain_id=job.chain_id or job.id))
        if succeeded:
            return queued  # its readers are built after the build that follows
    edges = graph(db)
    readers = {name for dataset in changed for name in dependents(edges, dataset.name)}
    if not readers:
        return queued
    chain_id = job.chain_id
    if chain_id is None:
        chain_id = job.id
        job.chain_id = chain_id
        db.commit()
    order = [name for dataset in changed for name in downstream(edges, dataset.name)]
    rebuilt = set(order)
    for name in sorted(readers, key=order.index):
        target = by_name(db, name)
        if target is None or target.kind != "transform":
            continue
        if upstream(edges, name) & (rebuilt - {name}):
            continue  # it reads a transform this change rebuilds first: that build queues it
        if _active(db, upstream(edges, name)):
            continue  # the last of them to finish queues it
        if not succeeded and not _changed_in_chain(db, chain_id, edges.get(name, ())):
            continue
        queued.append(request_build(db, target, None, chain_id=chain_id))
    return queued


def after_refresh(db: Session, job: Job, settings: Settings) -> None:
    refresh.prune_snapshots(db, job, settings)
    continue_chain(db, job, settings, succeeded=True)


def after_build(db: Session, job: Job, settings: Settings) -> None:
    refresh.prune_snapshots(db, job, settings)
    continue_chain(db, job, settings, succeeded=True)


def after_failure(db: Session, job: Job, settings: Settings) -> None:
    continue_chain(db, job, settings, succeeded=False)


# ---- running SQL as the person (previews, SQL Lab) -----------------------------------


@dataclass(frozen=True)
class AsPerson:
    """The inputs a query reads, each as the person may read it."""

    inputs: dict[str, compile.Input]
    limited: tuple[str, ...]  # inputs whose rows the person sees only some of
    bypassed: bool  # a rule exists that does not apply to the person's role


def person_inputs(
    workspace: Workspace,
    user: UserContext,
    names: Iterable[str],
    kept: Mapping[str, build.Pinned],
) -> AsPerson:
    """Each input as `user` may read it: every row, or (when rules limit them) their
    rows, put in a table before the query runs. Raw data and history (`kept`, from
    `pinned_kept`) are for those whom no rule limits: the rules are about the table as it is
    now, and other values or columns may have been there before."""
    inputs: dict[str, compile.Input] = {}
    limited: list[str] = []
    bypassed = False
    for name in names:
        source = workspace.sources.get(gates.base_name(name))
        if source is None or (gates.schema_of(name) and name not in kept):
            raise ApiError(
                409,
                "no_data",
                f"{name} has no data yet. Wait for its first refresh or build to finish.",
            )
        scan, passed_over = workspace.security.scan(source, user)
        bypassed = bypassed or passed_over
        if schema := gates.schema_of(name):
            if workspace.security.restricts(source, user):
                what = "raw data" if schema == gates.RAW else "history in SQL"
                raise ApiError(
                    403,
                    f"{'raw_data' if schema == gates.RAW else schema}_limited",
                    f"Row-level security shows you only some rows of {gates.base_name(name)}, so "
                    f"you cannot read its {what}. Read the table itself instead.",
                )
            inputs[name] = build.whole(kept[name])
        elif workspace.security.restricts(source, user):
            limited.append(name)
            inputs[name] = compile.Input(name, scan, compile.scan_files(scan), materialized=True)
        else:
            full = security.snapshot_scan(source)
            inputs[name] = compile.Input(name, full, compile.scan_files(full))
    return AsPerson(inputs, tuple(limited), bypassed)


@contextmanager
def query_slot(runtime: Any, settings: Settings) -> Iterator[None]:
    """One of the process's query slots (QueryRuntime.slots), as queries take."""
    slots: threading.BoundedSemaphore | None = getattr(runtime, "slots", None)
    if slots is not None and not slots.acquire(timeout=settings.query_timeout_seconds):
        raise ApiError(503, "busy", "The server is busy running other queries. Try again shortly.")
    try:
        yield
    finally:
        if slots is not None:
            slots.release()


def _columns(table: pa.Table) -> list[dict[str, str]]:
    return [{"name": f.name, "type": column_type_of(f.type).value} for f in table.schema]


def rows_of(table: pa.Table) -> list[list[Any]]:
    data = [column.to_pylist() for column in table.columns]
    return [[snapshots._jsonable(column[i]) for column in data] for i in range(table.num_rows)]


def person_session(settings: Settings, files: Sequence[str]) -> LockedSession:
    return LockedSession(
        files,
        memory_limit_mb=settings.query_memory_limit_mb,
        threads=settings.query_threads,
        temp_dir=build.temp_dir(settings),
        timeout_s=settings.query_timeout_seconds,
    )


def run_as_person(
    settings: Settings,
    runtime: Any,
    query: exp.Query,
    used: Sequence[compile.Input],
    *,
    limit: int,
    count: bool,
    locate: Any = None,
) -> dict[str, Any]:
    """Run a query built over the person's inputs (gates 3 and 4) and return its first
    `limit` rows. `locate(session, error)` may say which step failed, and where."""
    started = time.monotonic()
    ready = compile.compiled(query, used)
    try:
        gates.check_duckdb(ready.sql, files=ready.files, tables=[t for t, _ in ready.tables])
    except Refused as exc:
        return {"error": StepError("gate", exc.message).as_dict()}
    with query_slot(runtime, settings), person_session(settings, ready.files) as session:
        try:
            session.materialize(ready.tables)
            table = session.table(compile.sql_of(compile.limited(query, limit + 1)))
            total = session.scalar(compile.sql_of(compile.counted(query))) if count else None
        except RunFailed as exc:
            located = locate(session, exc.error) if locate is not None else None
            return {"error": located or exc.error.as_dict()}
    truncated = table.num_rows > limit
    if truncated:
        table = table.slice(0, limit)
    return {
        "columns": _columns(table),
        "rows": rows_of(table),
        "rowCount": int(total) if total is not None else None,
        "truncated": truncated,
        "elapsedMs": round((time.monotonic() - started) * 1000, 1),
        "error": None,
    }


def preview_step(
    db: Session,
    settings: Settings,
    runtime: Any,
    principal: Principal,
    document: Any,
    step_id: str | None,
    *,
    limit: int = compile.PREVIEW_ROWS,
    user: UserContext | None = None,
) -> dict[str, Any]:
    """The first rows of one step (the last switched on when `step_id` is None), with
    the person's own rows of each input, and how many rows the step returns."""
    from opsis.services import query as queries  # avoids an import cycle

    if not isinstance(document, dict) or definition.schema_problems(settings.spec_dir, document):
        problems = (
            definition.schema_problems(settings.spec_dir, document)
            if isinstance(document, dict)
            else []
        )
        raise _invalid(problems or [{"path": "", "message": "A transform is a JSON object."}])
    checked = checked_for(db, principal, document)
    parsed = checked.definition
    if step_id is None:
        if not checked.indexes:
            raise _invalid([{"path": "/steps", "message": "No step is switched on."}])
        position = len(checked.indexes) - 1
    else:
        found = next((i for i, step in enumerate(parsed.steps) if step.id == step_id), None)
        if found is None:
            raise ApiError(404, "not_found", f"There is no step {step_id!r}.")
        if not parsed.steps[found].enabled:
            raise ApiError(
                409, "step_off", "This step is switched off. Switch it on to see its rows."
            )
        if found not in checked.indexes:
            problem = next(p for p in checked.problems if p.index == found)
            return {"step": _step_info(parsed, found), "error": _gate_error(problem)}
        position = checked.indexes.index(found)
    index = checked.indexes[position]
    earlier = [p for p in checked.problems if p.index <= index]
    if earlier:
        return {"step": _step_info(parsed, earlier[0].index), "error": _gate_error(earlier[0])}
    reads: dict[str, None] = {}
    for step in checked.steps[: position + 1]:
        for name in step.inputs:
            reads.setdefault(name)
    workspace = queries.load_workspace(db, settings)
    user = user or queries.user_context(principal, None)
    person = person_inputs(workspace, user, reads, pinned_kept(db, settings, reads))
    db.rollback()  # no transaction open while the query runs
    try:
        query, used = compile.chain(checked.steps, person.inputs, upto=position)
    except Refused as exc:
        return {
            "step": _step_info(parsed, index),
            "error": StepError("gate", exc.message).as_dict(),
        }

    def locate(session: LockedSession, error: StepError) -> dict[str, Any] | None:
        return _locate(session, checked, position, person.inputs, error)

    result = run_as_person(settings, runtime, query, used, limit=limit, count=True, locate=locate)
    result.setdefault("step", _step_info(parsed, index))
    result["rlsApplied"] = bool(person.limited)
    result["rlsBypassed"] = person.bypassed
    return result


def _step_info(parsed: Definition, index: int) -> dict[str, Any]:
    step = parsed.steps[index]
    return {"index": index, "id": step.id, "name": step.name}


def _gate_error(problem: definition.StepProblem) -> dict[str, Any]:
    return {
        **StepError("gate", problem.message).as_dict(),
        "step": problem.index,
        "stepId": problem.step.id,
        "stepName": problem.step.name,
    }


def _locate(
    session: LockedSession,
    checked: Checked,
    position: int,
    inputs: Mapping[str, compile.Input],
    error: StepError,
) -> dict[str, Any] | None:
    """Which step of a preview failed, and where in its text."""
    from opsis.transforms.run import diagnose, failing_step

    steps = checked.steps[: position + 1]
    indexes = checked.indexes[: position + 1]
    try:
        if error.data_free:
            found = diagnose(
                session,
                [
                    (i, checked.definition.steps[i].sql, s)
                    for i, s in zip(indexes, steps, strict=True)
                ],
                inputs,
            )
            if found is None:
                return None
            index, step_error = found
        else:
            at = failing_step(session, steps, inputs)
            if at is None:
                return None
            index, step_error = indexes[at], error
    except RunFailed:
        return None
    step = checked.definition.steps[index]
    return {**step_error.as_dict(), "step": index, "stepId": step.id, "stepName": step.name}


# ---- lineage -------------------------------------------------------------------------


def lineage(db: Session, principal: Principal) -> dict[str, Any]:
    """Sources, datasets, transforms, the model's tables and dashboards, and what reads
    what: the datasets and dashboards this person may see."""
    from opsis.db.models import Connection
    from opsis.services import workspace_model

    blocked = access.blocked_datasets(db, principal)
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    rows = db.execute(
        select(Dataset, Connection).outerjoin(Connection, Connection.id == Dataset.connection_id)
    ).all()
    connections: dict[str, Any] = {}
    names: set[str] = set()
    for dataset, connection in rows:
        if dataset.name in blocked:
            continue
        names.add(dataset.name)
        nodes.append(
            {
                "id": f"dataset:{dataset.name}",
                "kind": dataset.kind,
                "name": dataset.name,
                "label": dataset.label,
                "datasetId": str(dataset.id),
                "hasData": dataset.current_snapshot_id is not None,
            }
        )
        if connection is not None:
            key = f"connection:{connection.id}"
            if key not in connections:
                connections[key] = {
                    "id": key,
                    "kind": "connection",
                    "name": connection.name,
                    "label": connection.name,
                    "connectorId": connection.connector_id,
                }
            edges.append({"from": key, "to": f"dataset:{dataset.name}"})
    nodes = list(connections.values()) + nodes
    for name, inputs in graph(db).items():
        if name not in names:
            continue
        for item in inputs:
            if item in names:
                edges.append({"from": f"dataset:{item}", "to": f"dataset:{name}"})
    state = workspace_model.current(db)
    for table in sorted(state.effective.get("tables", {})):
        if table not in names:
            continue
        nodes.append({"id": f"table:{table}", "kind": "table", "name": table, "label": table})
        edges.append({"from": f"dataset:{table}", "to": f"table:{table}"})
    visible = access.visible_dashboards(db, principal)
    dashboards = db.scalars(select(Dashboard).order_by(Dashboard.title)).all()
    for dashboard in dashboards:
        if visible is not None and dashboard.id not in visible:
            continue
        draft, published = access.dashboard_datasets(db, dashboard)
        used = sorted((draft | published) & names)
        if not used:
            continue
        key = f"dashboard:{dashboard.id}"
        nodes.append(
            {
                "id": key,
                "kind": "dashboard",
                "name": dashboard.title,
                "label": dashboard.title,
                "dashboardId": str(dashboard.id),
            }
        )
        for table in used:
            source = (
                f"table:{table}"
                if table in state.effective.get("tables", {})
                else (f"dataset:{table}")
            )
            edges.append({"from": source, "to": key})
    return {"nodes": nodes, "edges": edges}


def lineage_of(db: Session, principal: Principal, name: str) -> dict[str, Any]:
    """One dataset's or transform's upstream and downstream (the MCP tool)."""
    blocked = access.blocked_datasets(db, principal)
    found = by_name(db, name)
    if found is None or name in blocked:
        raise ApiError(404, "not_found", f"There is no dataset or transform called {name!r}.")
    edges = graph(db)
    readers = [n for n in downstream(edges, name) if n not in blocked]
    reads = sorted(n for n in upstream(edges, name) if n not in blocked)
    dashboards = []
    visible = access.visible_dashboards(db, principal)
    for dashboard in db.scalars(select(Dashboard).order_by(Dashboard.title)).all():
        if visible is not None and dashboard.id not in visible:
            continue
        draft, published = access.dashboard_datasets(db, dashboard)
        if (draft | published) & ({name} | set(readers)):
            dashboards.append({"id": str(dashboard.id), "title": dashboard.title})
    return {
        "name": name,
        "kind": found.kind,
        "reads": reads,
        "readBy": readers,
        "dashboards": dashboards,
    }
