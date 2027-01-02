"""A cube's rows as bytes: small in a file, and quick for a browser to read (ADR-044).

Rows are kept by column. What a file holds of a cube:

    {"rows": n, "columns": {name: column}, "streams": [[width, count, steps]], "data": ...}

`data` is gzip in base64. Unpacked, it has the streams one after another. A stream is
`count` whole numbers of `width` bytes, kept as all their lowest bytes, then all their
second ones, and so on, which compresses better. With `steps` each number is the step
from the one before it, made positive (0, -1, 1, -2 are 0, 1, 2, 3). Streams are used by
their number. A column is one of:

- `{"codes": s, "values": d}`: a code for each row, in the list of values `d`;
- `{"number": s, "low": l, "digits": k, "blanks": b}`: (code + low) / 10^k, where with
  `blanks` 0 is blank and every code is one higher;
- `{"float": s}`: eight bytes as they are in memory (a blank is a NaN of its own);
- `{"ids": s, "lengths": s}`: a list of ids for each row, of values to count or the
  entries of a sketch;
- `{"codes": s, "lengths": s, "rows": s, "members": {name: {"codes": s, "values": d}}}`:
  the list each row has (0: none), and the lists: how long each is, and which rows of
  `members`, the combinations of values, are in it.

Values of a field are in one list that all cubes share (`Values`). Codes 0, 1 and 2 are
blank, a value that is not named, and no row at all (`opsis.semantic.cube`), so the first
value is 3. Dates are days since 1970.
"""

from __future__ import annotations

import base64
import json
import zlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc

from opsis.semantic.cube import RANK_BITS, SKETCH_BITS, Cube, Place
from opsis.services.query import _json

EPOCH = date(1970, 1, 1).toordinal()
FIRST = 3  # the code of a list's first value
SAFE = 2**53  # a whole number that JavaScript can hold
MAX_DIGITS = 6
SAMPLE = 65_536
BLANK = 0x7FF8_0000_0000_0001  # a NaN with a mark: no value


def compressed(data: bytes) -> bytes:
    """Gzip, always the same for the same bytes. Level 9 is 0.5% smaller, and takes three
    times as long."""
    packer = zlib.compressobj(6, zlib.DEFLATED, 31)
    return packer.compress(data) + packer.flush()


def text(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class Values:
    """The values of one field, each with a code. Grows with each cube that has more."""

    def __init__(self) -> None:
        self.days = False
        self.known: dict[Any, int] = {}

    def codes(self, column: pa.Array) -> pa.Array:
        """The code of each value of a column (0 for a blank)."""
        encoded = column.dictionary_encode()
        self.days = self.days or pa.types.is_date(column.type)
        found = [self._plain(value) for value in encoded.dictionary.to_pylist()]
        new = {value for value in found if value is not None and value not in self.known}
        for value in sorted(new, key=_binary):
            self.known[value] = len(self.known) + FIRST
        table = pa.array([0 if v is None else self.known[v] for v in found], pa.int32())
        if not len(table):
            return pa.nulls(len(column), pa.int32()).fill_null(0)
        return table.take(encoded.indices).fill_null(0)

    def _plain(self, value: Any) -> Any:
        if self.days and isinstance(value, date):
            return value.toordinal() - EPOCH
        return _json(value)

    def file(self) -> dict[str, Any]:
        return (
            {"days": True, "values": list(self.known)}
            if self.days
            else {"values": list(self.known)}
        )


def _binary(value: Any) -> Any:
    """Text in the order DuckDB has it: by its bytes."""
    return value.encode() if isinstance(value, str) else value


class Lists:
    """Every list of values of a file, by what it is of."""

    def __init__(self) -> None:
        self.numbers: dict[tuple[str, bool], int] = {}
        self.all: list[Values] = []

    def of(self, name: str, column: pa.Array) -> tuple[int, Values]:
        # A date with a time is not a day, and a field can be in the file as both.
        key = (name, pa.types.is_date(column.type))
        if key not in self.numbers:
            self.numbers[key] = len(self.all)
            self.all.append(Values())
        number = self.numbers[key]
        return number, self.all[number]


@dataclass
class Packed:
    """A cube as it is in the file."""

    rows: int
    columns: dict[str, dict[str, Any]]
    streams: list[list[int]]
    data: bytes
    # Which lists of values it uses, and how many different ones each field has in it.
    lists: set[int] = field(default_factory=set)
    distinct: dict[str, int] = field(default_factory=dict)

    def file(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "columns": self.columns,
            "streams": self.streams,
            "data": text(self.data),
        }


class _Streams:
    def __init__(self) -> None:
        self.about: list[list[int]] = []
        self.parts: list[bytes] = []

    def add(self, numbers: pa.Array) -> int:
        """Keep whole numbers of zero or more, as they are or as steps: what is smaller."""
        numbers = numbers.cast(pa.int64())
        steps = _steps(numbers)
        part, step_part = numbers.slice(0, SAMPLE), steps.slice(0, SAMPLE)
        small = len(zlib.compress(_planes(step_part)[1], 1)) < len(
            zlib.compress(_planes(part)[1], 1)
        )
        width, data = _planes(steps if small else numbers)
        self.about.append([width, len(numbers), int(small)])
        self.parts.append(data)
        return len(self.about) - 1

    def add_floats(self, numbers: pa.Array) -> int:
        bits = pa.Array.from_buffers(
            pa.int64(), len(numbers), [None, numbers.buffers()[1]], 0, numbers.offset
        )
        self.about.append([8, len(numbers), 0])
        self.parts.append(b"".join(_plane(bits, place) for place in range(8)))
        return len(self.about) - 1


def _steps(numbers: pa.Array) -> pa.Array:
    if not len(numbers):
        return numbers
    steps = pc.fill_null(pc.pairwise_diff(numbers), numbers[0])
    return pc.bit_wise_xor(pc.shift_left(steps, 1), pc.if_else(pc.less(steps, 0), -1, 0))


def _planes(numbers: pa.Array) -> tuple[int, bytes]:
    highest = pc.max(numbers).as_py() or 0
    width = max(1, (highest.bit_length() + 7) // 8)
    return width, b"".join(_plane(numbers, place) for place in range(width))


def _plane(numbers: pa.Array, place: int) -> bytes:
    """One byte of each number."""
    part = pc.bit_wise_and(pc.shift_right(numbers, 8 * place) if place else numbers, 0xFF)
    part = part.cast(pa.uint8())
    buffer = part.buffers()[1]
    return buffer.slice(part.offset, len(part)).to_pybytes() if len(part) else b""


def pack(cube: Cube, table: pa.Table, lists: Lists, shuffle: Callable[[int], list[int]]) -> Packed:
    """A cube's rows, in an order that compresses well. `shuffle(n)` gives the numbers
    below n in any order: the values of a distinct count are numbered by it."""
    table = table.combine_chunks()
    streams = _Streams()
    packed = Packed(table.num_rows, {}, streams.about, b"")
    column = _columns_of(table)

    def marked(ref: str, values: pa.Array, marks: pa.Array | None) -> tuple[pa.Array, int]:
        number, known = lists.of(ref, values)
        codes = known.codes(values)
        if marks is not None:
            codes = pc.if_else(pc.equal(marks, 0), codes, marks.cast(pa.int32()))
        packed.lists.add(number)
        packed.distinct[ref] = packed.distinct.get(ref, 0) + pc.count_distinct(codes).as_py()
        return codes, number

    # The fields as codes: one column for each, and one for each list of related values.
    codes: dict[str, pa.Array] = {}
    of: dict[str, int] = {}
    related: dict[str, dict[str, Place]] = {}
    for ref, place in cube.fields.items():
        if place.member is not None:
            related.setdefault(place.column, {})[ref] = place
            continue
        marks = column(place.mark) if place.mark else None
        codes[place.column], of[place.column] = marked(ref, column(place.column), marks)
    made = {name: _Related(column(name), places, marked) for name, places in related.items()}
    codes |= {name: one.rows for name, one in made.items()}

    # Those with the fewest values first: long runs, and the others in order within them.
    if codes:
        spread = {name: pc.count_distinct(array).as_py() for name, array in codes.items()}
        keys = sorted(codes, key=lambda name: (spread[name], name))
        order = pc.sort_indices(pa.table(codes), sort_keys=[(name, "ascending") for name in keys])
        codes = {name: array.take(order) for name, array in codes.items()}
        table = table.take(order)
        column = _columns_of(table)
    for name, array in codes.items():
        about: dict[str, Any] = {"codes": streams.add(array)}
        packed.columns[name] = {**about, "values": of[name]} if name in of else {
            **about, **made[name].file(streams)
        }  # fmt: skip
    for ref, parts in cube.parts.items():
        for part in parts:
            values = column(part.column)
            if part.kind in ("list", "sketch"):
                packed.columns[part.column] = _ids(values, streams, part.kind == "sketch", shuffle)
            elif pa.types.is_floating(values.type):
                packed.columns[part.column] = _numbers(values, streams)
            else:  # the first or last text or date
                number, known = lists.of(f"{ref} {part.kind}", values)
                packed.lists.add(number)
                packed.columns[part.column] = {
                    "codes": streams.add(known.codes(values)),
                    "values": number,
                }
    packed.data = compressed(b"".join(streams.parts))
    return packed


def _columns_of(table: pa.Table) -> Callable[[str], pa.Array]:
    def column(name: str) -> pa.Array:
        found = table.column(name)
        return (
            found.chunk(0)
            if found.num_chunks == 1
            else pa.concat_arrays(found.chunks or [pa.array([], found.type)])
        )

    return column


class _Related:
    """A column of lists of combinations of values: each list and each combination once."""

    def __init__(
        self,
        column: pa.Array,
        places: Mapping[str, Place],
        marked: Callable[..., tuple[pa.Array, int]],
    ) -> None:
        found = pc.list_flatten(column)
        self.values: dict[str, int] = {}
        members = {}
        for ref, place in places.items():
            marks = pc.struct_field(found, place.mark) if place.mark else None
            members[place.member], self.values[str(place.member)] = marked(
                ref, pc.struct_field(found, place.member), marks
            )
        together = _together(list(members.values()), len(found)).dictionary_encode()
        # A row that has each combination, to take its values from.
        first = pc.index_in(pa.array(range(len(together.dictionary)), pa.int32()), together.indices)
        self.members = {name: array.take(first) for name, array in members.items()}
        ids = memoryview(together.indices.cast(pa.int32()).buffers()[1]).cast("i")
        known: dict[bytes, int] = {b"": 0}
        rows: list[int] = []
        self.lengths: list[int] = []
        self.ids: list[int] = []
        at = 0
        for length in pc.fill_null(pc.list_value_length(column), 0).to_pylist():
            part = ids[at : at + length]
            at += length
            key = part.tobytes()
            number = known.get(key)
            if number is None:
                number = known[key] = len(known)
                self.lengths.append(length)
                self.ids.extend(part.tolist())
            rows.append(number)
        self.rows = pa.array(rows, pa.int32())

    def file(self, streams: _Streams) -> dict[str, Any]:
        return {
            "lengths": streams.add(pa.array(self.lengths, pa.int32())),
            "rows": streams.add(pa.array(self.ids, pa.int32())),
            "members": {
                name: {"codes": streams.add(array), "values": self.values[str(name)]}
                for name, array in self.members.items()
            },
        }


def _together(columns: Iterable[pa.Array], count: int) -> pa.Array:
    """One number for each different combination of codes."""
    number = pa.nulls(count, pa.int64()).fill_null(0)
    for codes in columns:
        size = (pc.max(codes).as_py() or 0) + 1
        number = pc.add(pc.multiply(number, size), codes.cast(pa.int64()))
        number = number.dictionary_encode().indices.cast(pa.int64())  # small again
    return number


def _ids(
    column: pa.Array, streams: _Streams, sketch: bool, shuffle: Callable[[int], list[int]]
) -> dict[str, Any]:
    """Lists of values to count, as numbers that stand for them and say nothing of them."""
    lengths = pc.fill_null(pc.list_value_length(column), 0)
    found = pc.list_flatten(column)
    if sketch:
        ids = found.cast(pa.int32())
    else:
        encoded = found.dictionary_encode()
        ids = pa.array(shuffle(len(encoded.dictionary)), pa.int32()).take(encoded.indices)
    rows = pc.list_parent_indices(column)
    order = pc.sort_indices(
        pa.table({"row": rows, "id": ids}), sort_keys=[("row", "ascending"), ("id", "ascending")]
    )
    return {"ids": streams.add(ids.take(order)), "lengths": streams.add(lengths)}


def _numbers(column: pa.Array, streams: _Streams) -> dict[str, Any]:
    """Sums and the like: as whole numbers when they are amounts with a few decimals."""
    column = column.cast(pa.float64())
    values = column.drop_null()
    blanks = column.null_count > 0
    if not len(values):
        return {
            "number": streams.add(pc.fill_null(column, 0.0).cast(pa.int64())),
            "low": 0,
            "digits": 0,
            "blanks": 1,
        }
    if pc.all(pc.is_finite(values)).as_py():
        for digits in range(MAX_DIGITS + 1):
            scaled = pc.multiply(values, 10.0**digits)
            whole = pc.round(scaled)
            # What is left is no more than what adding numbers in binary leaves.
            left = pc.abs(pc.subtract(scaled, whole))
            most = pc.min_element_wise(pc.multiply(pc.abs(scaled), 1e-12), 1e-3)
            if not pc.all(pc.less_equal(left, most)).as_py():
                continue
            low, high = pc.min(whole).as_py(), pc.max(whole).as_py()
            if max(abs(low), abs(high)) >= SAFE or high - low >= SAFE:
                break
            codes = pc.round(pc.multiply(column, 10.0**digits)).cast(pa.int64())
            codes = pc.subtract(codes, int(low) - int(blanks))
            return {
                "number": streams.add(pc.fill_null(codes, 0)),
                "low": int(low),
                "digits": digits,
                "blanks": int(blanks),
            }
    bits = pa.Array.from_buffers(
        pa.int64(), len(column), [None, column.buffers()[1]], 0, column.offset
    )
    bits = pc.if_else(pc.is_valid(column), bits, BLANK)
    return {"float": streams.add_floats(bits)}


def packed_json(value: Any) -> bytes:
    return compressed(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


SKETCH = {"registers": 1 << SKETCH_BITS, "rankBits": RANK_BITS}
