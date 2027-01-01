"""Whether a filter reaches a query, answered without compiling it (ADR-033).

The compiler reads a query's measures in blocks, one for each table they aggregate (and
each relationship one of them names), and puts a filter in every block it reaches: on a
table joined many-to-one, or else along the relationships' filter direction. It refuses
a filter that reaches none of them, or one of them by two paths as short as each other.

A dashboard needs the answer first: a slicer, a filter or a selection applies to the
items the model relates to its field, and to no others. `Reaches` gives it by the same
rules, from the model alone (no data is read). `tests/test_interactions.py` checks that
the compiler agrees.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence

from opsis.semantic import expressions
from opsis.semantic.model import Model
from opsis.semantic.relationships import (
    Reach,
    Relationship,
    filter_steps,
    grouping_steps,
    shortest_paths,
    turned,
    with_override,
)

# A table whose rows are aggregated, and the relationship its measures name (or None).
Block = tuple[str, str | None]


class Reaches:
    """The paths between the tables of a workspace model, each worked out once."""

    def __init__(
        self,
        models: Mapping[str, Model],
        relationships: Sequence[Relationship],
        restricted: Collection[str] = (),
    ) -> None:
        self.models = models
        self.relationships = tuple(relationships)
        self.restricted = frozenset(restricted)
        self._by_id = {rel.id: rel for rel in self.relationships}
        self._grouping: dict[Block, Reach] = {}
        self._filtering: dict[Block, Reach] = {}

    def _active(self, block: Block) -> tuple[Relationship, ...]:
        override = self._by_id.get(block[1]) if block[1] else None
        return with_override(self.relationships, override)

    def grouping(self, block: Block) -> Reach:
        """The tables the block reaches many-to-one."""
        if block not in self._grouping:
            steps = grouping_steps(self._active(block))
            self._grouping[block] = shortest_paths(block[0], steps, blocked=self.restricted)
        return self._grouping[block]

    def filtering(self, block: Block) -> Reach:
        """The tables whose filters reach the block, each with its path from the block."""
        if block not in self._filtering:
            steps = turned(filter_steps(self._active(block)))
            self._filtering[block] = shortest_paths(block[0], steps, blocked=self.restricted)
        return self._filtering[block]

    def _aggregated(self, ref: str, stack: tuple[str, ...] = ()) -> Iterator[Block]:
        table, _, name = ref.partition(".")
        model = self.models.get(table)
        measure = model.measures.get(name) if model is not None else None
        if measure is None or ref in stack:
            return
        if measure.expr is None:
            yield table, measure.relationship
            return
        for other in expressions.measure_references(measure.expr):
            yield from self._aggregated(
                other if "." in other else f"{table}.{other}", (*stack, ref)
            )

    def blocks(self, measures: Iterable[str]) -> list[Block]:
        """The blocks the compiler reads these measures in."""
        return list(dict.fromkeys(block for ref in measures for block in self._aggregated(ref)))

    def base(self, tables: Iterable[str]) -> str | None:
        """The first of the tables that reaches all the others many-to-one: the one a
        query with no measures lists their values from."""
        wanted = list(dict.fromkeys(tables))
        for candidate in wanted:
            reach = self.grouping((candidate, None))
            if all(table == candidate or table in reach.paths for table in wanted):
                return candidate
        return None

    def related(self, blocks: Iterable[Block], tables: Collection[str]) -> bool:
        """Whether a condition on fields of `tables` (one for a filter or a list, maybe
        several for a hierarchy) filters a query read in `blocks`: at least one of them,
        and none of them in a way the compiler refuses."""
        reached = False
        for block in blocks:
            joined = self.grouping(block)
            if all(table == block[0] or table in joined.paths for table in tables):
                reached = True
                continue
            if len(tables) != 1 or any(table in joined.ambiguous for table in tables):
                return False
            table = next(iter(tables))
            found = self.filtering(block)
            if table in found.ambiguous:
                return False
            reached = reached or table in found.paths
        return reached
