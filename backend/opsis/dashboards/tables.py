"""The tables a dashboard may use, and what each item may bind from them."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from typing import Any

from opsis.semantic.model import Dimension, Measure, Model
from opsis.semantic.reach import Block, Reaches
from opsis.semantic.relationships import Relationship, from_v1_joins

Field = tuple[str, Dimension | Measure]  # ("dimension" | "measure", definition)


def table_of(ref: str) -> str:
    return ref.partition(".")[0]


class Tables(Mapping[str, Model]):
    """The tables a dashboard may use, by name, and which others each one reaches.

    - An item's own fields (bindings, its filters) may be dimensions of any table that its
      table reaches through active many-to-one relationships, or whose filters reach it, by
      one shortest path and never through a restricted table, as queries group (`usable`).
    - A filter, a slicer or a selection applies to an item when the model relates its
      field to the item's query (`related`), as the compiler decides it.

    Given plain v1 models, their joins are the relationships (the migration's rules).
    """

    def __init__(
        self,
        models: Mapping[str, Model],
        relationships: Sequence[Relationship] | None = None,
        restricted: Collection[str] = (),
    ) -> None:
        self._models = dict(models)
        self.relationships = (
            tuple(relationships)
            if relationships is not None
            else tuple(from_v1_joins(self._models))
        )
        self.restricted = frozenset(restricted)
        self.reaches = Reaches(self._models, self.relationships, self.restricted)
        self._usable: dict[str, set[str]] = {}

    def __getitem__(self, name: str) -> Model:
        return self._models[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._models)

    def __len__(self) -> int:
        return len(self._models)

    def usable(self, base: str) -> set[str]:
        if base not in self._usable:
            paths = self.reaches.usable((base, None)).paths
            self._usable[base] = {t for t in paths if t in self._models and t != base}
        return self._usable[base]

    def dimension(self, ref: str) -> Dimension | None:
        model = self._models.get(table_of(ref))
        return model.dimensions.get(ref.partition(".")[2]) if model is not None else None

    def is_measure(self, ref: str) -> bool:
        model = self._models.get(table_of(ref))
        return model is not None and ref.partition(".")[2] in model.measures

    def related(self, blocks: Iterable[Block], fields: Collection[str]) -> bool:
        """Whether a condition on these fields (dimensions) filters a query read in
        these blocks."""
        if not fields or any(self.dimension(ref) is None for ref in fields):
            return False
        return self.reaches.related(blocks, list(dict.fromkeys(table_of(ref) for ref in fields)))


def tables_of(models: Mapping[str, Model]) -> Tables:
    return models if isinstance(models, Tables) else Tables(models)


def resolve_field(models: Mapping[str, Model], base: str | None, ref: str) -> Field | None:
    """Look up "table.field". With `base`, the field must be one that table can use:
    its own dimension or measure, or a dimension of a table it reaches (see `Tables`)."""
    return usable_field(models, None if base is None else [base], ref)


def usable_field(
    models: Mapping[str, Model], bases: Sequence[str] | None, ref: str
) -> Field | None:
    """Look up "table.field" for a query on these tables (None: any table). A measure must
    be one of theirs, and a dimension one that each of them has or reaches."""
    table, _, name = ref.partition(".")
    model = models.get(table)
    if model is None:
        return None
    if name in model.dimensions:
        tables = tables_of(models)
        if bases is None or all(table == b or table in tables.usable(b) for b in bases):
            return "dimension", model.dimensions[name]
        return None
    if name in model.measures and (bases is None or table in bases):
        return "measure", model.measures[name]
    return None


# ---- what an item names --------------------------------------------------------------


def binding_of(entry: Any) -> tuple[str, str | None]:
    return (entry, None) if isinstance(entry, str) else (entry["field"], entry.get("grain"))


def bound_fields(item: Mapping[str, Any]) -> list[tuple[str, str | None]]:
    """The fields bound to an item, each with its grain, in order. Entries that are not
    bindings (a spec is also read before it is checked) are passed over."""
    found = []
    bindings = item.get("bindings")
    for entries in bindings.values() if isinstance(bindings, Mapping) else []:
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, str) or (
                isinstance(entry, Mapping) and isinstance(entry.get("field"), str)
            ):
                found.append(binding_of(entry))
    return found


def filter_fields(filters: Any) -> list[str]:
    """The fields of an item's fixed filters, those of its `or` groups included."""
    found = []
    for condition in filters if isinstance(filters, list) else []:
        if not isinstance(condition, Mapping):
            continue
        if isinstance(condition.get("field"), str):
            found.append(condition["field"])
        for alternative in condition.get("or") or []:
            found += filter_fields(alternative)
    return found


def item_bases(item: Mapping[str, Any], models: Mapping[str, Model]) -> list[str]:
    """The tables an item's fields must be usable from: its `dataset`, or else the tables
    of its measures, or else the one table that reaches those of all its fields. Empty
    when there is none."""
    if item.get("dataset") is not None:
        return [str(item["dataset"])]
    tables = tables_of(models)
    refs = [ref for ref, _ in bound_fields(item)]
    measured = list(dict.fromkeys(table_of(ref) for ref in refs if tables.is_measure(ref)))
    if measured:
        return measured
    named = [table_of(ref) for ref in refs if tables.dimension(ref) is not None]
    base = tables.reaches.base(named, several=True)
    return [base] if base is not None else []


def item_blocks(item: Mapping[str, Any], models: Mapping[str, Model]) -> list[Block]:
    """The tables whose rows an item's query reads (see `Reaches.blocks`)."""
    tables = tables_of(models)
    named = [ref for ref, _ in bound_fields(item)] + filter_fields(item.get("filters"))
    blocks = tables.reaches.blocks(ref for ref in named if tables.is_measure(ref))
    return blocks or [(base, None) for base in item_bases(item, models)[:1]]
