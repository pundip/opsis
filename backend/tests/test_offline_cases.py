"""What an exported file is told, and what its engine is tested with (ADR-044).

The engine itself is TypeScript: frontend/src/offline/engine/engine.test.ts compares it
with the answers in `offline_cases.json.gz`. Here those are compared with the server as it
is now, so a rule that is changed on one side only is found.
"""

from __future__ import annotations

import gzip
import json
import random
from base64 import b64decode
from pathlib import Path
from typing import Any

from opsis.dashboards import interactions, slicers
from opsis.semantic.relationships import LoopError
from tests import offline_cases
from tests.offline_cases import AU, MANIFESTS
from tests.test_cube import random_workspace


def _unpacked(text: str) -> bytes:
    return gzip.decompress(b64decode(text))


def _readable(file: dict[str, Any]) -> dict[str, Any]:
    """A file's contents without their compression, which another zlib does differently."""
    return {
        **file,
        "model": json.loads(_unpacked(file["model"])),
        "values": [json.loads(_unpacked(one)) for one in file["values"]],
        "cubes": [{**cube, "data": _unpacked(cube["data"]).hex()} for cube in file["cubes"]],
    }


def test_the_engine_is_tested_with_what_the_server_answers_now() -> None:
    """When this fails because a rule was meant to change, write the cases again (the
    docstring of `offline_cases.py` says how) and run the engine's tests."""
    kept = json.loads(gzip.decompress(offline_cases.KEPT.read_bytes()))
    made = json.loads(gzip.decompress(offline_cases.written(offline_cases.make(16, 3))))
    for name, rules in made["rules"].items():
        assert kept["rules"][name] == rules, name
    assert len(kept["dashboards"]) == len(made["dashboards"])
    for number, (before, now) in enumerate(
        zip(kept["dashboards"], made["dashboards"], strict=True)
    ):
        assert _readable(before["file"]) == _readable(now["file"]), f"dashboard {number}"
        assert before["asked"] == now["asked"], f"dashboard {number}"


def _something(slicer: dict[str, Any]) -> Any:
    """A selection that filters, whatever the slicer is."""
    options, level = slicers.options(slicer), slicers.levels(slicer)[0]
    if options["type"] == "between":
        return {"min": 1}
    if options["type"] == "date":
        days = {"from": "2026-07-01", "to": "2026-07-31"}
        return {"relative": "this_month"} if options["dateMode"] == "relative" else days
    value: Any = 1 if level.field.endswith(".amount") and level.grain is None else "2026-07-01"
    return [[value]] if options["type"] == "hierarchy" else [value]


def test_a_file_is_told_of_everything_that_can_filter_a_tile(tmp_path: Path) -> None:
    """A file has no model to ask whether a filter reaches a tile: it is told beforehand
    (`reaching`). That must be what Opsis does when something is chosen (`applied`)."""
    rng = random.Random(5)
    found = {"filter": 0, "highlight": 0, "none": 0}
    for number in range(40):
        try:
            board = offline_cases._Board(rng, random_workspace(rng, tmp_path / str(number)))
        except LoopError:
            continue
        spec = board.spec
        for source in [*spec["filters"], *(i["slicer"] for i in slicers.slicers(spec))]:
            source.pop("default", None)  # so that only one thing is ever chosen

        def reacts(target: dict[str, Any], state: dict[str, Any]) -> str:
            applied = interactions.applied(
                spec, target, board.tables, interactions.view_state(state), AU,  # noqa: B023
                highlights=interactions.capability(target, MANIFESTS, "highlight"),
            )  # fmt: skip
            return "filter" if applied.filters else "highlight" if applied.highlights else "none"

        for target in spec["items"]:
            told = interactions.reaching(spec, target, board.tables, MANIFESTS)
            asked: list[tuple[dict[str, Any], str]] = []
            for control in spec["filters"]:
                chosen = {"dateRange": {"from": "2026-07-01"}, "multiSelect": ["ash"]}
                state = {"filters": {control["id"]: chosen.get(control["type"], "ash")}}
                asked.append((state, "filter" if control["id"] in told.controls else "none"))
            for slicer in slicers.slicers(spec):
                key = slicers.selection_key(slicer)
                how = told.slicers[key][1] if key in told.slicers else "none"
                asked.append(({"slicers": {key: _something(slicer)}}, how))
            for source in spec["items"]:
                if not spec["interactions"]["crossFilter"]:
                    continue
                if not interactions.can_cross_filter(source, MANIFESTS):
                    continue
                how, fields = told.visuals.get(source["id"], ("none", ()))
                for ref in interactions.selectable_fields(source, board.tables):
                    click = {"source": source["id"], "field": ref, "values": ["ash"]}
                    asked.append(({"cross": [click]}, how if ref in fields else "none"))
            for state, expected in asked:
                assert reacts(target, state) == expected, (target, state)
                found[expected] += 1
    assert min(found.values()) > 10, found
