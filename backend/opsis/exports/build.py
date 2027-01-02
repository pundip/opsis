"""Makes the data of an exported file from its plan: one cube after another (ADR-044)."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from opsis.exports import pack
from opsis.exports.plan import Part, Plan
from opsis.query.engine import CompiledQuery, QueryResult
from opsis.semantic.cube import Cube, Reader, Shape

MAX_ROWS = 2_000_000  # of a cube. One with more is not finished, only measured
# Distinct counts are exact while the lists of what they count have at most this many
# entries in all. Then the longest become sketches, where that at least halves them.
MAX_LISTED = 1_000_000

Run = Callable[[CompiledQuery], QueryResult]


@dataclass
class Made:
    """A cube, and what it takes in the file."""

    cube: Cube
    packed: pack.Packed
    more: bool  # it has more rows than a file can hold
    size: int = 0


@dataclass
class Data:
    """Everything a file needs to answer by itself."""

    cubes: list[Made]
    lists: pack.Lists
    values: list[str] = field(default_factory=list)  # each list of values, packed
    # The distinct counts that are close, and not exact.
    sketched: set[str] = field(default_factory=set)

    @property
    def rows(self) -> int:
        return sum(made.packed.rows for made in self.cubes)

    def tables(self) -> set[str]:
        """The tables that were read, those only joined through included."""
        return {table.alias for made in self.cubes for table in made.cube.query.tables}

    def file(self) -> dict[str, Any]:
        return {
            "cubes": [
                {
                    **made.packed.file(),
                    "fields": {
                        ref: [place.column, place.member] if place.member else [place.column]
                        for ref, place in made.cube.fields.items()
                    },
                    "parts": {
                        ref: [[part.kind, part.column] for part in parts]
                        for ref, parts in made.cube.parts.items()
                    },
                }
                for made in self.cubes
            ],
            "values": self.values,
            "sketch": pack.SKETCH,
        }


def build(plan: Plan, reader: Reader, run: Run) -> Data:
    """Make every cube of the plan. `run` runs a query as the person who exports."""
    data = Data([], pack.Lists())
    data.sketched = _sketched(plan.shapes, reader, run)
    chance = random.SystemRandom()

    def shuffle(count: int) -> list[int]:
        """Numbers that stand for values, in an order that says nothing about them."""
        numbers = list(range(count))
        chance.shuffle(numbers)
        return numbers

    for shape in plan.shapes:
        cube = reader.cube(shape, data.sketched)
        result = run(cube.query)
        packed = pack.pack(cube, result.table, data.lists, shuffle)
        data.cubes.append(Made(cube, packed, result.truncated))
    data.values = [pack.text(pack.packed_json(values.file())) for values in data.lists.all]
    used = [
        sum(number in made.packed.lists for made in data.cubes)
        for number in range(len(data.values))
    ]
    for made in data.cubes:
        made.size = len(pack.text(made.packed.data)) + sum(
            len(data.values[number]) // used[number] for number in made.packed.lists
        )
    return data


def _sketched(shapes: list[Shape], reader: Reader, run: Run) -> set[str]:
    """The distinct counts to keep as sketches."""
    exact: dict[str, float] = {}
    short: dict[str, float] = {}
    for shape in shapes:
        asked = reader.lengths(shape)
        if asked is None:
            continue
        query, counted = asked
        rows = run(query).table.to_pylist()
        numbers = [float(value or 0) for value in rows[0].values()] if rows else []
        for index, ref in enumerate(counted):
            exact[ref] = exact.get(ref, 0) + (numbers[2 * index] if numbers else 0)
            short[ref] = short.get(ref, 0) + (numbers[2 * index + 1] if numbers else 0)
    found: set[str] = set()
    total = sum(exact.values())
    for ref in sorted(exact, key=lambda name: (-exact[name], name)):
        if total <= MAX_LISTED:
            break
        if short[ref] * 2 < exact[ref]:
            total -= exact[ref] - short[ref]
            found.add(ref)
    return found


def sizes(plan: Plan, data: Data) -> dict[tuple[str, str], dict[str, Any]]:
    """What each part takes in the file (a cube that several read is split between them),
    with the fields that have the most different values, by (kind, id)."""
    readers = [0] * len(data.cubes)
    for part in plan.parts:
        for number in set(part.cubes):
            readers[number] += 1
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for part in plan.parts:
        made = [data.cubes[number] for number in dict.fromkeys(part.cubes)]
        found[part.kind, part.id] = {
            "bytes": sum(
                data.cubes[number].size // readers[number] for number in dict.fromkeys(part.cubes)
            ),
            "rows": sum(one.packed.rows for one in made),
            "more": any(one.more for one in made),
            "fields": _widest(part, made),
        }
    return found


def _widest(part: Part, made: list[Made]) -> list[dict[str, Any]]:
    """The fields of a part, those with the most values first, and what filters by each."""
    values: dict[str, int] = {}
    for one in made:
        for ref, count in one.packed.distinct.items():
            if ref in part.why:
                values[ref] = max(values.get(ref, 0), count)
    return [
        {
            "field": ref,
            "values": values[ref],
            "for": [{"kind": kind, "id": name} for kind, name in dict.fromkeys(part.why[ref])],
        }
        for ref in sorted(values, key=lambda ref: (-values[ref], ref))
    ]


def model(
    plan: Plan,
    data: Data,
    answers: Mapping[str, Mapping[str, Any]],
    *,
    packages: Sequence[Mapping[str, Any]] = (),
    as_at: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Everything a file says of the dashboard: what it is, what the engine needs to answer
    for it, and what it showed when the file was made (`answers`, by kind and id)."""
    keep = plan.keep
    return {
        "spec": _told(plan.spec),
        "state": plan.state,
        "packages": list(packages),
        "parts": engine_parts(plan),
        # Why, in a word. What it is in a formula that a file cannot do stays in Opsis.
        "still": {
            part.id: part.still.partition(":")[0]
            for part in plan.parts
            if part.kind == "tile" and part.still
        },
        "kept": {
            "controls": sorted(keep.controls),
            "slicers": sorted(keep.slicers),
            "items": sorted(keep.items),
        },
        "fields": plan.fields,
        "approximate": sorted(data.sketched),
        "answers": answers,
        "asAt": as_at or {},
    }


def _told(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The dashboard without what was applied on the server: the fixed filters of its tiles
    may name what the person who gets the file is not meant to know of."""
    hidden = ("filters", "segments", "dataset")
    items = [{k: v for k, v in item.items() if k not in hidden} for item in spec["items"]]
    return {**spec, "items": items}


def engine_parts(plan: Plan) -> dict[str, dict[str, Mapping[str, Any]]]:
    """What the engine is told of each tile, slicer and filter that it answers for."""
    found: dict[str, dict[str, Mapping[str, Any]]] = {"tile": {}, "slicer": {}, "control": {}}
    for part in plan.parts:
        if part.still is None:
            found[part.kind][part.id] = part.file
    return found
