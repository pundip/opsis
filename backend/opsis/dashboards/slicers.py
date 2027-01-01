"""Slicers: what one is bound to, and the query conditions its selection makes
(ADR-033, ADR-041).

A slicer is an item with `visual: "slicer"`, one field (a hierarchy has several levels,
top level first) and its options in `slicer`. What a viewer selects in it:

- list, dropdown, tiles: an array of values;
- between: {"min", "max"}, either may be left out;
- date: what its mode shows, {"from", "to"}, {"relative"}, {"to"} (before) or {"from"}
  (after);
- hierarchy: an array of paths from the top level, `[["VIC", "Melbourne"], ["NSW"]]`;
- `"all"`, after Select all: every value is ticked, so nothing is filtered (rows whose
  value the list does not show, such as those with no donor, are kept too);
- `{"except": [...]}`, after unticking some of them: all but these values or paths. So a
  link stays short however long the list is, and a value new in the data is included.

`null` is the blank value. A field with a grain (a list of financial years, a date
hierarchy) is selected by the first day of each period, and becomes a date range. A
selection that does not fit the slicer (an old link, after the slicer was changed)
selects nothing, rather than breaking every item.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, NamedTuple, cast

from opsis.dashboards.tables import Tables, bound_fields
from opsis.errors import ApiError
from opsis.semantic.calendar import (
    CalendarConfig,
    Grain,
    is_relative_range,
    parse_day,
    period_end,
    period_start,
)

VISUAL = "slicer"
ROLE = "field"
VALUE_TYPES = ("list", "dropdown", "tiles")
MAX_LEVELS = 6
MAX_ALTERNATIVES = 200  # semantic-query.schema.json, filterGroup
MAX_EXCEPTIONS = 100  # each is a filter of its own, and a query has at most 200
# What a date slicer shows in each mode but `relative`, and so filters by.
DATE_ENDS = {"between": ("from", "to"), "before": ("to",), "after": ("from",)}

Scalar = str | int | float | bool
Filter = dict[str, Any]


class Level(NamedTuple):
    """A slicer's field, or one level of its hierarchy."""

    field: str
    grain: str | None


def is_slicer(item: Mapping[str, Any]) -> bool:
    return item.get("visual") == VISUAL


def slicers(spec: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [item for item in spec.get("items") or [] if is_slicer(item)]


def levels(slicer: Mapping[str, Any]) -> list[Level]:
    return [Level(field, grain) for field, grain in bound_fields(slicer)]


def options(slicer: Mapping[str, Any]) -> Mapping[str, Any]:
    found: Mapping[str, Any] = slicer["slicer"]
    return found


def kind_of(slicer: Mapping[str, Any]) -> str:
    """What its selection looks like: slicers share one only when this is the same."""
    chosen = options(slicer)
    if chosen["type"] in VALUE_TYPES:
        return "values"
    if chosen["type"] == "date":
        return f"date, {chosen.get('dateMode', 'between')}"
    return str(chosen["type"])


def selection_key(slicer: Mapping[str, Any]) -> str:
    """What its selection is kept under in the view state: the slicers of a sync group
    share one."""
    return str(options(slicer).get("syncGroup") or slicer["id"])


def selections(spec: Mapping[str, Any], state: Mapping[str, Any]) -> dict[str, Any]:
    """What is selected in each slicer, by key: what the viewer chose, or else the
    default (an empty choice is a choice: it clears the default)."""
    given = state.get("slicers")
    given = given if isinstance(given, Mapping) else {}
    found: dict[str, Any] = {}
    for slicer in slicers(spec):
        key = selection_key(slicer)
        if key in given:
            found[key] = given[key]
        elif found.get(key) is None:
            found[key] = options(slicer).get("default")
    return found


def text_levels(slicer: Mapping[str, Any], depth: int, tables: Tables) -> list[str]:
    """The fields whose text a search looks through at a level (0 is the top one): that
    level and, in a hierarchy, those below it."""
    found = []
    for field, grain in levels(slicer)[depth:]:
        definition = tables.dimension(field)
        if grain is None and definition is not None and definition.type == "string":
            found.append(field)
    return found


# ---- conditions ----------------------------------------------------------------------


@dataclass(frozen=True)
class _Days:
    """Whole days from `start` to `end`, both included."""

    start: date
    end: date

    def both(self, other: _Days) -> _Days | None:
        start, end = max(self.start, other.start), min(self.end, other.end)
        return _Days(start, end) if start <= end else None

    def filter(self, field: str) -> Filter:
        days = {"from": self.start.isoformat(), "to": self.end.isoformat()}
        return {"field": field, "op": "in_range", "range": days}

    def outside(self, field: str) -> Iterator[Filter]:
        """The days before, and the days after."""
        if self.start > date.min:
            last = (self.start - timedelta(days=1)).isoformat()
            yield {"field": field, "op": "in_range", "range": {"to": last}}
        if self.end < date.max:
            first = (self.end + timedelta(days=1)).isoformat()
            yield {"field": field, "op": "in_range", "range": {"from": first}}


Values = tuple[tuple[str, Any], ...]  # (field, value) for each level without a grain
Periods = tuple[tuple[str, _Days], ...]  # (field, days) for each field with one
# Rows that match all of it: one of the values listed for each field, and the days.
Match = tuple[list[tuple[str, list[Any]]], Periods]


def conditions(
    slicer: Mapping[str, Any], selected: Any, tables: Tables, calendar: CalendarConfig
) -> list[Filter]:
    """The filters a selection makes, all of which must hold (an empty list when
    nothing is selected)."""
    if selected is None:
        return []
    fields = levels(slicer)
    kind = options(slicer)["type"]
    if kind == "between":
        return _between(fields[0].field, selected)
    if kind == "date":
        days = _date_range(options(slicer).get("dateMode", "between"), selected)
        return [{"field": fields[0].field, "op": "in_range", "range": days}] if days else []
    besides = isinstance(selected, Mapping)
    listed = selected.get("except") if besides else selected
    if not isinstance(listed, list):
        return []
    paths = listed if kind == "hierarchy" else [[value] for value in listed]
    if besides:
        return _all_but(_matches_of(fields, paths, tables, calendar))
    return path_conditions(fields, paths, tables, calendar)


def _date_range(mode: str, selected: Any) -> Filter | None:
    """What a date slicer filters by: only what its mode shows, and only what can be a
    range. An end that is not filled in yet counts as open."""
    if not isinstance(selected, Mapping):
        return None
    if mode == "relative":
        name = selected.get("relative")
        return {"relative": name} if is_relative_range(name) and name != "all_time" else None
    ends = {end: selected[end] for end in DATE_ENDS[mode] if parse_day(selected.get(end))}
    if len(ends) == 2 and ends["from"] > ends["to"]:
        return None
    return ends or None


def _between(field: str, selected: Any) -> list[Filter]:
    if not isinstance(selected, Mapping):
        return []
    low, high = (_number(selected.get(end)) for end in ("min", "max"))
    if low is not None and high is not None:
        if low > high:
            return []
        return [{"field": field, "op": "between", "values": [low, high]}]
    if low is not None:
        return [{"field": field, "op": "gte", "values": [low]}]
    return [] if high is None else [{"field": field, "op": "lte", "values": [high]}]


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if math.isfinite(value) else None


def path_conditions(
    fields: Sequence[Level], paths: Iterable[Any], tables: Tables, calendar: CalendarConfig
) -> list[Filter]:
    """The filters that pass the rows of any of the paths: every value of a path must
    match, at its level."""
    found = _matches_of(fields, paths, tables, calendar)
    alternatives = [
        [*_matches(values), *(days.filter(field) for field, days in periods)]
        for values, periods in found
    ]
    if len(alternatives) <= 1:
        return alternatives[0] if alternatives else []
    _no_more_than(MAX_ALTERNATIVES, alternatives)
    return [{"or": alternatives}]


def _all_but(found: Sequence[Match]) -> list[Filter]:
    """The filters that pass the rows of none of them: for each, the rows that differ from
    it in some field. A blank differs from any value, and `not_in` alone would drop it."""
    _no_more_than(MAX_EXCEPTIONS, found)
    filters: list[Filter] = []
    for values, periods in found:
        differs: list[Filter] = []
        for field, listed in values:
            if listed == [None]:
                differs.append({"field": field, "op": "is_not_null"})
            else:
                differs.append({"field": field, "op": "not_in", "values": listed})
                differs.append({"field": field, "op": "is_null"})
        for field, days in periods:
            differs += [*days.outside(field), {"field": field, "op": "is_null"}]
        filters.append({"or": [[one] for one in differs]} if len(differs) > 1 else differs[0])
    return filters


def _no_more_than(most: int, groups: Sequence[Any]) -> None:
    if len(groups) > most:
        raise ApiError(
            422,
            "too_many_selections",
            f"Too many separate values are selected in a slicer ({len(groups)} groups of "
            f"them, and at most {most} can be used). Select fewer.",
        )


def _matches_of(
    fields: Sequence[Level], paths: Iterable[Any], tables: Tables, calendar: CalendarConfig
) -> list[Match]:
    """The paths, with those that differ only in their last value or that touch in time
    put together. One that does not fit the slicer is left out."""
    definitions = [tables.dimension(level.field) for level in fields]
    types = [None if found is None else found.type for found in definitions]
    groups: dict[Values, list[Periods]] = {}
    for path in paths:
        read = _path(fields, types, path, calendar)
        if read is not None:
            values, periods = read
            groups.setdefault(values, []).append(periods)
    return list(
        _values_together({values: _days_together(found) for values, found in groups.items()})
    )


def _suits(value: Any, kind: str | None) -> bool:
    """Whether a value can be one of a field of this type."""
    if value is None:
        return True
    if kind == "number":
        return _number(value) is not None
    return isinstance(value, bool) if kind == "boolean" else isinstance(value, Scalar)


def _path(
    fields: Sequence[Level], types: Sequence[str | None], path: Any, calendar: CalendarConfig
) -> tuple[Values, Periods] | None:
    """A path's values and the days of its periods, or None when it is not a path of
    this slicer (or no day is in all of its periods)."""
    if not isinstance(path, list) or not 1 <= len(path) <= len(fields):
        return None
    values: list[tuple[str, Any]] = []
    periods: dict[str, _Days] = {}
    for level, kind, value in zip(fields, types, path, strict=False):
        if not _suits(value, kind):
            return None
        if level.grain is None or value is None:
            if (level.field, value) not in values:
                values.append((level.field, value))
            continue
        days = _period(value, level.grain, calendar)
        known = periods.get(level.field)
        if days is not None and known is not None:
            days = known.both(days)
        if days is None:
            return None
        periods[level.field] = days
    return tuple(values), tuple(periods.items())


def _period(value: Any, grain: str, calendar: CalendarConfig) -> _Days | None:
    """The days of the period a day is in (a period is named by its first day)."""
    day = parse_day(str(value)[:10])
    if day is None:
        return None
    try:
        start = period_start(day, cast(Grain, grain), calendar)
        return _Days(start, period_end(start, cast(Grain, grain)))
    except (ValueError, OverflowError):  # at the very beginning or end of the calendar
        return None


def _days_together(found: list[Periods]) -> list[Periods]:
    """Periods of one date field that touch or overlap, joined: twelve months in a row
    are one range."""
    if any(len(periods) != 1 for periods in found):
        return list(dict.fromkeys(found))
    by_field: dict[str, list[_Days]] = {}
    for ((field, days),) in found:
        by_field.setdefault(field, []).append(days)
    joined: list[Periods] = []
    for field, spans in by_field.items():
        spans.sort(key=lambda span: span.start)
        current = spans[0]
        for span in spans[1:]:
            if span.start <= current.end + timedelta(days=1):
                current = _Days(current.start, max(current.end, span.end))
            else:
                joined.append(((field, current),))
                current = span
        joined.append(((field, current),))
    return joined


def _values_together(groups: Mapping[Values, list[Periods]]) -> Iterator[Match]:
    """Paths that differ only in their last value, as one alternative with a list of
    values."""
    merged: dict[tuple[Values, str, Periods], list[Any]] = {}
    for values, found in groups.items():
        for periods in found:
            if not values:
                yield [], periods
                continue
            (field, value), parents = values[-1], values[:-1]
            merged.setdefault((parents, field, periods), []).append(value)
    for (parents, field, periods), last in merged.items():
        known = [(name, [value]) for name, value in parents]
        blank = [value for value in last if value is None]
        rest = list(dict.fromkeys(value for value in last if value is not None))
        if rest:
            yield [*known, (field, rest)], periods
        if blank:
            yield [*known, (field, [None])], periods


def _matches(values: Iterable[tuple[str, list[Any]]]) -> Iterator[Filter]:
    for field, wanted in values:
        if wanted == [None]:
            yield {"field": field, "op": "is_null"}
        else:
            yield {"field": field, "op": "in", "values": wanted}
