"""Dashboards saved before pages and slicers (specVersion 1), read as specVersion 2
(ADR-033, V2_DESIGN section 4.3).

Stored versions are never rewritten: one is upgraded each time it is read, and saving it
stores specVersion 2. v1 let a filter or a selection reach an item when the item's dataset
reached the field in at most two many-to-one steps; v2 follows the model's relationships
(`opsis.dashboards.interactions`). Where the two would differ, the upgrade writes the v1
answer down, so that a dashboard opens with the numbers it had:

- a filter control gets the `targets` v1 reached;
- a visual whose selections did not reach another one gets `none` for it in
  `interactions.matrix`.

Two cases cannot be written down, and are reported to whoever edits the dashboard:

- v2 reaches less than v1 did, which takes a model changed since, so that v1's query
  would be refused now;
- a visual has several fields to select, and only some of them reached the other one: the
  matrix has one answer for the pair, so selecting one of the rest now filters it too.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from opsis.dashboards import interactions
from opsis.dashboards.manifests import Manifest, manifest_of
from opsis.dashboards.tables import Tables, item_blocks, table_of
from opsis.semantic.model import Problem
from opsis.semantic.relationships import within_two_steps

Spec = dict[str, Any]
# What only a specVersion 2 spec has. A spec with any of it was written for v2, whatever
# number it carries, so v1's rules are not for it.
NEW_IN_ITEMS = ("page", "slicer", "visualVersion")


def needs_upgrade(spec: Any) -> bool:
    return isinstance(spec, Mapping) and spec.get("specVersion") == 1


def _written_for_v2(spec: Mapping[str, Any]) -> bool:
    interactions_ = spec.get("interactions")
    items = spec.get("items")
    return (
        "pages" in spec
        or (isinstance(interactions_, Mapping) and "matrix" in interactions_)
        or any(
            isinstance(item, Mapping) and any(key in item for key in NEW_IN_ITEMS)
            for item in (items if isinstance(items, list) else [])
        )
    )


def upgrade(
    spec: Any,
    manifests: Mapping[str, Manifest],
    tables: Callable[[], Tables],
    sound: Callable[[Any], bool],
) -> tuple[Any, list[Problem]]:
    """A spec as specVersion 2, and what to look at in it. Anything but a specVersion 1
    spec comes back as it is.

    `tables` is every table of the workspace: the answer must not depend on who asks. It
    is only called when a filter or a selection has to be looked at. `sound` says whether
    a spec has the right structure: one that does not (it was sent, not stored) only gets
    its version number, and the checks that follow say what is wrong with it."""
    if not needs_upgrade(spec):
        return spec, []
    new: Spec = {**spec, "specVersion": 2}
    if _written_for_v2(spec) or not sound(new):
        return new, []
    crossing = bool((new.get("interactions") or {}).get("crossFilter"))
    if not new.get("filters") and not crossing:
        return new, []
    notes: list[Problem] = []
    reach = _Reach(new, manifests, tables())
    if new.get("filters"):
        new["filters"] = [
            _control(control, f"/filters/{index}", reach, notes)
            for index, control in enumerate(new["filters"])
        ]
    if crossing:
        matrix = _matrix(new, manifests, reach, notes)
        if matrix:
            new["interactions"] = {**new["interactions"], "matrix": matrix}
    return new, notes


class _Reach:
    """Which items a field reaches, by v1's rule and by v2's."""

    def __init__(
        self, spec: Mapping[str, Any], manifests: Mapping[str, Manifest], tables: Tables
    ) -> None:
        self.tables = tables
        self.items = {
            item["id"]: item
            for item in spec["items"]
            if item.get("dataset") is not None and (manifest_of(item, manifests) or {}).get("roles")
        }
        self._blocks = {key: item_blocks(item, tables) for key, item in self.items.items()}
        self._two_steps: dict[str, set[str]] = {}

    def before(self, ref: str, item: str) -> bool:
        dataset = self.items[item]["dataset"]
        if self.tables.dimension(ref) is None:
            return False
        if table_of(ref) == dataset:
            return True
        if dataset not in self._two_steps:
            found = within_two_steps(self.tables.relationships, dataset, self.tables.restricted)
            self._two_steps[dataset] = set(found)
        return table_of(ref) in self._two_steps[dataset]

    def now(self, ref: str, item: str) -> bool:
        return self.tables.related(self._blocks[item], [ref])


def _control(
    control: Mapping[str, Any], path: str, reach: _Reach, notes: list[Problem]
) -> Mapping[str, Any]:
    listed = control.get("targets")
    wanted = [item for item in reach.items if listed is None or item in listed]
    ref = control["field"]
    before = [item for item in wanted if reach.before(ref, item)]
    now = [item for item in wanted if reach.now(ref, item)]
    lost = [item for item in before if item not in now]
    if lost:
        notes.append(
            {
                "path": path,
                "message": f"The filter {control.get('label') or control['id']!r} no longer "
                f"filters {', '.join(lost)}: the model does not relate {ref!r} to what "
                f"{'it shows' if len(lost) == 1 else 'they show'} any more.",
            }
        )
    if any(item not in before for item in now):
        return {**control, "targets": before}
    return control


def _matrix(
    spec: Mapping[str, Any],
    manifests: Mapping[str, Manifest],
    reach: _Reach,
    notes: list[Problem],
) -> dict[str, dict[str, str]]:
    matrix: dict[str, dict[str, str]] = {}
    for index, source in enumerate(spec["items"]):
        if source["id"] not in reach.items or not interactions.can_cross_filter(source, manifests):
            continue
        refs = interactions.selectable_fields(source, reach.tables)
        more: dict[str, list[str]] = {}
        for target in reach.items:
            if target == source["id"]:
                continue
            before = {ref for ref in refs if reach.before(ref, target)}
            added = [ref for ref in refs if ref not in before and reach.now(ref, target)]
            if added and not before:
                matrix.setdefault(source["id"], {})[target] = interactions.NONE
            elif added:  # some of its fields did: the matrix cannot say which
                for ref in added:
                    more.setdefault(ref, []).append(target)
        for ref, targets in more.items():
            notes.append(
                {
                    "path": f"/items/{index}",
                    "message": f"Selecting a value of {ref!r} in "
                    f"{source.get('title') or source['id']!r} now also filters "
                    f"{', '.join(targets)}. Set None in Edit interactions if it should not.",
                }
            )
    return matrix
