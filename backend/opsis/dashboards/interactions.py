"""Which items each filter, slicer and selection filters, and how (ADR-033, ADR-041).

A source is a slicer, or a visual that cross-filters (a value is clicked in it). It
filters another item, the target, when:

1. the target is within its reach: a slicer's scope (its page, some pages or all of
   them), or for a selection in a visual the page it was made on;
2. Edit interactions (`interactions.matrix`) does not say `none` for the pair;
3. the model relates the source's field to the target's query (`semantic.reach`).

`highlight` in the matrix keeps the target whole and picks out the selected part, where
its visual can draw that. A slicer is filtered like any item by the filter bar and the
other slicers, which narrows the values it offers, but not by selections in visuals.

The filter bar's controls keep their `targets`: the items listed, or every item. The
server works all of this out for every query. The browser only sends what is selected.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from opsis.dashboards import slicers
from opsis.dashboards.manifests import Manifest, can, manifest_of
from opsis.dashboards.tables import Tables, bound_fields, item_blocks
from opsis.semantic.calendar import CalendarConfig
from opsis.semantic.reach import Block

FILTER, HIGHLIGHT, NONE = "filter", "highlight", "none"
UNRELATED = "unrelated"  # in `effects`: the model relates the field to nothing it shows

Item = Mapping[str, Any]
Filter = dict[str, Any]


def capability(item: Item, manifests: Mapping[str, Manifest], name: str) -> bool:
    return can(manifest_of(item, manifests), name)


def can_cross_filter(item: Item, manifests: Mapping[str, Manifest]) -> bool:
    return not slicers.is_slicer(item) and capability(item, manifests, "crossFilter")


def selectable_fields(item: Item, tables: Tables) -> list[str]:
    """The fields a click in a visual can select a value of: its dimensions, but not a
    date shown by period."""
    return list(
        dict.fromkeys(
            ref
            for ref, grain in bound_fields(item)
            if grain is None and tables.dimension(ref) is not None
        )
    )


def reaction(spec: Mapping[str, Any], source: str, target: str) -> str:
    """What Edit interactions says a target does: `filter` when it says nothing."""
    matrix = (spec.get("interactions") or {}).get("matrix") or {}
    return str((matrix.get(source) or {}).get(target, FILTER))


def within_reach(source: Item, target: Item) -> bool:
    """Whether the target is on a page the source can filter (step 1)."""
    if source["id"] == target["id"]:
        return False
    page = target.get("page")
    if slicers.is_slicer(source):
        scope = slicers.options(source).get("scope", "page")
        if isinstance(scope, Mapping):
            return page in scope["pages"]
        if scope == "dashboard":
            return True
    return bool(source.get("page") == page)


def _date_range(value: Any) -> Filter | None:
    """A date range of the filter bar as a query takes it, or None when it is empty. An
    end that is not filled in yet counts as open."""
    if not isinstance(value, Mapping):
        return None
    if value.get("relative"):
        return None if value["relative"] == "all_time" else {"relative": value["relative"]}
    ends = {end: value[end] for end in ("from", "to") if value.get(end)}
    return ends or None


def filter_condition(control: Mapping[str, Any], value: Any) -> Filter | None:
    """The semantic filter for one control of the filter bar and its current value."""
    ref, kind = control["field"], control["type"]
    if value is None or value == "" or value == []:
        return None
    if kind == "dateRange":
        days = _date_range(value)
        return {"field": ref, "op": "in_range", "range": days} if days else None
    if kind == "multiSelect":
        return {"field": ref, "op": "in", "values": value if isinstance(value, list) else [value]}
    if kind == "select":
        return {"field": ref, "op": "eq", "values": [value]}
    return {"field": ref, "op": "contains", "values": [str(value)]}


def view_state(state: Any) -> dict[str, Any]:
    """What a viewer has done, in its right shape whatever was sent (a link can carry
    anything): {"filters", "slicers", "grains"}, each by id, and "cross", a list of
    {"field", "values", "source"}."""
    given = state if isinstance(state, Mapping) else {}
    result: dict[str, Any] = {
        key: dict(given[key]) if isinstance(given.get(key), Mapping) else {}
        for key in ("filters", "slicers", "grains")
    }
    cross = given.get("cross")
    result["cross"] = [
        dict(entry)
        for entry in (cross if isinstance(cross, list) else [])
        if isinstance(entry, Mapping)
        and isinstance(entry.get("field"), str)
        and isinstance(entry.get("values"), list)
    ]
    return result


@dataclass
class Applied:
    """The conditions on an item: those it is filtered by, and those that pick out the
    part it highlights."""

    filters: list[Filter] = field(default_factory=list)
    highlights: list[Filter] = field(default_factory=list)

    def add(self, how: str, conditions: Sequence[Filter]) -> None:
        (self.highlights if how == HIGHLIGHT else self.filters).extend(conditions)


def applied(
    spec: Mapping[str, Any],
    target: Item,
    tables: Tables,
    state: Mapping[str, Any],
    calendar: CalendarConfig,
    *,
    highlights: bool = False,
) -> Applied:
    """What the filter bar, the slicers and the selections put on an item. Without
    `highlights` (its visual cannot draw one), a highlight filters it instead."""
    result = Applied()
    blocks = item_blocks(target, tables)
    values = state.get("filters") or {}
    for control in spec.get("filters") or []:
        if targets_item(control, target, blocks, tables):
            chosen = control["id"] in values
            value = values[control["id"]] if chosen else control.get("default")
            condition = filter_condition(control, value)
            if condition is not None:
                result.add(FILTER, [condition])

    selected = slicers.selections(spec, state)
    for key, (slicer, how) in _slicers_on(spec, target, blocks, tables).items():
        how = how if highlights else FILTER
        result.add(how, slicers.conditions(slicer, selected[key], tables, calendar))

    if (spec.get("interactions") or {}).get("crossFilter") and not slicers.is_slicer(target):
        items = {item["id"]: item for item in spec["items"]}
        for cross in state.get("cross") or []:
            source = items.get(cross.get("source"))
            if cross.get("source") == target["id"] or not cross.get("values"):
                continue
            if source is not None and not within_reach(source, target):
                continue
            how = reaction(spec, str(cross.get("source")), target["id"])
            if how == NONE or not tables.related(blocks, [cross["field"]]):
                continue
            condition = {"field": cross["field"], "op": "in", "values": cross["values"]}
            result.add(how if highlights else FILTER, [condition])
    return result


@dataclass(frozen=True)
class Reaching:
    """What can filter an item (or highlight a part of it), whatever is selected."""

    controls: tuple[str, ...] = ()  # of the filter bar
    # The slicer and how the item reacts, by what its selection is kept under.
    slicers: Mapping[str, tuple[Item, str]] = field(default_factory=dict)
    # The fields a click in another visual can filter it by, and how, by that item's id.
    visuals: Mapping[str, tuple[str, tuple[str, ...]]] = field(default_factory=dict)


def reaching(
    spec: Mapping[str, Any], target: Item, tables: Tables, manifests: Mapping[str, Manifest]
) -> Reaching:
    """What `applied` would put conditions on an item for, if something were selected in
    it. An exported file has no model, so it is told this (ADR-044)."""
    blocks = item_blocks(target, tables)
    highlights = capability(target, manifests, "highlight")
    visuals: dict[str, tuple[str, tuple[str, ...]]] = {}
    if (spec.get("interactions") or {}).get("crossFilter") and not slicers.is_slicer(target):
        for source in spec["items"]:
            how = reaction(spec, source["id"], target["id"])
            if how == NONE or not within_reach(source, target):
                continue
            if not can_cross_filter(source, manifests):
                continue
            fields = [
                ref for ref in selectable_fields(source, tables) if tables.related(blocks, [ref])
            ]
            if fields:
                visuals[source["id"]] = (how if highlights else FILTER, tuple(fields))
    return Reaching(
        tuple(
            control["id"]
            for control in spec.get("filters") or []
            if targets_item(control, target, blocks, tables)
        ),
        {
            key: (slicer, how if highlights else FILTER)
            for key, (slicer, how) in _slicers_on(spec, target, blocks, tables).items()
        },
        visuals,
    )


def targets_item(
    control: Mapping[str, Any], target: Item, blocks: Sequence[Block], tables: Tables
) -> bool:
    """Whether a control of the filter bar applies to an item."""
    listed = control.get("targets")
    if listed is not None and target["id"] not in listed:
        return False
    return tables.related(blocks, [control["field"]])


def slicer_filters(
    spec: Mapping[str, Any],
    slicer: Item,
    target: Item,
    blocks: Sequence[Block],
    tables: Tables,
) -> bool:
    """Whether a slicer filters (or highlights) an item. Slicers that share a selection
    do not narrow each other."""
    if not within_reach(slicer, target) or reaction(spec, slicer["id"], target["id"]) == NONE:
        return False
    if slicers.is_slicer(target) and (
        slicers.selection_key(slicer) == slicers.selection_key(target)
    ):
        return False
    return tables.related(blocks, [level.field for level in slicers.levels(slicer)])


def _slicers_on(
    spec: Mapping[str, Any], target: Item, blocks: Sequence[Block], tables: Tables
) -> dict[str, tuple[Item, str]]:
    """The selections that apply to an item, each once however many slicers share it.
    When they disagree, filtering wins over highlighting."""
    found: dict[str, tuple[Item, str]] = {}
    for slicer in slicers.slicers(spec):
        if slicer_filters(spec, slicer, target, blocks, tables):
            key = slicers.selection_key(slicer)
            how = reaction(spec, slicer["id"], target["id"])
            if key not in found or how == FILTER:
                found[key] = (slicer, how)
    return found


def effects(
    spec: Mapping[str, Any], manifests: Mapping[str, Manifest], tables: Tables
) -> dict[str, dict[str, str]]:
    """For each source, how each item within its reach reacts to it: `filter`,
    `highlight`, `none` (Edit interactions says so) or `unrelated` (the model relates
    none of the source's fields to it)."""
    shown = [
        (item, item_blocks(item, tables))
        for item in spec["items"]
        if slicers.is_slicer(item) or (manifest_of(item, manifests) or {}).get("roles")
    ]
    result: dict[str, dict[str, str]] = {}
    for source in _sources(spec, manifests):
        fields = (
            [[level.field for level in slicers.levels(source)]]
            if slicers.is_slicer(source)
            else [[ref] for ref in selectable_fields(source, tables)]
        )
        found: dict[str, str] = {}
        for target, blocks in shown:
            if not within_reach(source, target) or _same_selection(source, target):
                continue
            related = any(tables.related(blocks, together) for together in fields)
            found[target["id"]] = (
                reaction(spec, source["id"], target["id"]) if related else UNRELATED
            )
        result[source["id"]] = found
    return result


def _same_selection(source: Item, target: Item) -> bool:
    """A slicer that the source never narrows: it shares its selection, or the source is
    a visual."""
    if not slicers.is_slicer(target):
        return False
    return not slicers.is_slicer(source) or (
        slicers.selection_key(source) == slicers.selection_key(target)
    )


def _sources(spec: Mapping[str, Any], manifests: Mapping[str, Manifest]) -> Iterator[Item]:
    crossing = bool((spec.get("interactions") or {}).get("crossFilter"))
    for item in spec["items"]:
        if slicers.is_slicer(item) or (crossing and can_cross_filter(item, manifests)):
            yield item
