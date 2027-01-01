"""The checks of pages, slicers and Edit interactions that the JSON Schema cannot make,
and the warnings about filters that filter nothing (ADR-033, ADR-041)."""

from __future__ import annotations

import difflib
import math
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any, cast

from opsis.dashboards import interactions, slicers
from opsis.dashboards.manifests import Manifest, manifest_of, names
from opsis.dashboards.slicers import Level
from opsis.dashboards.tables import Tables, item_bases, item_blocks, table_of
from opsis.semantic.calendar import CalendarConfig, Grain, parse_day, period_start
from opsis.semantic.model import Problem

Add = Callable[[str, str], None]

# How long a period is: the levels of a date hierarchy go from long to short.
GRAIN_SIZE = {
    "fiscal_year": 5, "year": 5, "fiscal_quarter": 4, "quarter": 4,
    "fiscal_month": 3, "month": 3, "week": 2, "day": 1,
}  # fmt: skip
# What a slicer keeps in `slicer` instead of where other visuals have it.
SLICER_HAS_NO = {
    "config": "Its options are in `slicer`.",
    "dataset": "Its field names the table.",
    "segments": "Use `filters` to limit the values it offers.",
    "sort": "Use `slicer.sort`.",
    "limit": "Turn on `slicer.search` for a long list.",
}
_VALUES = 'an array of values, such as ["VIC", "NSW"], or all but some: {"except": ["VIC"]}'
# What `default` looks like, by the slicer's type.
DEFAULTS = {
    "list": _VALUES,
    "dropdown": _VALUES,
    "tiles": _VALUES,
    "between": '{"min": 0, "max": 500}, where either may be left out',
    "date": '{"from": "2025-07-01", "to": "2026-06-30"}, or {"relative": "this_fiscal_year"}',
    "hierarchy": 'an array of paths from the top level, such as [["VIC", "Melbourne"], ["NSW"]], '
    'or all but some: {"except": [["VIC"]]}',
}


def clearer(problem: Problem, spec: Any) -> Problem:
    """A schema problem about slicers in words that say what to write instead."""
    parts = problem["path"].split("/")
    if len(parts) < 4 or parts[1] != "items" or not parts[2].isdigit():
        return problem
    item = spec["items"][int(parts[2])]
    if len(parts) == 4 and parts[3] in SLICER_HAS_NO and item.get("visual") == slicers.VISUAL:
        return {**problem, "message": f"A slicer has no `{parts[3]}`. {SLICER_HAS_NO[parts[3]]}"}
    if parts[3:] == ["slicer"] and item.get("visual") != slicers.VISUAL:
        return {**problem, "message": 'Only an item with "visual": "slicer" has `slicer`.'}
    if parts[3:] == ["slicer", "default"]:
        kind = item["slicer"].get("type")
        if kind in DEFAULTS:
            return {**problem, "message": f"The default of a {kind} slicer is {DEFAULTS[kind]}."}
    if parts[3:] == ["slicer", "scope"]:
        message = '`scope` is "page", "dashboard" or {"pages": [page ids]}.'
        return {**problem, "message": message}
    return problem


def check_pages(add: Add, spec: Mapping[str, Any], seen: dict[str, str]) -> None:
    pages = spec.get("pages")
    for index, page in enumerate(pages or []):
        path = f"/pages/{index}"
        if page["id"] in seen:
            add(f"{path}/id", f"The id {page['id']!r} is already used at {seen[page['id']]}.")
        seen[page["id"]] = path
    ids = [page["id"] for page in pages or []]
    for index, item in enumerate(spec["items"]):
        path = f"/items/{index}"
        if pages is None:
            if "page" in item:
                add(
                    f"{path}/page",
                    "The dashboard has no `pages`, so its items have no `page`. Add `pages`, "
                    "or remove this.",
                )
        elif "page" not in item:
            add(path, f"Say which page the item is on with `page`: one of {', '.join(ids)}.")
        elif item["page"] not in ids:
            add(
                f"{path}/page",
                f"There is no page with the id {item['page']!r}. Use one of: {', '.join(ids)}.",
            )


# ---- slicers -------------------------------------------------------------------------


def check_slicer(
    add: Add,
    path: str,
    item: Mapping[str, Any],
    spec: Mapping[str, Any],
    tables: Tables,
    calendar: CalendarConfig,
) -> None:
    for role in item["bindings"]:
        if role != slicers.ROLE:
            add(f"{path}/bindings/{role}", "A slicer has one role, `field`.")
    entries = item["bindings"].get(slicers.ROLE) or []
    options = slicers.options(item)
    kind = options["type"]
    most = slicers.MAX_LEVELS if kind == "hierarchy" else 1
    where = f"{path}/bindings/{slicers.ROLE}"
    if not 1 <= len(entries) <= most:
        wanted = f"1 to {most} fields, top level first" if most > 1 else "exactly 1 field"
        add(where, f"A {kind} slicer needs {wanted}, but has {len(entries)}.")
        return
    fields = slicers.levels(item)
    types: list[str] = []
    for position, (entry, level) in enumerate(zip(entries, fields, strict=True)):
        if isinstance(entry, Mapping) and "axis" in entry:
            add(f"{where}/{position}/axis", "A slicer's field has no axis. Remove `axis`.")
        found = _check_field(add, f"{where}/{position}", kind, level, tables)
        if found is None:
            return
        types.append(found)
    if kind == "hierarchy" and not _levels_fit(add, where, fields, tables):
        return
    scope = options.get("scope")
    if isinstance(scope, Mapping):
        ids = [page["id"] for page in spec.get("pages") or []]
        for position, page in enumerate(scope["pages"]):
            if page not in ids:
                add(
                    f"{path}/slicer/scope/pages/{position}",
                    f"There is no page with the id {page!r}."
                    + (f" Use: {', '.join(ids)}." if ids else " The dashboard has no `pages`."),
                )
    _check_filters(add, path, item, tables)
    if options.get("default") is not None:
        _check_default(add, f"{path}/slicer/default", options, fields, types, calendar)


def _check_field(add: Add, path: str, kind: str, level: Level, tables: Tables) -> str | None:
    """The type of a slicer's field, or None (with a problem) when it does not suit."""
    definition = tables.dimension(level.field)
    if definition is None:
        if tables.is_measure(level.field):
            add(path, f"{level.field!r} is a measure. A slicer selects values of a dimension.")
        else:
            add(path, _unknown(level.field, tables))
        return None
    found = definition.type
    if kind == "between" and found != "number":
        instead = "Use a date slicer" if found == "time" else "Use a list, dropdown or tiles slicer"
        add(path, f"{level.field!r} is {found}; a between slicer needs a number. {instead}.")
        return None
    if kind == "date" and found != "time":
        add(path, f"{level.field!r} is {found}; a date slicer needs a date field.")
        return None
    if kind in ("between", "date"):
        if level.grain is not None:
            add(f"{path}/grain", f"A {kind} slicer selects days and numbers, so has no grain.")
            return None
        return found
    if found != "time":
        if level.grain is not None:
            add(f"{path}/grain", "Only a time dimension can have a grain.")
            return None
        return found
    allowed = ", ".join(definition.grains)
    if level.grain is None:
        add(
            path,
            f"{level.field!r} is a date. Give it a grain to choose periods from, for example "
            f'{{"field": "{level.field}", "grain": "{_example_grain(definition.grains)}"}}, or '
            "use a date slicer for a range of days.",
        )
        return None
    if level.grain not in definition.grains:
        add(f"{path}/grain", f"{level.field!r} allows: {allowed}.")
        return None
    return found


def _example_grain(grains: Sequence[str]) -> str:
    return max(grains, key=lambda grain: GRAIN_SIZE.get(grain, 0)) if grains else "month"


def _unknown(ref: str, tables: Tables) -> str:
    known = [f"{table}.{name}" for table in tables for name in tables[table].dimensions]
    close = difflib.get_close_matches(ref, known, n=3, cutoff=0.6)
    hint = f" Did you mean {' or '.join(repr(c) for c in close)}?" if close else ""
    return f"{ref!r} is not a dimension of any table.{hint}"


def _levels_fit(add: Add, path: str, fields: Sequence[Level], tables: Tables) -> bool:
    for position, level in enumerate(fields):
        if level in fields[:position]:
            add(f"{path}/{position}", f"{level.field!r} is already a level of this hierarchy.")
            return False
        above = [other for other in fields[:position] if other.field == level.field]
        if above and GRAIN_SIZE[str(level.grain)] >= GRAIN_SIZE[str(above[-1].grain)]:
            add(
                f"{path}/{position}/grain",
                f"Put the longest period first: {level.grain} cannot be below {above[-1].grain}.",
            )
            return False
    if tables.reaches.base(table_of(level.field) for level in fields) is None:
        names = ", ".join(dict.fromkeys(repr(table_of(level.field)) for level in fields))
        add(
            path,
            f"The levels are in {names}, and none of these tables reaches the others through "
            "many-to-one relationships, so there is no list of which values go together. Use "
            "fields of one table, or of tables related that way.",
        )
        return False
    return True


def _check_filters(add: Add, path: str, item: Mapping[str, Any], tables: Tables) -> None:
    """A slicer's own filters limit the values it offers, so they are on fields its
    table can use, and not on measures."""
    bases = item_bases(item, tables)

    def check(where: str, ref: str) -> None:
        table = table_of(ref)
        reached = any(table == base or table in tables.grouping(base) for base in bases)
        if tables.dimension(ref) is None or not reached:
            add(f"{where}/field", f"{ref!r} is not a dimension that {bases[0]!r} can use.")

    for position, condition in enumerate(item.get("filters") or []):
        where = f"{path}/filters/{position}"
        if "or" not in condition:
            check(where, condition["field"])
            continue
        for i, alternative in enumerate(condition["or"]):
            for j, inner in enumerate(alternative):
                check(f"{where}/or/{i}/{j}", inner["field"])


def _check_default(
    add: Add,
    path: str,
    options: Mapping[str, Any],
    fields: Sequence[Level],
    types: Sequence[str],
    calendar: CalendarConfig,
) -> None:
    kind, default = options["type"], options["default"]
    if kind == "between":
        if "min" in default and "max" in default and default["min"] > default["max"]:
            add(path, "`min` is greater than `max`.")
        return
    if kind == "date":
        _check_default_range(add, path, options.get("dateMode", "between"), default)
        return
    listed = default
    if isinstance(default, Mapping):  # all but these
        path, listed = f"{path}/except", default["except"]
    if not options.get("multi", True) and (listed is not default or len(listed) > 1):
        add(path, "This slicer selects one value at a time (`multi` is false): give one.")
    paths = listed if kind == "hierarchy" else [[value] for value in listed]
    for index, chosen in enumerate(paths):
        if len(chosen) > len(fields):
            add(
                f"{path}/{index}",
                f"The path has {len(chosen)} values, but the hierarchy has {len(fields)} levels.",
            )
            continue
        for position, value in enumerate(chosen):
            where = f"{path}/{index}/{position}" if kind == "hierarchy" else f"{path}/{index}"
            wrong = _wrong_value(value, types[position], fields[position].grain, calendar)
            if wrong:
                add(where, wrong)


def _wrong_value(value: Any, kind: str, grain: str | None, calendar: CalendarConfig) -> str | None:
    if value is None:
        return None
    if kind == "number":
        number = isinstance(value, int | float) and not isinstance(value, bool)
        return None if number and math.isfinite(value) else f"Expected a number, got {value!r}."
    if kind == "boolean":
        return None if isinstance(value, bool) else f"Expected true or false, got {value!r}."
    if kind != "time":
        return None
    name = str(grain).replace("_", " ")
    day = parse_day(value)
    try:
        first = None if day is None else period_start(day, cast(Grain, grain), calendar)
    except (ValueError, OverflowError):
        first = None
    if first is None:
        return f"Name a {name} by its first day, such as 2025-07-01, not {value!r}."
    if first != day:
        return f"Name a {name} by its first day: {first.isoformat()}, not {value!r}."
    return None


def _check_default_range(add: Add, path: str, mode: str, default: Mapping[str, Any]) -> None:
    example = {
        "between": '{"from": "2025-07-01", "to": "2026-06-30"}',
        "relative": '{"relative": "this_fiscal_year"}',
        "before": '{"to": "2026-06-30"}',
        "after": '{"from": "2025-07-01"}',
    }[mode]
    wanted = {
        "between": {"from", "to"}, "relative": {"relative"}, "before": {"to"}, "after": {"from"},
    }[mode]  # fmt: skip
    if not set(default) <= wanted:
        add(path, f"A date slicer in {mode} mode has a default such as {example}.")
        return
    days: list[date] = []
    for end in ("from", "to"):
        if end in default:
            day = parse_day(default[end])
            if day is None:
                add(f"{path}/{end}", f"Expected a date such as 2026-01-31, got {default[end]!r}.")
                return
            days.append(day)
    if len(days) == 2 and days[0] > days[1]:
        add(path, "`from` is after `to`.")


def check_sync_groups(add: Add, spec: Mapping[str, Any]) -> None:
    """Slicers that share a selection must be able to: the same fields, the same kind of
    selection and the same default."""
    groups: dict[str, list[tuple[int, Mapping[str, Any]]]] = {}
    alone: dict[str, int] = {}
    for index, item in enumerate(spec["items"]):
        if slicers.is_slicer(item):
            group = slicers.options(item).get("syncGroup")
            if group is None:
                alone[item["id"]] = index
            else:
                groups.setdefault(group, []).append((index, item))
    for group, members in groups.items():
        first = members[0][1]
        if group in alone:
            add(
                f"/items/{members[0][0]}/slicer/syncGroup",
                f"{group!r} is the id of another slicer, which is not in this group. Use another "
                "name, or put that slicer in the group too.",
            )
        for index, item in members[1:]:
            path = f"/items/{index}/slicer"
            if slicers.levels(item) != slicers.levels(first) or (
                slicers.kind_of(item) != slicers.kind_of(first)
            ):
                add(
                    f"{path}/syncGroup",
                    f"The slicers {first['id']!r} and {item['id']!r} cannot share the selection "
                    f"{group!r}: they need the same fields and the same kind of slicer (list, "
                    "dropdown and tiles are one kind; a date slicer also needs the same mode).",
                )
                continue
            defaults = [slicers.options(member).get("default") for member in (first, item)]
            if None not in defaults and defaults[0] != defaults[1]:
                add(
                    f"{path}/default",
                    f"The slicers of the group {group!r} share one selection, so give them the "
                    f"same default as {first['id']!r}, or none.",
                )


# ---- Edit interactions ---------------------------------------------------------------


def check_matrix(add: Add, spec: Mapping[str, Any], manifests: Mapping[str, Manifest]) -> None:
    items = {item["id"]: item for item in spec["items"]}

    def can(name: str) -> str:
        return ", ".join(names(manifests, name))

    matrix = (spec.get("interactions") or {}).get("matrix") or {}
    for source, row in matrix.items():
        path = f"/interactions/matrix/{source}"
        if source not in items:
            add(path, f"There is no item with the id {source!r}.")
            continue
        item = items[source]
        if not slicers.is_slicer(item) and not interactions.can_cross_filter(item, manifests):
            add(
                path,
                f"{source!r} is a {item['visual']} visual, which does not filter other items. "
                f"Slicers do, and these visuals: {can('crossFilter')}.",
            )
            continue
        for target, how in row.items():
            where = f"{path}/{target}"
            if target not in items:
                add(where, f"There is no item with the id {target!r}.")
            elif target == source:
                add(where, "An item does not react to itself. Remove this.")
            elif how == interactions.HIGHLIGHT and not interactions.capability(
                items[target], manifests, "highlight"
            ):
                add(
                    where,
                    f"{target!r} is a {items[target]['visual']} visual, which cannot highlight. "
                    f"Use filter or none. These visuals can: {can('highlight')}.",
                )


# ---- warnings ------------------------------------------------------------------------


ON = {"enabled": True}  # the built-in visuals, which have no `package`


def warnings(
    spec: Mapping[str, Any], manifests: Mapping[str, Manifest], tables: Tables
) -> list[Problem]:
    """What can be saved but may not do what was meant: an imported visual that is switched
    off, a filter or a slicer that the model relates to nothing, a filter for no visual (the
    one it was for is gone), and filter targets it does not relate."""
    found: list[Problem] = []
    for index, item in enumerate(spec["items"]):
        manifest = manifest_of(item, manifests)
        if slicers.is_slicer(item) or (manifest and manifest.get("package", ON)["enabled"]):
            continue
        name = " ".join(filter(None, (item["visual"], item.get("visualVersion"))))
        why = f"An admin has switched {name} off" if manifest else f"{name} is not installed"
        path = f"/items/{index}/visual"
        found.append({"path": path, "message": f"{why}, so {item['id']!r} shows nothing."})
    shown = {
        item["id"]: item_blocks(item, tables)
        for item in spec["items"]
        if slicers.is_slicer(item) or (manifest_of(item, manifests) or {}).get("roles")
    }
    visuals = [item for item in spec["items"] if item["id"] in shown]
    for index, control in enumerate(spec.get("filters") or []):
        name, ref = control.get("label") or control["id"], control["field"]
        listed = control.get("targets")
        wanted = [i for i in visuals if listed is None or i["id"] in listed]
        missed = [i["id"] for i in wanted if not tables.related(shown[i["id"]], [ref])]
        drawn = [i["id"] for i in wanted if not slicers.is_slicer(i)]
        if not wanted and any(not slicers.is_slicer(i) for i in visuals):
            found.append(
                {
                    "path": f"/filters/{index}/targets",
                    "message": f"The filter {name!r} applies to no visual, so it filters nothing.",
                }
            )
        elif drawn and set(drawn) <= set(missed):
            found.append(
                {
                    "path": f"/filters/{index}",
                    "message": f"The filter {name!r} filters no visual: the model does not relate "
                    f"{ref!r} to what any of those it is for shows.",
                }
            )
        elif listed is not None and missed:
            found.append(
                {
                    "path": f"/filters/{index}/targets",
                    "message": f"The filter {name!r} does not filter {', '.join(missed)}: the "
                    f"model does not relate {ref!r} to what they show.",
                }
            )
    reactions = interactions.effects(spec, manifests, tables)
    for index, item in enumerate(spec["items"]):
        if not slicers.is_slicer(item):
            continue
        others = [
            how
            for target, how in reactions.get(item["id"], {}).items()
            if not any(v["id"] == target and slicers.is_slicer(v) for v in visuals)
        ]
        if others and all(how == interactions.UNRELATED for how in others):
            refs = " and ".join(dict.fromkeys(level.field for level in slicers.levels(item)))
            found.append(
                {
                    "path": f"/items/{index}",
                    "message": f"The slicer {item.get('title') or item['id']!r} filters no visual: "
                    f"the model does not relate {refs} to what any within its scope shows.",
                }
            )
    return found
