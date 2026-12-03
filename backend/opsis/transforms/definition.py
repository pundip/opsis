"""A transform's definition (spec/transform.schema.json), read and checked (ADR-040).

A definition is either steps (each one SELECT that may read the step before it as
`prev`) or one query. Here a query is one step, with the id `query`, so everything
else (gates, previews, builds, diffs) treats both the same way.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from opsis.semantic import model as semantic
from opsis.transforms import gates
from opsis.transforms.gates import Refused

QUERY_STEP = "query"
# Same as a dataset's name (spec identifier). Names starting with __opsis are Opsis's own.
NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
RESERVED_NAMES = {"prev"}


@dataclass(frozen=True)
class Step:
    id: str
    name: str
    sql: str
    enabled: bool = True
    action: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Definition:
    name: str
    label: str
    description: str
    mode: str  # steps | query
    steps: tuple[Step, ...]
    timeout_seconds: int | None = None
    memory_limit_mb: int | None = None

    @property
    def enabled(self) -> tuple[Step, ...]:
        return tuple(step for step in self.steps if step.enabled)

    def step(self, step_id: str) -> Step | None:
        return next((step for step in self.steps if step.id == step_id), None)


def name_problem(name: str) -> str | None:
    """Why `name` cannot name a transform, or None."""
    if not NAME_RE.match(name):
        return (
            "Use lower-case letters, digits and underscores, starting with a letter (for "
            "example gifts_clean)."
        )
    if name.startswith(gates.RESERVED) or name in RESERVED_NAMES:
        return f"{name!r} is a name Opsis keeps for itself. Choose another."
    return None


def schema_problems(spec_dir: Any, document: Any) -> list[semantic.Problem]:
    validator = semantic.schema_validator(spec_dir, "transform.schema.json")
    return semantic.schema_problems(validator, document)


def problems(document: Mapping[str, Any]) -> list[semantic.Problem]:
    """What the schema cannot say: step ids are unique, and the name is allowed."""
    found: list[semantic.Problem] = []
    reason = name_problem(str(document.get("name", "")))
    if reason:
        found.append({"path": "/name", "message": reason})
    seen: set[str] = set()
    for index, step in enumerate(document.get("steps") or []):
        step_id = step.get("id")
        if step_id in seen:
            found.append(
                {"path": f"/steps/{index}/id", "message": f"Two steps have the id {step_id!r}."}
            )
        seen.add(step_id)
    return found


def parse(document: Mapping[str, Any]) -> Definition:
    """A schema-valid definition, read."""
    build = document.get("build") or {}
    if document.get("mode") == "query":
        steps: tuple[Step, ...] = (Step(QUERY_STEP, "Query", str(document["query"])),)
    else:
        steps = tuple(
            Step(
                id=str(step["id"]),
                name=str(step["name"]),
                sql=str(step["sql"]),
                enabled=bool(step.get("enabled", True)),
                action=step.get("action"),
            )
            for step in document.get("steps") or []
        )
    return Definition(
        name=str(document["name"]),
        label=str(document.get("label") or document["name"]),
        description=str(document.get("description") or ""),
        mode=str(document.get("mode", "steps")),
        steps=steps,
        timeout_seconds=build.get("timeoutSeconds"),
        memory_limit_mb=build.get("memoryLimitMb"),
    )


@dataclass(frozen=True)
class StepProblem:
    """Why a step cannot run: its index in the definition, and the gate that said so."""

    index: int
    step: Step
    message: str
    gate: int

    def as_problem(self, mode: str) -> semantic.Problem:
        path = "/query" if mode == "query" else f"/steps/{self.index}/sql"
        return {"path": path, "message": f"{self.step.name}: {self.message}"}


@dataclass(frozen=True)
class Checked:
    """A definition through gate 1: each step switched on, checked (in order), the
    datasets and transforms they read, what is wrong with them (`problems`), and what
    is wrong with steps that are switched off (`warnings`: checked again when one is
    switched on)."""

    definition: Definition
    steps: tuple[gates.Checked, ...]  # one per enabled step, in order
    indexes: tuple[int, ...]  # each checked step's index in definition.steps
    inputs: tuple[str, ...]
    problems: tuple[StepProblem, ...]
    warnings: tuple[StepProblem, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.problems


def check(definition: Definition, usable: Collection[str]) -> Checked:
    """Gate 1 for every step. A step that is switched off is checked too (so turning it
    on cannot bring in something the gates refuse), but only steps that are on count
    as inputs. `usable` is the datasets and transforms the person may read."""
    found: list[gates.Checked] = []
    indexes: list[int] = []
    problems_found: list[StepProblem] = []
    warnings: list[StepProblem] = []
    inputs: dict[str, None] = {}
    before_on = False
    for index, step in enumerate(definition.steps):
        try:
            checked = gates.check(step.sql, usable=usable, prev=index > 0)
        except Refused as exc:
            problem = StepProblem(index, step, exc.message, exc.gate)
            (problems_found if step.enabled else warnings).append(problem)
            before_on = before_on or step.enabled
            continue
        if step.enabled:
            if checked.reads_prev and not before_on:
                problems_found.append(
                    StepProblem(
                        index,
                        step,
                        "prev means the step before this one, and no step before it is "
                        "switched on.",
                        1,
                    )
                )
            found.append(checked)
            indexes.append(index)
            for name in checked.inputs:
                inputs.setdefault(name)
            before_on = True
    if not definition.enabled:
        problems_found.append(
            StepProblem(
                0,
                definition.steps[0],
                "A transform needs at least one step that is switched on.",
                1,
            )
        )
    return Checked(
        definition,
        tuple(found),
        tuple(indexes),
        tuple(inputs),
        tuple(problems_found),
        tuple(warnings),
    )


def as_document(definition: Mapping[str, Any]) -> dict[str, Any]:
    """A copy with keys in the schema's order (as people read them)."""
    order = ["name", "label", "description", "mode", "steps", "query", "build"]
    copy = {key: definition[key] for key in order if key in definition}
    copy.update({k: v for k, v in definition.items() if k not in copy})
    return copy


def step_diff(old: Mapping[str, Any] | None, new: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What changed between two versions, step by step (steps keep their ids)."""
    old_steps = _steps_by_id(old or {})
    new_steps = _steps_by_id(new)
    changes: list[dict[str, Any]] = []
    old_order = list(old_steps)
    new_order = list(new_steps)
    for step_id, step in new_steps.items():
        before = old_steps.get(step_id)
        if before is None:
            changes.append({"step": step_id, "name": step.get("name"), "change": "added"})
            continue
        fields = [
            key
            for key in ("name", "sql", "enabled")
            if before.get(key, True if key == "enabled" else None)
            != step.get(key, True if key == "enabled" else None)
        ]
        if fields:
            entry: dict[str, Any] = {
                "step": step_id,
                "name": step.get("name"),
                "change": "changed",
                "fields": fields,
            }
            if "sql" in fields:
                entry["before"] = before.get("sql")
                entry["after"] = step.get("sql")
            changes.append(entry)
    for step_id, step in old_steps.items():
        if step_id not in new_steps:
            changes.append({"step": step_id, "name": step.get("name"), "change": "removed"})
    kept_old = [s for s in old_order if s in new_steps]
    kept_new = [s for s in new_order if s in old_steps]
    if kept_old != kept_new:
        changes.append({"change": "reordered", "order": new_order})
    for key in ("label", "description", "mode", "build"):
        if (old or {}).get(key) != new.get(key) and old is not None:
            changes.append({"change": "changed", "field": key})
    return changes


def _steps_by_id(document: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    if document.get("mode") == "query":
        return {QUERY_STEP: {"id": QUERY_STEP, "name": "Query", "sql": document.get("query")}}
    return {str(step.get("id")): step for step in document.get("steps") or []}


def single(name: str, sql: str, label: str | None = None) -> dict[str, Any]:
    """A definition with one step that reads `sql` (SQL Lab's Save as transform)."""
    document: dict[str, Any] = {"name": name, "mode": "steps"}
    if label:
        document["label"] = label
    document["steps"] = [{"id": "source", "name": "Source", "sql": sql}]
    return document


def step_ids(steps: Sequence[Mapping[str, Any]]) -> set[str]:
    return {str(step.get("id")) for step in steps}


def new_step_id(existing: Collection[str], base: str) -> str:
    """A step id that is not taken, from a hint such as an action's type."""
    stem = re.sub(r"[^a-z0-9_]+", "_", base.lower()).strip("_") or "step"
    if not stem[0].isalpha():
        stem = f"s_{stem}"
    stem = stem[:36]
    candidate, n = stem, 2
    while candidate in existing:
        candidate, n = f"{stem}_{n}", n + 1
    return candidate
