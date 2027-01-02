"""The dashboard spec: validation, and deriving each item's semantic query.

Validation is two-phase (ADR-004). The JSON Schema checks structure. This
module then checks what a schema cannot: ids are unique, visuals exist,
bindings satisfy the manifest's roles, config matches the manifest's
configSchema, fields exist in the semantic models, and items fit the grid
(`opsis.dashboards.checks` has the checks of pages, slicers and interactions).
Every problem carries a JSON pointer path, so a person or an agent can fix it.

Items never contain queries. `item_queries` derives them from the bindings plus
the dashboard's filters, slicers and selections (`opsis.dashboards.interactions`),
which keeps specs small and hard to get wrong.

A spec here is always specVersion 2: `opsis.dashboards.upgrade` makes it one first.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterator, Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from opsis.dashboards import checks, interactions, slicers
from opsis.dashboards.manifests import (
    Manifest,
    can,
    config_validator,
    manifest_of,
    names,
    versions_of,
)
from opsis.dashboards.tables import (
    Field,
    Tables,
    binding_of,
    bound_fields,
    filter_fields,
    item_bases,
    resolve_field,
    table_of,
    tables_of,
    usable_field,
)
from opsis.errors import ApiError
from opsis.semantic.calendar import CalendarConfig, parse_day, resolve_relative_range
from opsis.semantic.model import Dimension, Model, Problem, schema_problems, schema_validator

__all__ = [
    "SPEC_VERSION",
    "Field",
    "Tables",
    "blank_spec",
    "bounds_queries",
    "comparison_query",
    "days_of",
    "item_queries",
    "item_query",
    "resolve_field",
    "spec_datasets",
    "spec_fields",
    "tables_of",
    "validate",
    "values_query",
]

SPEC_VERSION = 2
DEFAULT_LIMIT = 1000
MAX_HIGHLIGHT_ROWS = 10_000  # the most a semantic query may ask for
Query = dict[str, Any]


def _entries(spec: Mapping[str, Any], key: str) -> Iterator[Mapping[str, Any]]:
    """The items or filters of a spec that may not have been checked yet."""
    entries = spec.get(key)
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, Mapping):
            yield entry


def spec_datasets(spec: Mapping[str, Any]) -> set[str]:
    """Every dataset a spec reads: those of its items and of every field it names,
    those it only filters by included (a filter on a field tells something about it)."""
    found: set[str] = set()
    for item in _entries(spec, "items"):
        if isinstance(item.get("dataset"), str):
            found.add(item["dataset"])
        refs = [ref for ref, _ in bound_fields(item)] + filter_fields(item.get("filters"))
        refs += [ref for ref in item.get("segments") or [] if isinstance(ref, str)]
        found |= {table_of(ref) for ref in refs}
    for control in _entries(spec, "filters"):
        if isinstance(control.get("field"), str):
            found.add(table_of(control["field"]))
    return found


def spec_fields(spec: Mapping[str, Any]) -> set[str]:
    """Every field a spec shows or filters by in view of everyone: bound fields and
    those of the filter bar. A dashboard only answers questions about these, so
    cross-filters are limited to them."""
    fields = {ref for item in _entries(spec, "items") for ref, _ in bound_fields(item)}
    for control in _entries(spec, "filters"):
        if isinstance(control.get("field"), str):
            fields.add(control["field"])
    return fields


def blank_spec(title: str) -> dict[str, Any]:
    return {
        "specVersion": SPEC_VERSION,
        "title": title,
        "layout": {"columns": 12, "rowHeight": 40},
        "filters": [],
        "items": [],
        "interactions": {"crossFilter": True},
    }


def structure_problems(spec_dir: Path, spec: Any) -> list[Problem]:
    """What the JSON Schema finds wrong. The checks in `validate` need none of it."""
    found = schema_problems(schema_validator(spec_dir, "dashboard.schema.json"), spec)
    return [checks.clearer(problem, spec) for problem in found]


def validate(
    spec_dir: Path,
    spec: Any,
    manifests: Mapping[str, Manifest],
    models: Mapping[str, Model],
    calendar: CalendarConfig,
) -> list[Problem]:
    """Every problem in a dashboard spec. An empty list means it can be saved."""
    tables = tables_of(models)
    problems = structure_problems(spec_dir, spec)
    if problems:
        return problems  # the checks below assume the structure is right

    def add(path: str, message: str) -> None:
        problems.append({"path": path, "message": message})

    columns = spec["layout"]["columns"]
    seen: dict[str, str] = {}
    item_ids = {item["id"] for item in spec["items"]}

    checks.check_pages(add, spec, seen)
    for index, control in enumerate(spec.get("filters") or []):
        path = f"/filters/{index}"
        if control["id"] in seen:
            add(f"{path}/id", f"The id {control['id']!r} is already used at {seen[control['id']]}.")
        seen[control["id"]] = path
        definition = tables.dimension(control["field"])
        if definition is None:
            add(f"{path}/field", f"{control['field']!r} is not a dimension of any dataset.")
        else:
            kind = definition.type
            if control["type"] == "dateRange" and kind != "time":
                add(f"{path}/type", "A dateRange filter needs a time dimension.")
            if control["type"] == "search" and kind != "string":
                add(f"{path}/type", "A search filter needs a text dimension.")
            if control["type"] in ("select", "multiSelect") and kind == "time":
                add(f"{path}/type", "Use a dateRange filter for a time dimension.")
        for position, target in enumerate(control.get("targets") or []):
            if target not in item_ids:
                add(f"{path}/targets/{position}", f"There is no item with the id {target!r}.")

    sound = True
    for index, item in enumerate(spec["items"]):
        path = f"/items/{index}"
        if item["id"] in seen:
            add(f"{path}/id", f"The id {item['id']!r} is already used at {seen[item['id']]}.")
        seen[item["id"]] = path
        position = item["position"]
        if position["x"] + position["w"] > columns:
            add(
                f"{path}/position",
                f"The item ends at column {position['x'] + position['w']}, "
                f"but the grid has {columns} columns.",
            )
        before = len(problems)
        if slicers.is_slicer(item):
            checks.check_slicer(add, path, item, spec, tables, calendar)
            sound = sound and len(problems) == before
            continue
        manifest = manifest_of(item, manifests)
        if manifest is None:
            _no_visual(add, path, item, manifests)
            continue
        _check_item(add, path, item, manifest, tables)
    if sound:
        checks.check_sync_groups(add, spec)
    checks.check_matrix(add, spec, manifests)
    return problems


def _no_visual(
    add: Any, path: str, item: Mapping[str, Any], manifests: Mapping[str, Manifest]
) -> None:
    """Why there is nothing to draw an item with."""
    visual, version = item["visual"], item.get("visualVersion")
    installed = versions_of(visual, manifests)
    if installed and version:
        add(
            f"{path}/visualVersion",
            f"Version {version} of {visual!r} is not installed. Installed: {', '.join(installed)}.",
        )
    elif installed:
        add(f"{path}/visual", f"An admin has switched {visual!r} off.")
    elif visual in manifests:
        add(
            f"{path}/visualVersion",
            f"{visual!r} is built into Opsis and has no versions. Remove `visualVersion`.",
        )
    else:
        known = ", ".join(sorted([*names(manifests), slicers.VISUAL]))
        add(f"{path}/visual", f"There is no visual called {visual!r}. Use one of: {known}.")


def _unknown_field(tables: Tables, bases: Sequence[str], ref: str, kind: str) -> str:
    """Why `ref` cannot be used, with the closest real names. People and agents
    both fix a wrong name fastest when they are shown the right ones."""
    near = [base for base in bases if base in tables] or list(tables)
    measures = [f"{table}.{name}" for table in near for name in tables[table].measures]
    dimensions = [f"{table}.{name}" for table in near for name in tables[table].dimensions]
    reached = set.intersection(*(tables.grouping(base) for base in near)) if bases else set()
    for other in sorted(reached - set(near)):
        dimensions += [f"{other}.{name}" for name in tables[other].dimensions]
    known = (
        measures
        if kind == "measure"
        else dimensions
        if kind == "dimension"
        else measures + dimensions
    )
    if bases:
        message = f"{ref!r} is not a field that {' and '.join(map(repr, bases))} can use."
    else:
        message = f"{ref!r} is not a field of any table."
    if "." not in ref and near:
        message += f" Write fields as dataset.field, for example {near[0]}.{ref}."
    close = difflib.get_close_matches(ref, measures + dimensions, n=3, cutoff=0.6)
    if close:
        message += f" Did you mean {' or '.join(repr(c) for c in close)}?"
    what = {"measure": "Measures", "dimension": "Dimensions"}.get(kind, "Fields")
    shown = ", ".join(known[:20]) + (", ..." if len(known) > 20 else "")
    return f"{message} {what} available: {shown or 'none'}."


def _check_item(
    add: Any, path: str, item: Mapping[str, Any], manifest: Manifest, tables: Tables
) -> None:
    for error in config_validator(manifest["configSchema"]).iter_errors(item.get("config") or {}):
        pointer = "/".join(str(p) for p in error.absolute_path)
        add(f"{path}/config{'/' + pointer if pointer else ''}", error.message[:300])

    roles: Mapping[str, Any] = manifest["roles"]
    bindings: Mapping[str, list[Any]] = item.get("bindings") or {}
    dataset = item.get("dataset")
    if not roles:
        if bindings:
            add(f"{path}/bindings", f"The {manifest['id']} visual has no data fields.")
        return
    if dataset is not None and dataset not in tables:
        add(f"{path}/dataset", f"There is no dataset called {dataset!r} with a model and data.")
        return
    bases = item_bases(item, tables)

    for role in bindings:
        if role not in roles:
            add(
                f"{path}/bindings/{role}",
                f"The {manifest['id']} visual has no role called {role!r}. "
                f"Its roles are: {', '.join(roles)}.",
            )
    bound: set[str] = set()
    grains = 0
    unknown = False
    for role, rule in roles.items():
        entries = bindings.get(role) or []
        if not rule["min"] <= len(entries) <= rule["max"]:
            wanted = (
                f"exactly {rule['min']}"
                if rule["min"] == rule["max"]
                else f"{rule['min']} to {rule['max']}"
            )
            add(
                f"{path}/bindings/{role}",
                f"{rule.get('label', role)} needs {wanted} field(s), but has {len(entries)}.",
            )
        for position, entry in enumerate(entries):
            ref, grain = binding_of(entry)
            where = f"{path}/bindings/{role}/{position}"
            if isinstance(entry, dict) and "axis" in entry and not rule.get("axis"):
                add(
                    f"{where}/axis",
                    f"{rule.get('label', role)} of the {manifest['id']} visual has no axis choice. "
                    "Only the combo chart's bars and lines can use the right-hand axis. "
                    "Remove `axis`.",
                )
            found = usable_field(tables, bases or None, ref)
            if found is None:
                unknown = True
                add(where, _unknown_field(tables, bases, ref, rule["kind"]))
                continue
            kind, definition = found
            bound.add(ref)
            if rule["kind"] != "any" and rule["kind"] != kind:
                add(
                    where,
                    f"{ref!r} is a {kind}, but {rule.get('label', role)} needs a {rule['kind']}.",
                )
            if kind == "dimension":
                assert isinstance(definition, Dimension)
                allowed = rule.get("types")
                if allowed and definition.type not in allowed:
                    add(
                        where,
                        f"{ref!r} is {definition.type}; this role needs {' or '.join(allowed)}.",
                    )
                if grain is not None:
                    grains += 1
                    if definition.type != "time":
                        add(f"{where}/grain", "Only a time dimension can have a grain.")
                    elif grain not in definition.grains:
                        add(f"{where}/grain", f"{ref!r} allows: {', '.join(definition.grains)}.")
            elif grain is not None:
                add(f"{where}/grain", "A measure cannot have a grain.")
    if grains > 1:
        add(f"{path}/bindings", "Only one field in an item can have a time grain.")
    if not bases:
        if bound and not unknown:
            owners = ", ".join(sorted({repr(table_of(ref)) for ref in bound}))
            add(
                path,
                f"Its fields are in {owners}, and none of these tables reaches the others through "
                "many-to-one relationships. Add a measure, or name the table to list them from "
                "in `dataset`.",
            )
        return

    def check_filter(where: str, ref: str, inside_group: bool) -> None:
        found = usable_field(tables, bases, ref)
        if found is None:
            readers = " and ".join(map(repr, bases))
            add(f"{where}/field", f"{ref!r} is not a field that {readers} can use.")
        elif inside_group and found[0] == "measure":
            add(f"{where}/field", "Inside an `or` group, filter on dimensions only.")

    for position, condition in enumerate(item.get("filters") or []):
        where = f"{path}/filters/{position}"
        if "or" in condition:
            for i, alternative in enumerate(condition["or"]):
                for j, inner in enumerate(alternative):
                    check_filter(f"{where}/or/{i}/{j}", inner["field"], True)
        else:
            check_filter(where, condition["field"], False)
    for position, ref in enumerate(item.get("segments") or []):
        owner, _, name = ref.partition(".")
        if owner not in tables or name not in tables[owner].segments:
            add(f"{path}/segments/{position}", f"There is no segment called {ref!r}.")
    for position, order in enumerate(item.get("sort") or []):
        if order["field"] not in bound:
            add(f"{path}/sort/{position}/field", "Sort by a field that is bound to this item.")


# ---- deriving queries ---------------------------------------------------------------


def item_query(
    spec: Mapping[str, Any],
    item: Mapping[str, Any],
    manifest: Manifest,
    models: Mapping[str, Model],
    state: Mapping[str, Any] | None = None,
    *,
    calendar: CalendarConfig,
) -> Query | None:
    """The semantic query for what an item shows, or None for a visual with no data."""
    return item_queries(spec, item, manifest, models, state, calendar=calendar)[0]


def item_queries(
    spec: Mapping[str, Any],
    item: Mapping[str, Any],
    manifest: Manifest,
    models: Mapping[str, Model],
    state: Mapping[str, Any] | None = None,
    *,
    calendar: CalendarConfig,
) -> tuple[Query | None, Query | None]:
    """The queries for one item: what it shows (None for a visual with no data), and
    the part of it that a selection highlights (None when nothing does).

    `state` is what the viewer has done: {"filters": {filter id: value},
    "slicers": {slicer id or sync group: selection}, "cross": [{"field", "values",
    "source"}], "grains": {item id: grain}}. A filter or slicer with no entry in the
    state uses its default from the spec.
    """
    tables = tables_of(models)
    state = state or {}
    bases = item_bases(item, tables)
    if not manifest["roles"]:
        return None, None
    # Named as the item names it: with no `dataset`, the compiler reads the same tables
    # (or says why none of them will do).
    query: Query = {"dataset": item["dataset"]} if item.get("dataset") is not None else {}
    dimensions: list[str] = []
    measures: list[str] = []
    for role in manifest["roles"]:
        for entry in (item.get("bindings") or {}).get(role) or []:
            ref, grain = binding_of(entry)
            found = usable_field(tables, bases, ref)
            if found is not None and found[0] == "measure":
                measures.append(ref)
            elif grain is not None and "timeDimension" not in query:
                drilled = (state.get("grains") or {}).get(item["id"])
                query["timeDimension"] = {"field": ref, "grain": drilled or grain}
            else:
                dimensions.append(ref)
    if not dimensions and not measures and "timeDimension" not in query:
        return None, None
    if dimensions:
        query["dimensions"] = list(dict.fromkeys(dimensions))
    if measures:
        query["measures"] = list(dict.fromkeys(measures))

    highlights = can(manifest, "highlight")
    applied = interactions.applied(spec, item, tables, state, calendar, highlights=highlights)
    conditions = [*(dict(c) for c in item.get("filters") or []), *applied.filters]
    if conditions:
        query["filters"] = conditions
    if item.get("segments"):
        query["segments"] = list(item["segments"])
    # While editing, a sort can briefly outlive the field it names. Saving rejects
    # that; a live preview just ignores it.
    selected = {*dimensions, *measures, query.get("timeDimension", {}).get("field")}
    sort = [dict(s) for s in item.get("sort") or [] if s["field"] in selected]
    if sort:
        query["sort"] = sort
    query["limit"] = item.get("limit") or DEFAULT_LIMIT
    if not applied.highlights:
        return query, None
    # The part highlighted, whole: the ten largest of it need not be the ten shown.
    part = {key: value for key, value in query.items() if key not in ("sort", "limit")}
    return query, {
        **part,
        "filters": [*conditions, *applied.highlights],
        "limit": MAX_HIGHLIGHT_ROWS,
    }


def values_query(
    spec: Mapping[str, Any],
    slicer: Mapping[str, Any],
    models: Mapping[str, Model],
    state: Mapping[str, Any] | None,
    calendar: CalendarConfig,
    *,
    path: Sequence[Any] = (),
    search: str | None = None,
    limit: int,
) -> Query:
    """The values a slicer offers: of its field, or in a hierarchy of the level below
    `path`. Narrowed by its own filters, the filter bar and the other slicers, and by a
    search of their text (`slicers.text_levels`): in a hierarchy a value is found by its
    own text or by that of anything below it."""
    tables = tables_of(models)
    fields = slicers.levels(slicer)
    level = fields[len(path)]
    query = _offered(spec, slicer, tables, state, calendar)
    conditions = query.pop("filters", [])
    if path:
        place = slicers.path_conditions(fields, [list(path)], tables, calendar)
        if not place:
            raise ApiError(422, "invalid_request", "There is no such place in the hierarchy.")
        conditions += place
    if search:
        matches: list[Query] = [
            {"field": ref, "op": "contains", "values": [search[:200]]}
            for ref in slicers.text_levels(slicer, len(path), tables)
        ]
        if matches:
            conditions.append({"or": [[m] for m in matches]} if len(matches) > 1 else matches[0])
    if level.grain is None:
        query["dimensions"] = [level.field]
    else:
        query["timeDimension"] = {"field": level.field, "grain": level.grain}
    if conditions:
        query["filters"] = conditions
    direction = slicers.options(slicer).get("sort", "asc")
    return {**query, "sort": [{"field": level.field, "dir": direction}], "limit": limit}


def bounds_queries(
    spec: Mapping[str, Any],
    slicer: Mapping[str, Any],
    models: Mapping[str, Model],
    state: Mapping[str, Any] | None,
    calendar: CalendarConfig,
) -> tuple[Query, Query]:
    """The lowest and the highest value of a between or date slicer's field, each as a
    query with one row."""
    tables = tables_of(models)
    ref = slicers.levels(slicer)[0].field
    query = {**_offered(spec, slicer, tables, state, calendar), "dimensions": [ref], "limit": 1}
    return (
        {**query, "sort": [{"field": ref, "dir": "asc"}]},
        {**query, "sort": [{"field": ref, "dir": "desc"}]},
    )


def _offered(
    spec: Mapping[str, Any],
    slicer: Mapping[str, Any],
    tables: Tables,
    state: Mapping[str, Any] | None,
    calendar: CalendarConfig,
) -> Query:
    applied = interactions.applied(spec, slicer, tables, state or {}, calendar)
    conditions = [*(dict(c) for c in slicer.get("filters") or []), *applied.filters]
    query: Query = {"dataset": item_bases(slicer, tables)[0]}
    return {**query, "filters": conditions} if conditions else query


def comparison_query(
    query: Mapping[str, Any], mode: str, calendar: CalendarConfig, today: date
) -> tuple[Query, dict[str, str]] | None:
    """The same query over the period before, for a KPI's comparison.

    Uses the dates of the first field with a date range among the query's filters: the
    days in all of that field's ranges (a period from the filter bar and a date slicer,
    say). previous_period is the same number of days immediately before; previous_year
    is the same dates a year earlier. Returns None when there is no bounded range, or
    when the field is also in an `or` group: separate months, or all but one, are not
    one run of days, so no one period comes before them.
    """
    filters = list(query.get("filters") or [])
    ranged = [i for i, f in enumerate(filters) if f.get("op") == "in_range"]
    if not ranged or mode not in ("previous_period", "previous_year"):
        return None
    first = ranged[0]
    field = filters[first]["field"]
    if field in filter_fields([f for f in filters if "or" in f]):
        return None
    same_field = [i for i in ranged if filters[i]["field"] == field]
    start: date | None = None
    end: date | None = None
    for index in same_field:
        ends = days_of(filters[index]["range"], calendar, today)
        if ends is None:
            return None
        start = max(filter(None, (start, ends[0])), default=None)
        end = min(filter(None, (end, ends[1])), default=None)
    if start is None or end is None or start > end:
        return None
    try:
        if mode == "previous_period":
            length = (end - start).days + 1
            before = (start - timedelta(days=length), start - timedelta(days=1))
        else:
            before = (_year_before(start), _year_before(end))
    except (ValueError, OverflowError):  # before the first day of the calendar
        return None
    period = {"from": before[0].isoformat(), "to": before[1].isoformat()}
    filters[first] = {**filters[first], "range": period}
    kept = [f for i, f in enumerate(filters) if i == first or i not in same_field]
    return {**query, "filters": kept}, period


def days_of(
    spec: Mapping[str, Any], calendar: CalendarConfig, today: date
) -> tuple[date | None, date | None] | None:
    """The first and the last day of a range (None: it has none), or None when it has a day
    that is not one."""
    if "relative" in spec:
        return resolve_relative_range(spec["relative"], today, calendar)
    ends = {end: parse_day(spec[end]) for end in ("from", "to") if end in spec}
    return None if None in ends.values() else (ends.get("from"), ends.get("to"))


def _year_before(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)
