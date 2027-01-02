"""What an exported dashboard needs to answer on its own, tile by tile (ADR-044).

The file has no model and no SQL. So everything the server works out from them when a
dashboard is open is worked out here once, for every tile, slicer and filter:

- what can filter it, and how (`interactions.reaching`);
- the cubes that hold its data (`opsis.semantic.cube`): its own fields, and those of
  everything that can filter it, at the coarsest grain of dates that will do;
- how its measures, limits and comparison are worked out from them.

A cube has each row once. So what counts a row for several values of a field (ADR-052)
stays as it is now: a tile that is grouped that way, or that something in the file could
filter through a many-to-many relationship.

What a person chose to keep as it is now ("fixed") is applied here, in SQL, like a tile's
own filters, and is not in the cubes. That is how a file that is too big is made smaller.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from opsis.dashboards import interactions, slicers
from opsis.dashboards import spec as specs
from opsis.dashboards.interactions import FILTER, Reaching
from opsis.dashboards.manifests import Manifest, can, manifest_of
from opsis.dashboards.tables import (
    Tables,
    bound_fields,
    filter_fields,
    item_bases,
    item_blocks,
    table_of,
)
from opsis.errors import ApiError
from opsis.exports.formulas import NotOffline, tree_of
from opsis.semantic.calendar import CalendarConfig
from opsis.semantic.cube import Need, Reader, Shape
from opsis.services.query import column_dict

Item = Mapping[str, Any]
Filter = dict[str, Any]
Reason = tuple[str, str]  # who wants a field: ("own" | "control" | "slicer" | "item", its id)

MONTHS = {"month", "fiscal_month"}


@dataclass(frozen=True)
class Keep:
    """What a person keeps as it is now, to make the file smaller."""

    controls: frozenset[str] = frozenset()  # of the filter bar, by id
    slicers: frozenset[str] = frozenset()  # by what their selection is kept under
    items: frozenset[str] = frozenset()  # tiles: they react to nothing, and filter nothing


@dataclass
class Part:
    """A tile, a slicer or a filter of the file."""

    kind: str  # "tile", "slicer" or "control"
    id: str
    file: dict[str, Any] = field(default_factory=dict)  # what the engine is told of it
    shapes: list[Shape] = field(default_factory=list)
    cubes: list[int] = field(default_factory=list)  # which of the plan's, for each shape
    why: dict[str, list[Reason]] = field(default_factory=dict)  # by field
    still: str | None = None  # why it only shows what it shows now


@dataclass
class Plan:
    spec: Mapping[str, Any]
    state: Mapping[str, Any]
    parts: list[Part]
    keep: Keep
    shapes: list[Shape]  # the cubes to make
    fields: dict[str, dict[str, Any]]  # what the engine is told of each field


# ---- grains --------------------------------------------------------------------------


def common_grain(grains: Iterable[str]) -> str:
    """The coarsest grain of dates that all of these can be made of."""
    found = {"month" if grain in MONTHS else grain for grain in grains}
    if len(found) == 1:
        return next(iter(found))
    if found <= {"quarter", "year"}:
        return "quarter"
    if found <= {"fiscal_quarter", "fiscal_year"}:
        return "fiscal_quarter"
    return "day" if found & {"day", "week"} else "month"


def answers(base: str | None, grain: str | None) -> bool:
    """Whether dates kept by `base` (None: the value itself) can be shown by `grain`."""
    return (
        base == grain or base is None or (grain is not None and common_grain([base, grain]) == base)
    )


# ---- which cubes ---------------------------------------------------------------------


def holds(one: Shape, other: Shape) -> bool:
    """Whether a cube of the shape `one` can stand in for `other`."""
    if (one.block, one.fixed, one.inner) != (other.block, other.fixed, other.inner):
        return False
    if not set(other.measures) <= set(one.measures):
        return False
    have = {need.ref: need for need in one.needs}
    for need in other.needs:
        found = have.get(need.ref)
        if found is None or not answers(found.grain, need.grain):
            return False
        if found.strict != need.strict or (found.chosen_in and found != need):
            return False
    for bound in other.bounds:
        found = have.get(bound.ref)
        if found is None or found.chosen_in or not answers(found.grain, bound.grain):
            return False
    # An inner join to a field that only `one` shows leaves rows out.
    wanted = {need.ref for need in other.needs}
    return not any(need.strict and need.ref not in wanted for need in one.needs)


def shared(shapes: Sequence[Shape]) -> tuple[list[Shape], list[int]]:
    """The cubes that answer all of these, and for each of these which one. Cubes with the
    same fields are one, with the measures of both. And one that another holds is left out."""
    together: dict[Any, Shape] = {}
    for shape in shapes:
        known = together.get(shape.key)
        together[shape.key] = shape if known is None else replace(
            known,
            measures=tuple(sorted({*known.measures, *shape.measures})),
            bounds=tuple(sorted({*known.bounds, *shape.bounds}, key=lambda need: need.ref)),
        )  # fmt: skip
    kept: list[Shape] = []
    place: dict[Any, int] = {}
    # The widest first, as it may hold others. In an order that is always the same.
    for key, shape in sorted(
        together.items(), key=lambda entry: (-len(entry[1].needs), repr(entry[0]))
    ):
        found = next((i for i, one in enumerate(kept) if holds(one, shape)), None)
        if found is None:
            kept.append(shape)
            found = len(kept) - 1
        place[key] = found
    return kept, [place[shape.key] for shape in shapes]


# ---- the plan ------------------------------------------------------------------------


class Planner:
    def __init__(
        self,
        spec: Mapping[str, Any],
        known: Mapping[str, Manifest],
        tables: Tables,
        reader: Reader,
        keep: Keep,
        max_rows: int,
    ) -> None:
        self.spec, self.known, self.tables, self.reader = spec, known, tables, reader
        self.keep, self.max_rows = keep, max_rows
        self.calendar: CalendarConfig = reader.calendar
        self.today: date = reader.today
        self.items = {item["id"]: item for item in spec["items"]}
        self.controls = {control["id"]: control for control in spec.get("filters") or []}
        self.by_key: dict[str, list[Item]] = {}
        for slicer in slicers.slicers(spec):
            self.by_key.setdefault(slicers.selection_key(slicer), []).append(slicer)

    def plan(self, state: Mapping[str, Any]) -> Plan:
        self.state = self._cleaned(state)
        self.selected = slicers.selections(self.spec, self.state)
        tiles = [
            (item, self._tile(item)) for item in self.spec["items"] if not slicers.is_slicer(item)
        ]
        # What a tile that stays as it is shows cannot be chosen from.
        self.still = {part.id for _, part in tiles if part.still is not None}
        for part in [p for item, p in tiles if p.still is None and self._chosen_through_many(item)]:
            part.still = "several"
        self.still = {part.id for _, part in tiles if part.still is not None}
        for item, part in tiles:
            if part.still is None:
                self._data(item, part)
        parts = [part for _, part in tiles]
        parts += [self._slicer(slicer) for slicer in slicers.slicers(self.spec)]
        parts += [self._options(control) for control in self.controls.values()]
        shapes = [shape for part in parts for shape in part.shapes]
        kept, places = shared(shapes)
        left = iter(places)
        for part in parts:
            part.cubes = [next(left) for _ in part.shapes]
            part.file["cubes"] = part.cubes
        return Plan(self.spec, self.state, parts, self.keep, kept, self._fields())

    def _fields(self) -> dict[str, dict[str, Any]]:
        """Those that a condition can be on, each with its type."""
        refs = {control["field"] for control in self.controls.values()}
        refs |= {ref for item in self.items.values() for ref, _ in bound_fields(item)}
        found = {ref: self.tables.dimension(ref) for ref in sorted(refs)}
        return {ref: {"type": dim.type} for ref, dim in found.items() if dim is not None}

    def _cleaned(self, state: Mapping[str, Any]) -> dict[str, Any]:
        """What is chosen, without what an old link may have: a filter, slicer or tile that
        is gone, or a field a tile does not show."""
        given = interactions.view_state(state)
        crossing = bool((self.spec.get("interactions") or {}).get("crossFilter"))
        pages = [page["id"] for page in self.spec.get("pages") or []]
        cleaned = {
            "filters": {k: v for k, v in given["filters"].items() if k in self.controls},
            "slicers": {k: v for k, v in given["slicers"].items() if k in self.by_key},
            "cross": [
                {**entry, "label": str(entry.get("label") or "")}
                for entry in given["cross"]
                if crossing and entry["values"] and self._can_choose(entry)
            ],
            "grains": {
                key: grain
                for key, grain in given["grains"].items()
                if key in self.items and isinstance(grain, str) and self._drills(self.items[key])
            },
        }
        return {**cleaned, "page": state["page"]} if state.get("page") in pages else cleaned

    def _can_choose(self, entry: Mapping[str, Any]) -> bool:
        source = self.items.get(str(entry.get("source")))
        return (
            source is not None
            and interactions.can_cross_filter(source, self.known)
            and entry["field"] in interactions.selectable_fields(source, self.tables)
        )

    def _drills(self, item: Item) -> bool:
        manifest = manifest_of(item, self.known)
        shows_dates = any(grain is not None for _, grain in bound_fields(item))
        return shows_dates and manifest is not None and can(manifest, "drill")

    # ---- a tile --------------------------------------------------------------------

    def _own(self, item: Item, manifest: Manifest) -> dict[str, Any] | None:
        """The query of a tile with nothing chosen in the dashboard."""
        alone = {**self.spec, "filters": [], "items": [item], "interactions": {}}
        return specs.item_query(alone, item, manifest, self.tables, None, calendar=self.calendar)

    def _tile(self, item: Item) -> Part:
        """What the engine is told of how to show a tile, or why it stays as it is."""
        part = Part("tile", item["id"])
        manifest = manifest_of(item, self.known)
        if manifest is None:
            part.still = "missing"
            return part
        if item["id"] in self.keep.items:
            part.still = "kept"
            return part
        query = None
        try:
            query = self._own(item, manifest)
            if query is None:
                part.still = "empty"
                return part
            columns = self.reader.columns(query, self.max_rows)
            trees = self._measures(query)
        except ApiError:
            part.still = "error"  # it shows the same message
            return part
        except NotOffline as exc:
            part.still = f"formula: {exc}"
            return part
        if self._grouped_across(item, query):
            part.still = "several"
            return part
        groups = [[ref, None] for ref in query.get("dimensions") or []]
        time = query.get("timeDimension")
        if time is not None:
            groups.append([time["field"], time["grain"]])
            definition = self.tables.dimension(time["field"])
            if self._drills(item) and definition is not None:
                part.file["grains"] = list(definition.grains)
        part.file |= {
            "groups": groups,
            "measures": [[ref, trees[ref]] for ref in query.get("measures") or []],
            "columns": [column_dict(column) for column in columns],
            "limit": min(int(query["limit"]), self.max_rows),
        }
        having = [
            [trees[one["field"]], {key: one[key] for key in ("op", "values") if key in one}]
            for one in query.get("filters") or []
            if one.get("field") in trees
        ]
        if having:
            part.file["having"] = having
        if query.get("sort"):
            part.file["sort"] = query["sort"]
        return part

    def _grouped_across(self, item: Item, query: Mapping[str, Any]) -> bool:
        """Whether a row of a tile may count for several values of a field it is grouped by."""
        blocks, reaches = item_blocks(item, self.tables), self.tables.reaches
        fields = [*(query.get("dimensions") or [])]
        if query.get("timeDimension") is not None:
            fields.append(query["timeDimension"]["field"])
        return any(reaches.across(block, table_of(ref)) for block in blocks for ref in fields)

    def _chosen_through_many(self, item: Item) -> bool:
        """Whether something in the file can filter a tile through a many-to-many
        relationship. What is kept as it is now cannot, as nobody can choose it."""
        reach = interactions.reaching(self.spec, item, self.tables, self.known)
        refs = [
            self.controls[name]["field"]
            for name in reach.controls
            if name not in self.keep.controls
        ]
        for key, (slicer, _) in reach.slicers.items():
            if key not in self.keep.slicers:
                refs += [level.field for level in slicers.levels(slicer)]
        for source, (_, fields) in reach.visuals.items():
            if source not in self.still:
                refs += fields
        return self._through_many(item, refs)

    def _through_many(self, item: Item, refs: Iterable[str]) -> bool:
        blocks, reaches = item_blocks(item, self.tables), self.tables.reaches
        return any(reaches.through_many(block, table_of(ref)) for block in blocks for ref in refs)

    def _measures(self, query: Mapping[str, Any]) -> dict[str, Any]:
        """The formula of each measure a query shows or filters by."""
        filters = [one for one in query.get("filters") or [] if "field" in one]
        refs = [*(query.get("measures") or [])]
        refs += [one["field"] for one in filters if self.tables.is_measure(one["field"])]
        compared = {one["field"] for one in filters if one.get("values")}
        sources = self.reader.workspace.sources
        found = {}
        for ref in dict.fromkeys(refs):
            try:
                found[ref] = tree_of(ref, sources, number=ref in compared)
            except NotOffline as exc:
                raise NotOffline(f"{ref} {exc}") from None
        return found

    def _data(self, item: Item, part: Part) -> None:
        """The cubes of a tile, and what can filter it."""
        manifest = manifest_of(item, self.known)
        assert manifest is not None
        query = self._own(item, manifest)
        assert query is not None
        reach = interactions.reaching(self.spec, item, self.tables, self.known)
        fields = _Fields(self, days=self._compares(item, manifest) is not None)
        for ref in query.get("dimensions") or []:
            fields.add(ref, None, ("own", ""))
        time = query.get("timeDimension")
        if time is not None:
            fields.add(
                time["field"], "day" if "grains" in part.file else time["grain"], ("own", "")
            )
        fixed = [*query.get("filters", []), *self._reached(reach, part, fields)]
        for source, (how, refs) in reach.visuals.items():
            chosen = [one for one in self.state["cross"] if one["source"] == source]
            if source in self.still and (how == FILTER or not chosen):
                fixed += [
                    {"field": one["field"], "op": "in", "values": one["values"]}
                    for one in chosen
                    if one["field"] in refs
                ]
                continue
            part.file.setdefault("visuals", {})[source] = [how, list(refs)]
            for ref in refs:
                values = [value for one in chosen if one["field"] == ref for value in one["values"]]
                fields.add(ref, None, ("item", source), self._shown_in(source), values)
        fixed = self._compared(item, manifest, query, fixed, part, fields)
        self._read(part, {**query, "filters": fixed}, fields)

    def _reached(self, reach: Reaching, part: Part, fields: _Fields) -> list[Filter]:
        """Tell the engine which filters and slicers reach a part, and want their fields.
        Returns the conditions of those that are kept as they are now."""
        fixed: list[Filter] = []
        part.file["controls"] = list(reach.controls)
        part.file["slicers"] = {key: [s["id"], how] for key, (s, how) in reach.slicers.items()}
        for name in reach.controls:
            control = self.controls[name]
            if name in self.keep.controls:
                fixed += self._control_now(control)
            else:
                grain = "day" if control["type"] == "dateRange" else None
                fields.add(control["field"], grain, ("control", name))
        for key, (slicer, how) in reach.slicers.items():
            if key in self.keep.slicers:
                now = slicers.conditions(slicer, self.selected[key], self.tables, self.calendar)
                if how == FILTER or not now:
                    fixed += now
                    continue
            dates = slicers.options(slicer)["type"] == "date"
            sources = self._offered_in(key)
            for depth, level in enumerate(slicers.levels(slicer)):
                grain = "day" if dates else level.grain
                listed = sources if level.grain is None and sources is not None else None
                values = _listed(self.selected[key], depth) if listed is not None else []
                fields.add(level.field, grain, ("slicer", slicer["id"]), listed, values)
        return fixed

    def _control_now(self, control: Mapping[str, Any]) -> list[Filter]:
        chosen = self.state["filters"]
        value = chosen[control["id"]] if control["id"] in chosen else control.get("default")
        condition = interactions.filter_condition(control, value)
        return [condition] if condition is not None else []

    # ---- values nobody could choose ------------------------------------------------

    def _shown_in(self, source: str) -> list[dict[str, Any]] | None:
        """Queries for what a tile can show, when it has filters of its own."""
        item = self.items[source]
        if not item.get("filters") and not item.get("segments"):
            return None
        manifest = manifest_of(item, self.known)
        query = self._own(item, manifest) if manifest is not None else None
        return None if query is None else [_plain(query)]

    def _offered_in(self, key: str) -> list[dict[str, Any]] | None:
        """Queries for what the slicers that share a selection can offer, when each of them
        lists values and has filters of its own."""
        found = []
        for slicer in self.by_key[key]:
            bases = item_bases(slicer, self.tables)
            listing = slicers.options(slicer)["type"] not in ("between", "date")
            if not slicer.get("filters") or not listing or not bases:
                return None
            if self._spread(slicer):
                return None
            found.append({"dataset": bases[0], "filters": slicer["filters"]})
        return found

    # ---- a KPI's comparison --------------------------------------------------------

    def _compares(self, item: Item, manifest: Manifest) -> str | None:
        """The period a KPI compares with. An imported visual may have an option of this
        name too."""
        mode = None if "package" in manifest else (item.get("config") or {}).get("comparison")
        return mode if mode in ("previous_period", "previous_year") else None

    def _compared(
        self,
        item: Item,
        manifest: Manifest,
        query: Mapping[str, Any],
        fixed: list[Filter],
        part: Part,
        fields: _Fields,
    ) -> list[Filter]:
        """A KPI that compares with the period before needs the days before it too. So its
        own dates are left to the engine, and the cube has the days both could take."""
        mode = self._compares(item, manifest)
        if mode is None:
            return fixed
        own = query.get("filters") or []
        part.file["comparison"] = {
            "mode": mode,
            "apart": filter_fields([f for f in own if "or" in f]),
        }
        first = next((one for one in fixed if one.get("op") == "in_range"), None)
        if first is None:
            return fixed
        ref = first["field"]
        days = [one for one in fixed if one.get("op") == "in_range" and one["field"] == ref]
        part.file["comparison"] |= {
            "field": ref,
            "ranges": [one["range"] for one in own if one in days],
        }
        fields.add(ref, "day", ("own", ""))
        rest = [one for one in fixed if one not in days]
        made = specs.comparison_query({"filters": days}, mode, self.calendar, self.today)
        if made is None:  # no beginning or no end: any day before may be asked for
            return rest
        found = [specs.days_of(one["range"], self.calendar, self.today) for one in days]
        last = min(ends[1] for ends in found if ends is not None and ends[1] is not None)
        days_kept = {"from": made[1]["from"], "to": last.isoformat()}
        return [*rest, {"field": ref, "op": "in_range", "range": days_kept}]

    # ---- slicers and filters -------------------------------------------------------

    def _slicer(self, slicer: Item) -> Part:
        """What a slicer offers: its values, or the lowest and the highest."""
        part = Part("slicer", slicer["id"])
        bases = item_bases(slicer, self.tables)
        levels = slicers.levels(slicer)
        if not levels:
            part.still = "empty"
            return part
        if not bases or any(self.tables.dimension(level.field) is None for level in levels):
            part.still = "error"
            return part
        try:
            named = [{"dataset": bases[0], "dimensions": [ref]} for ref, _ in levels]
            columns = [self.reader.columns(query, self.max_rows)[0] for query in named]
        except ApiError:
            part.still = "error"
            return part
        part.file["labels"] = [column.label for column in columns]
        if slicers.selection_key(slicer) in self.keep.slicers:
            part.still = "kept"
            return part
        if self._spread(slicer):
            part.still = "several"  # it goes on offering what it offers now
            return part
        reach = self._narrowing(slicer)
        fields = _Fields(self)
        fixed = [*(slicer.get("filters") or []), *self._reached(reach, part, fields)]
        bounds: tuple[Need, ...] = ()
        if slicers.options(slicer)["type"] in ("between", "date"):
            bounds = (fields.bound(levels[0].field),)
            part.why[levels[0].field] = [("own", "")]
        else:
            for level in levels:
                fields.add(level.field, level.grain, ("own", ""))
        try:
            self._read(part, {"dataset": bases[0], "filters": fixed}, fields, bounds)
        except ApiError:
            part.still = "error"
        return part

    def _spread(self, slicer: Item) -> bool:
        """Whether a row may have several values of a field that a slicer lists."""
        reaches, blocks = self.tables.reaches, item_blocks(slicer, self.tables)
        tables = [table_of(level.field) for level in slicers.levels(slicer)]
        return any(reaches.across(block, table) for block in blocks for table in tables)

    def _narrowing(self, slicer: Item) -> Reaching:
        """What can narrow what a slicer offers. In a file, nothing does so through a
        many-to-many relationship: it then offers more, and none of it is wrong."""
        found = interactions.reaching(self.spec, slicer, self.tables, self.known)
        return replace(
            found,
            controls=tuple(
                name
                for name in found.controls
                if name in self.keep.controls
                or not self._through_many(slicer, [self.controls[name]["field"]])
            ),
            slicers={
                key: (one, how)
                for key, (one, how) in found.slicers.items()
                if key in self.keep.slicers
                or not self._through_many(slicer, [level.field for level in slicers.levels(one)])
            },
        )

    def _options(self, control: Mapping[str, Any]) -> Part:
        """What a filter of the filter bar lists. Nothing else that is chosen narrows it, so
        it needs no data but the answer there is now."""
        part = Part("control", control["id"])
        if control["type"] not in ("select", "multiSelect"):
            part.still = "empty"  # nothing to list
        elif control["id"] in self.keep.controls:
            part.still = "kept"
        return part

    def _read(
        self,
        part: Part,
        query: Mapping[str, Any],
        fields: _Fields,
        bounds: tuple[Need, ...] = (),
    ) -> None:
        """Find the cubes of a query. One that cannot be read leaves the part as it is."""
        asked = {key: value for key, value in query.items() if value or key == "dataset"}
        part.why = {**part.why, **fields.why}
        try:
            shapes = self.reader.shapes(asked, fields.needs(asked))
        except ApiError:
            if part.kind != "tile":
                raise
            part.still = "error"
            return
        part.shapes = [replace(shape, bounds=bounds) for shape in shapes] if bounds else shapes


class _Fields:
    """The fields a part wants, each once, with what wants it. With `days`, no date is kept
    by a longer period than its day."""

    def __init__(self, planner: Planner, *, days: bool = False) -> None:
        self.planner, self.days = planner, days
        self.grains: dict[str, set[str | None]] = {}
        self.why: dict[str, list[Reason]] = {}
        # What a field's values can be chosen from. None: from any.
        self.listed: dict[str, dict[str, None] | None] = {}
        self.chosen: dict[str, dict[str, None]] = {}

    def add(
        self,
        ref: str,
        grain: str | None,
        why: Reason,
        listed: Sequence[Mapping[str, Any]] | None = None,
        chosen: Iterable[Any] = (),
    ) -> None:
        if grain is not None and self.days:
            grain = "day"
        self.grains.setdefault(ref, set()).add(grain or self._whole_days(ref))
        self.why.setdefault(ref, []).append(why)
        known = self.listed.setdefault(ref, {})
        if listed is None or known is None:
            self.listed[ref] = None
        else:
            known.update(dict.fromkeys(json.dumps(one, sort_keys=True) for one in listed))
        self.chosen.setdefault(ref, {}).update(dict.fromkeys(json.dumps(one) for one in chosen))

    def bound(self, ref: str) -> Need:
        dim = self.planner.tables.dimension(ref)
        return Need(ref, "day" if dim is not None and dim.type == "time" else None)

    def _whole_days(self, ref: str) -> str | None:
        """The value of a date is its day. One with a time of day is a value of its own."""
        return "day" if self.planner.reader.is_date(ref) else None

    def needs(self, query: Mapping[str, Any]) -> list[Need]:
        return [
            Need(
                ref,
                None if None in grains else common_grain(g for g in grains if g is not None),
                *self._limits(ref, query),
            )
            for ref, grains in self.grains.items()
        ]

    def _limits(
        self, ref: str, query: Mapping[str, Any]
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """What the values are chosen from, when that leaves any of them out."""
        listed = self.listed[ref]
        if not listed:
            return (), ()
        own = _plain(query)
        for text in listed:
            # The same rows: what one shows is what the other has.
            other = json.loads(text)
            if all(own.get(key) == other.get(key) for key in ("filters", "segments", "dataset")):
                return (), ()
        return tuple(sorted(listed)), tuple(sorted(self.chosen[ref]))


def _plain(query: Mapping[str, Any]) -> dict[str, Any]:
    """A query without what only changes how its answer is shown."""
    kept = ("dataset", "dimensions", "timeDimension", "measures", "filters", "segments")
    return {key: query[key] for key in kept if query.get(key)}


def _listed(selected: Any, depth: int) -> Iterator[Any]:
    """The values a slicer's selection names at a level, those it leaves out included."""
    entries = selected.get("except") if isinstance(selected, Mapping) else selected
    for entry in entries if isinstance(entries, list) else []:
        path = entry if isinstance(entry, list) else [entry]
        if depth < len(path) and isinstance(path[depth], str | int | float | bool):
            yield path[depth]
