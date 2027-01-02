"""What uses a dataset's columns: measures, relationships, rules, transforms and dashboards.
Asked before a column goes, so that nobody finds out from a broken chart.

An answer is for a person: of a transform or a dashboard that they may not see, they only
learn that there is one.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterator, Mapping
from typing import Any

import sqlglot
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlglot import exp
from sqlglot.errors import SqlglotError

from opsis.auth.principal import Principal
from opsis.dashboards import spec as specs
from opsis.dashboards.tables import filter_fields
from opsis.db.models import Dashboard, Dataset
from opsis.services import access, transforms, workspace_model
from opsis.transforms import definition, gates


def _named(text: Any) -> set[str]:
    """The columns that an expression or a query names, in lower case. Text that cannot be
    read names nothing: it is refused elsewhere."""
    if not isinstance(text, str) or not text.strip():
        return set()
    try:
        tree = sqlglot.parse_one(text, dialect=gates.DIALECT)
    except SqlglotError:
        return set()
    return {column.name.lower() for column in tree.find_all(exp.Column) if column.name}


def _tables_in(text: Any, schema: str) -> set[str]:
    """The datasets whose raw data or history a query reads (raw.gifts), in lower case."""
    try:
        tree = sqlglot.parse_one(str(text), dialect=gates.DIALECT)
    except SqlglotError:
        return set()
    return {t.name.lower() for t in tree.find_all(exp.Table) if t.db.lower() == schema}


def _of_field(entry: Any) -> set[str]:
    """The columns (or, for a measure made of others, the measures) that a field reads."""
    if not isinstance(entry, Mapping):
        return set()
    found = _named(entry.get("expr")) | _named(entry.get("filter"))
    if isinstance(entry.get("column"), str):
        found.add(entry["column"].lower())
    return found


def _fields(table: Mapping[str, Any], columns: Collection[str]) -> dict[str, set[str]]:
    """For each of these columns (lower case), the fields of the table that read it, also by
    way of another field."""
    reads: dict[str, set[str]] = {}
    for kind in ("dimensions", "measures", "segments"):
        for name, entry in (table.get(kind) or {}).items():
            reads[str(name)] = _of_field(entry)
    found: dict[str, set[str]] = {}
    for column in columns:
        users = {name for name, read in reads.items() if column in read}
        while True:
            lowered = {name.lower() for name in users}
            more = {name for name, read in reads.items() if read & lowered} - users
            if not more:
                break
            users |= more
        found[column] = users
    return found


def _readers(
    db: Session, principal: Principal, dataset: Dataset
) -> Iterator[tuple[Dataset, list[str], bool]]:
    """Each transform that reads the dataset, its queries, and whether the person may see it."""
    blocked = access.blocked_datasets(db, principal)
    for name in transforms.dependents(transforms.graph(db), dataset.name):
        reader = transforms.by_name(db, name)
        version = transforms.current_version(db, reader) if reader is not None else None
        if reader is not None and version is not None:
            steps = definition.parse(version.definition).steps
            yield reader, [step.sql for step in steps], name not in blocked


def readers_of(db: Session, principal: Principal, dataset: Dataset, schema: str) -> dict[str, Any]:
    """The transforms that read the dataset's raw data or its history, in the form of `uses`."""
    found: dict[str, Any] = {"uses": [], "hidden": 0}
    for reader, queries, seen in _readers(db, principal, dataset):
        if not any(dataset.name in _tables_in(query, schema) for query in queries):
            continue
        if seen:
            found["uses"].append({"kind": "transform", "name": reader.label, "id": str(reader.id)})
        else:
            found["hidden"] += 1
    return found


def uses(
    db: Session, principal: Principal, dataset: Dataset, columns: Collection[str]
) -> dict[str, dict[str, Any]]:
    """For each column: {"uses": [{"kind", "name", "id"?}], "hidden": how many more there are
    that this person may not see}."""
    wanted = {column.lower(): column for column in columns}
    found: dict[str, dict[str, Any]] = {c: {"uses": [], "hidden": 0} for c in columns}
    if not wanted:
        return found

    def add(column: str, kind: str, name: str, about: uuid.UUID | None = None) -> None:
        entry = {"kind": kind, "name": name, **({"id": str(about)} if about else {})}
        if entry not in found[wanted[column]]["uses"]:
            found[wanted[column]]["uses"].append(entry)

    model = workspace_model.current(db)
    document = model.effective
    table = (document.get("tables") or {}).get(dataset.name) or {}
    fields = _fields(table, wanted)
    if dataset.name not in model.generated:  # those of a starter model are nobody's work
        for column, users in fields.items():
            for name, measure in (table.get("measures") or {}).items():
                if name in users:
                    add(column, "measure", str(measure.get("label") or name))
    for rule in table.get("rls") or []:
        for column in _named(rule.get("filter")) & set(wanted):
            add(column, "rule", "row-level security")
    for relationship in (document.get("relationships") or {}).values():
        for side, other in (("from", "to"), ("to", "from")):
            end, far = relationship.get(side) or {}, relationship.get(other) or {}
            if end.get("table") != dataset.name:
                continue
            for column in {str(c).lower() for c in end.get("columns") or []} & set(wanted):
                add(column, "relationship", f"the relationship to {far.get('table')}")

    for reader, queries, seen in _readers(db, principal, dataset):
        named = {name for query in queries for name in _named(query)}
        for column in named & set(wanted):
            if seen:
                add(column, "transform", reader.label, reader.id)
            else:
                found[wanted[column]]["hidden"] += 1

    visible = access.visible_dashboards(db, principal)
    for dashboard in db.scalars(select(Dashboard).order_by(Dashboard.title)).all():
        shown: set[str] = set()
        for number in {dashboard.version, dashboard.published_version}:  # draft and published
            spec = access.version_spec(db, dashboard, number)
            shown |= specs.spec_fields(spec)
            for item in spec.get("items") or []:
                shown |= {str(ref) for ref in item.get("segments") or []}
                shown |= set(filter_fields(item.get("filters")))
        here = {ref.split(".", 1)[1] for ref in shown if ref.startswith(f"{dataset.name}.")}
        for column, users in fields.items():
            if not users & here:
                continue
            if visible is not None and dashboard.id not in visible:
                found[wanted[column]]["hidden"] += 1
            else:
                add(column, "dashboard", dashboard.title, dashboard.id)
    return found
