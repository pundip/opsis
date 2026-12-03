"""Rules that replace the rules a transform's table inherits (R4, ADR-032).

When an input's rule cannot be carried onto a transform's columns, the transform's
table shows no rows to the people the rule applies to, until a rule of the
transform's table `replaces` that input. Such a rule:

- may be written only by someone who may edit the input's rules: who may use the
  input, and an admin when an admin (or Opsis itself, in a migration) last set the
  rules that limit it, or when an admin restricted it;
- is stamped on save with the input's rules hash (`Security.rules_hash`): when
  anything that decides who sees which rows of the input changes, the replacement
  stops counting and the table denies again until someone confirms it;
- is audited (`model.rls_redeclared`) with the input's rules and the new rule.

`wider_access` is the Model view's warning: for each person with attributes and each
role, whether the replacement would show them a row they could not work out from their
own rows of the inputs (more rows, or totals over rows the rules hide from them).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlglot import exp

from opsis.auth.principal import Principal, Role
from opsis.db.models import Dataset, User, WorkspaceModelVersion
from opsis.errors import ApiError
from opsis.semantic import model as semantic
from opsis.semantic.security import Security, Source, UserContext
from opsis.semantic.workspace import Workspace
from opsis.settings import Settings
from opsis.transforms import compile, gates
from opsis.transforms.definition import Checked
from opsis.transforms.gates import Refused
from opsis.transforms.run import RunFailed

MAX_PEOPLE_CHECKED = 50


def replacements(document: Mapping[str, Any]) -> list[tuple[str, int, dict[str, Any]]]:
    """Every rule in the document that replaces an input's: (table, index, rule)."""
    found = []
    for table, entry in sorted((document.get("tables") or {}).items()):
        for index, rule in enumerate(entry.get("rls") or []):
            if isinstance(rule, dict) and isinstance(rule.get("replaces"), dict):
                found.append((table, index, rule))
    return found


def _key(table: str, rule: Mapping[str, Any]) -> tuple[Any, ...]:
    replaces = rule.get("replaces") or {}
    roles = rule.get("roles")
    return (
        table,
        rule.get("filter"),
        tuple(sorted(roles)) if isinstance(roles, list) else None,
        replaces.get("table"),
        replaces.get("rulesHash"),
    )


def _rls(definition: Mapping[str, Any] | None, table: str) -> list[Any]:
    entry = ((definition or {}).get("tables") or {}).get(table) or {}
    return list(entry.get("rls") or [])


def rules_set_by_admin(db: Session, table: str) -> bool:
    """Whether the rules of `table` were last changed by an admin, or by Opsis itself
    (a migration): then only an admin may replace them."""
    rows = db.execute(
        select(
            WorkspaceModelVersion.definition,
            WorkspaceModelVersion.author_type,
            WorkspaceModelVersion.author_id,
        ).order_by(WorkspaceModelVersion.version.desc())
    ).all()
    history = [(author_type, author_id, _rls(d, table)) for d, author_type, author_id in rows]
    for index, (author_type, author_id, rules) in enumerate(history):
        older = history[index + 1][2] if index + 1 < len(history) else []
        if rules == older:
            continue
        if author_type == "system" or author_id is None:
            return True
        author = db.get(User, author_id)
        return author is None or author.role == Role.ADMIN.value
    return False


def _ruled_tables(closure: Mapping[str, Any]) -> set[str]:
    """The tables whose own rules a rules hash covers."""
    found: set[str] = set()
    if closure.get("rules"):
        found.add(str(closure.get("table")))
    for edge in closure.get("edges") or []:
        found |= _ruled_tables(edge.get("rules") or {})
    for item in closure.get("inputs") or []:
        found |= _ruled_tables(item)
    return found


def admin_only(db: Session, security: Security, input_name: str) -> list[str]:
    """Why only an admin may replace `input_name`'s rules (empty: anyone allowed)."""
    reasons = []
    dataset = db.scalar(select(Dataset).where(Dataset.name == input_name))
    if dataset is not None and dataset.restricted and dataset.restricted_by_admin:
        reasons.append(f"an admin restricted {input_name}")
    for table in sorted(_ruled_tables(security._closure(input_name, ()))):
        if rules_set_by_admin(db, table):
            reasons.append(f"an admin set the rules of {table}")
    return reasons


def stamp(
    db: Session,
    actor: Principal,
    stored: dict[str, Any],
    previous: Mapping[str, Any],
    security: Security,
    inputs_of: Mapping[str, set[str]],
    kinds: Mapping[str, str],
    allowed: Any,
) -> list[dict[str, Any]]:
    """Check each replacement a save declares (new, changed, or sent without its
    hash to confirm it), and stamp it with its input's rules hash. Unchanged ones keep
    theirs. Returns the audit details, one per declaration. `stored` is changed."""
    before = {_key(table, rule) for table, _, rule in replacements(previous)}
    declared = []
    problems: list[semantic.Problem] = []
    for table, index, rule in replacements(stored):
        if _key(table, rule) in before:
            continue
        path = f"/tables/{table}/rls/{index}/replaces"
        input_name = str(rule["replaces"].get("table", ""))
        if kinds.get(table) != "transform":
            problems.append(
                {"path": path, "message": "Only a transform's table can replace an input's rules."}
            )
            continue
        if input_name not in inputs_of.get(table, set()) or input_name not in allowed:
            problems.append(
                {"path": path, "message": f"{table} does not read a table called {input_name!r}."}
            )
            continue
        reasons = admin_only(db, security, input_name)
        if reasons and not actor.is_admin:
            raise ApiError(
                403,
                "forbidden",
                f"Only an admin can replace the rules {table} inherits from {input_name}: "
                f"{' and '.join(reasons)}.",
                [{"path": path, "message": "Ask an admin to write or confirm this rule."}],
            )
        declared.append((table, index, rule, input_name))
    if problems:
        raise ApiError(422, "invalid_model", "The model is not valid.", problems)
    details = []
    for table, index, rule, input_name in declared:
        current = security.rules_hash(input_name)
        rule["replaces"] = {"table": input_name, "rulesHash": current}
        details.append(
            {
                "table": table,
                "rule": index + 1,
                "replaces": input_name,
                "filter": rule.get("filter"),
                "roles": rule.get("roles") or list(semantic.DEFAULT_RLS_ROLES),
                "inputRules": [
                    {"rule": item["rule"], "roles": item["roles"]}
                    for item in security._rule_list(input_name, ())
                ],
                "rulesHash": current,
            }
        )
    return details


# ---- would a replacement show someone more? -------------------------------------------


def _people(db: Session) -> list[tuple[str, UserContext]]:
    """Each person with attributes, and each role with none."""
    found: list[tuple[str, UserContext]] = []
    users = db.scalars(
        select(User).where(User.is_builtin.is_(False)).order_by(User.display_name)
    ).all()
    for user in users:
        if user.attributes:
            label = f"{user.display_name} ({user.role})"
            found.append((label, UserContext(user.role, user.email, dict(user.attributes))))
    for role in (Role.VIEWER, Role.EDITOR, Role.ADMIN):
        found.append(
            (f"Anyone with the {role.value} role and no attributes", UserContext(role.value))
        )
    return found[:MAX_PEOPLE_CHECKED]


def _as_text(query: exp.Query, names: list[str], alias: str) -> exp.Select:
    """The query's columns, each as text, so two queries' rows compare whatever types
    the build stored them as."""
    return exp.select(
        *[exp.cast(exp.column(n, quoted=True), "VARCHAR").as_(n, quoted=True) for n in names]
    ).from_(query.subquery(alias))


def _count(query: exp.Query) -> str:
    return compile.sql_of(compile.counted(query))


def _compare(
    settings: Settings,
    runtime: Any,
    workspace: Workspace,
    source: Source,
    user: UserContext,
    checked: Checked,
    total: int,
) -> dict[str, Any]:
    """For one person: the rows the replacement shows them, the rows worked out from
    their own rows of the inputs, and how many shown rows are not among those."""
    from opsis.services import transforms

    shown_scan, _ = workspace.security.scan(source, user)
    reads = list(dict.fromkeys(name for step in checked.steps for name in step.inputs))
    person = transforms.person_inputs(workspace, user, reads)
    query, used = compile.chain(checked.steps, person.inputs)
    ready = compile.compiled(query, used)
    files = list(dict.fromkeys([*ready.files, *compile.scan_files(shown_scan)]))
    tables = [name for name, _ in ready.tables]
    names = list(source.columns)
    extra = exp.except_(
        _as_text(shown_scan, names, "__opsis_shown"),
        _as_text(query, names, "__opsis_computed"),
        distinct=False,
    )
    statements = {
        "shown": _count(shown_scan),
        "computed": _count(query),
        "extra": _count(extra),
    }
    if not person.limited:
        # Every row of every input: worked out, it is the built table itself.
        statements = {"shown": statements["shown"]}
    for sql in statements.values():
        gates.check_duckdb(sql, files=files, tables=tables)
    counts: dict[str, int] = {}
    with (
        transforms.query_slot(runtime, settings),
        transforms.person_session(settings, files) as session,
    ):
        session.materialize(ready.tables)
        for key, sql in statements.items():
            counts[key] = int(session.scalar(sql) or 0)
            if key == "shown" and counts[key] == 0:
                break  # it shows them nothing
    shown = counts["shown"]
    computed = counts.get("computed", total if not person.limited else 0)
    extra_rows = counts.get("extra", 0)
    return {
        "fromInputs": computed,
        "withReplacement": shown,
        "notFromInputs": extra_rows,
        "more": extra_rows > 0,
    }


def wider_access(
    db: Session,
    settings: Settings,
    runtime: Any,
    actor: Principal,
    table: str,
    rule: Mapping[str, Any],
) -> dict[str, Any]:
    """For each person with attributes and each role: the rows the replacement shows
    them from the built table, the rows they could work out from their own rows of its
    inputs, and how many shown rows are not among those (totals over rows the rules
    hide from them count). Lists who would see more."""
    from opsis.services import transforms, workspace_model

    dataset = transforms.by_name(db, table)
    allowed = workspace_model.visible_to(db, actor)
    if dataset is None or dataset.kind != "transform" or table not in allowed:
        raise ApiError(404, "not_found", f"There is no transform called {table!r}.")
    row = transforms.current_version(db, dataset)
    state = workspace_model.current(db)
    if row is None or table not in state.rows:
        raise ApiError(409, "no_data", f"{table} has no data yet. Wait for its build.")
    replaces = str((rule.get("replaces") or {}).get("table", ""))
    document = copy.deepcopy(state.effective)
    entry = document["tables"].setdefault(table, {})
    trial: dict[str, Any] = {**dict(rule), "replaces": {"table": replaces}}
    entry["rls"] = [*(entry.get("rls") or []), trial]
    # Stamped as a save would, so the trial counts.
    hashes = workspace_model.workspace_of(settings, state, document).security
    trial["replaces"]["rulesHash"] = hashes.rules_hash(replaces)
    workspace = workspace_model.workspace_of(settings, state, document)
    source = workspace.sources[table]
    checked = transforms.checked_for(db, None, row.definition)
    if not checked.ok:
        raise ApiError(
            409, "invalid_transform", f"{table}'s newest version does not run. Fix it first."
        )
    total = int(state.rows[table][1].row_count or 0)
    everyone = _people(db)
    db.rollback()  # no transaction open while the queries run
    people = []
    for label, user in everyone:
        try:
            found = _compare(settings, runtime, workspace, source, user, checked, total)
        except ApiError as exc:
            found = {"error": exc.message}
        except Refused as exc:
            found = {"error": exc.message}
        except RunFailed as exc:
            # A value from a row could be in the message: only the kind is shown.
            error = exc.error
            found = {"error": error.message if error.data_free else error.title}
        people.append({"who": label, **found})
    return {
        "table": table,
        "replaces": replaces,
        "people": people,
        "wider": [p["who"] for p in people if p.get("more")],
    }
