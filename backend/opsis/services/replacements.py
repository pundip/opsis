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
- is audited (`model.rls_redeclared`) with the input's rules and the new rule;
- is checked wherever it is saved from (the Model view, its YAML tab, a model file, the
  API or an MCP client): for each person with attributes and each role, whether it
  shows them a row they could not work out from their own rows of the inputs (more
  rows, or totals over rows the rules hide from them). Whoever saves it is warned
  (`wider_access`), and the result is audited (`model.rls_replacement_checked`). The
  Model view's form and every check without saving give the same answer first.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlglot import exp

from opsis.auth.principal import Principal, Role
from opsis.db.models import Dataset, User, WorkspaceModelVersion
from opsis.errors import ApiError
from opsis.semantic import model as semantic
from opsis.semantic.security import Security, Source, UserContext
from opsis.semantic.workspace import Workspace
from opsis.services import audit
from opsis.settings import Settings
from opsis.transforms import compile, gates
from opsis.transforms.build import Pinned
from opsis.transforms.definition import Checked
from opsis.transforms.gates import Refused
from opsis.transforms.run import RunFailed

if TYPE_CHECKING:
    from opsis.services.workspace_model import State

MAX_PEOPLE_CHECKED = 50
MAX_PEOPLE_NAMED = 10  # in one message; the audit log names them all

# A replacement a change writes, changes or confirms: its table, its place among the
# table's rules, the rule, and the input it replaces.
Declared = tuple[str, int, dict[str, Any], str]


def replacements(document: Mapping[str, Any]) -> list[tuple[str, int, dict[str, Any]]]:
    """Every rule in the document that replaces an input's: (table, index, rule)."""
    found = []
    for table, entry in sorted((document.get("tables") or {}).items()):
        for index, rule in enumerate(entry.get("rls") or []):
            if isinstance(rule, dict) and isinstance(rule.get("replaces"), dict):
                found.append((table, index, rule))
    return found


def _roles(rule: Mapping[str, Any]) -> tuple[str, ...]:
    """The roles a stored rule applies to."""
    return tuple(sorted(rule.get("applies_to_roles") or semantic.DEFAULT_RLS_ROLES))


def _key(table: str, rule: Mapping[str, Any]) -> tuple[Any, ...]:
    """What makes it the same replacement: change any of it, the roles included, and
    it is a new declaration, allowed, stamped, checked and audited as one."""
    replaces = rule.get("replaces") or {}
    return (
        table,
        rule.get("filter"),
        _roles(rule),
        replaces.get("table"),
        replaces.get("rulesHash"),
    )


def declared(document: Mapping[str, Any], previous: Mapping[str, Any]) -> list[Declared]:
    """The replacements `document` writes, changes or confirms (sends without their
    hash): all but those `previous` already holds as they are."""
    before = {_key(table, rule) for table, _, rule in replacements(previous)}
    return [
        (table, index, rule, str(rule["replaces"].get("table", "")))
        for table, index, rule in replacements(document)
        if _key(table, rule) not in before
    ]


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
    found = declared(stored, previous)
    problems: list[semantic.Problem] = []
    for table, index, _, input_name in found:
        path = f"/tables/{table}/rls/{index}/replaces"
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
    if problems:
        raise ApiError(422, "invalid_model", "The model is not valid.", problems)
    details = []
    for table, index, rule, input_name in found:
        current = security.rules_hash(input_name)
        rule["replaces"] = {"table": input_name, "rulesHash": current}
        details.append(
            {
                "table": table,
                "rule": index + 1,
                "replaces": input_name,
                "filter": rule.get("filter"),
                "roles": list(_roles(rule)),
                "inputRules": [
                    {"rule": item["rule"], "roles": item["roles"]}
                    for item in security._rule_list(input_name, ())
                ],
                "rulesHash": current,
            }
        )
    return details


# ---- would a replacement show someone more? -------------------------------------------


def _people(db: Session) -> tuple[list[tuple[str, UserContext]], int]:
    """Each role with no attributes, and each person with attributes, up to
    `MAX_PEOPLE_CHECKED`; and how many people that leaves out."""
    users = [
        user
        for user in db.scalars(
            select(User).where(User.is_builtin.is_(False)).order_by(User.display_name)
        )
        if user.attributes
    ]
    roles = (Role.VIEWER, Role.EDITOR, Role.ADMIN)
    room = MAX_PEOPLE_CHECKED - len(roles)
    found = [
        (
            f"{user.display_name} ({user.role})",
            UserContext(user.role, user.email, dict(user.attributes or {})),
        )
        for user in users[:room]
    ]
    for role in roles:
        found.append(
            (f"Anyone with the {role.value} role and no attributes", UserContext(role.value))
        )
    return found, len(users[room:])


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
    kept: Mapping[str, Pinned],
) -> dict[str, Any]:
    """For one person: the rows the replacement shows them, the rows worked out from
    their own rows of the inputs, and how many shown rows are not among those."""
    from opsis.services import transforms

    shown_scan, _ = workspace.security.scan(source, user)
    reads = list(dict.fromkeys(name for step in checked.steps for name in step.inputs))
    person = transforms.person_inputs(workspace, user, reads, kept)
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


@dataclass(frozen=True)
class _Trial:
    """What comparing one replacement needs, read from the database beforehand."""

    workspace: Workspace
    source: Source
    checked: Checked
    total: int  # rows of the built table
    kept: Mapping[str, Pinned]  # the raw data and the history that it reads


def _trial(
    db: Session, settings: Settings, state: State, document: Mapping[str, Any], table: str
) -> _Trial:
    """`table` in `document` (a whole model whose replacements are stamped)."""
    from opsis.services import transforms, workspace_model

    dataset = transforms.by_name(db, table)
    row = None if dataset is None else transforms.current_version(db, dataset)
    if row is None or table not in state.rows:
        raise ApiError(409, "no_data", f"{table} has no data yet. Wait for its build.")
    workspace = workspace_model.workspace_of(settings, state, document)
    checked = transforms.checked_for(db, None, row.definition)
    if not checked.ok:
        raise ApiError(
            409, "invalid_transform", f"{table}'s newest version does not run. Fix it first."
        )
    total = int(state.rows[table][1].row_count or 0)
    kept = transforms.pinned_kept(db, settings, checked.inputs)
    return _Trial(workspace, workspace.sources[table], checked, total, kept)


def _compare_everyone(
    settings: Settings,
    runtime: Any,
    trial: _Trial,
    everyone: Sequence[tuple[str, UserContext]],
) -> list[dict[str, Any]]:
    """For each person: the rows the replacement shows them, the rows they could work
    out from their own rows of the inputs, and how many shown rows are not among those
    (totals over rows the rules hide from them count)."""
    people = []
    for label, user in everyone:
        try:
            found = _compare(
                settings,
                runtime,
                trial.workspace,
                trial.source,
                user,
                trial.checked,
                trial.total,
                trial.kept,
            )
        except (ApiError, Refused) as exc:
            found = {"error": exc.message}
        except RunFailed as exc:
            # A value from a row could be in the message: only the kind is shown.
            error = exc.error
            found = {"error": error.message if error.data_free else error.title}
        people.append({"who": label, **found})
    return people


def wider_access(
    db: Session,
    settings: Settings,
    runtime: Any,
    actor: Principal,
    table: str,
    rule: Mapping[str, Any],
) -> dict[str, Any]:
    """The Model view's check of a replacement before it is saved: the comparison for
    each person with attributes and each role, and who would see more."""
    from opsis.services import transforms, workspace_model

    dataset = transforms.by_name(db, table)
    allowed = workspace_model.visible_to(db, actor)
    if dataset is None or dataset.kind != "transform" or table not in allowed:
        raise ApiError(404, "not_found", f"There is no transform called {table!r}.")
    state = workspace_model.current(db)
    replaces = str((rule.get("replaces") or {}).get("table", ""))
    document = copy.deepcopy(state.effective)
    entry = document["tables"].get(table)
    if entry is None:
        raise ApiError(409, "no_data", f"{table} has no data yet. Wait for its build.")
    entry["rls"] = [
        *(entry.get("rls") or []),
        {**copy.deepcopy(dict(rule)), "replaces": {"table": replaces}},
    ]
    found = workspace_model.schema_check(settings, document, state)
    if found:
        raise ApiError(422, "invalid_model", "The rule is not valid.", found)
    document = _stamped(settings, state, document, [(table, len(entry["rls"]) - 1)])
    trial = _trial(db, settings, state, document, table)
    everyone, left_out = _people(db)
    db.rollback()  # no transaction open while the queries run
    people = _compare_everyone(settings, runtime, trial, everyone)
    return {
        "table": table,
        "replaces": replaces,
        "people": people,
        "wider": [p["who"] for p in people if p.get("more")],
        "peopleNotChecked": left_out,
    }


def _stamped(
    settings: Settings,
    state: State,
    document: Mapping[str, Any],
    places: Sequence[tuple[str, int]],
) -> dict[str, Any]:
    """The document with the replacements at `places` (table, index) confirmed against
    their inputs' rules as the document has them, as a save does."""
    from opsis.services import workspace_model

    result = copy.deepcopy(dict(document))
    hashes = workspace_model.workspace_of(settings, state, result).security
    for table, index in places:
        replaces = result["tables"][table]["rls"][index]["replaces"]
        replaces["rulesHash"] = hashes.rules_hash(str(replaces.get("table", "")))
    return result


# ---- wherever one is saved from: warn, and audit what the check found --------------------


@dataclass(frozen=True)
class Finding:
    """What the check found for one replacement a change declares."""

    table: str
    index: int
    replaces: str
    wider: tuple[str, ...] = ()  # who sees rows they could not work out themselves
    not_checked: tuple[str, ...] = ()  # the people whose comparison failed
    left_out: int = 0  # people past the most that are checked
    error: str | None = None  # why nothing could be checked

    def warnings(self) -> list[dict[str, Any]]:
        """Nothing when everyone was checked and nobody sees more."""
        about = {
            "path": f"/tables/{self.table}/rls/{self.index}",
            "table": self.table,
            "replaces": self.replaces,
        }
        found: list[dict[str, Any]] = []
        if self.wider:
            found.append(
                {
                    "code": "wider_access",
                    **about,
                    "people": list(self.wider),
                    "message": f"Rule {self.index + 1} of {self.table}, in place of the rules of "
                    f"{self.replaces}, gives wider access: {_named(self.wider)} would see rows of "
                    f"{self.table} made from rows of {self.replaces} they may not see. Keep it "
                    "only if that is meant; otherwise narrow its filter.",
                }
            )
        unknown = None
        if self.error:
            unknown = f"could not be checked. {self.error}"
        elif self.not_checked:
            unknown = f"could not be checked for {_named(self.not_checked)}."
        elif self.left_out:
            unknown = (
                f"was not checked for {self.left_out} more people with attributes (at most "
                f"{MAX_PEOPLE_CHECKED} people and roles are checked)."
            )
        if unknown:
            found.append(
                {
                    "code": "wider_access_not_checked",
                    **about,
                    "message": f"Whether rule {self.index + 1} of {self.table} shows anyone more "
                    f"than the rules of {self.replaces} let them see {unknown}",
                }
            )
        return found


def _named(people: Sequence[str]) -> str:
    shown = ", ".join(people[:MAX_PEOPLE_NAMED])
    more = len(people) - MAX_PEOPLE_NAMED
    return f"{shown} and {more} more" if more > 0 else shown


def check_declared(
    db: Session,
    settings: Settings,
    runtime: Any,
    state: State,
    document: Mapping[str, Any],
    places: Sequence[tuple[str, int]],
) -> list[Finding]:
    """The check for the replacements at `places` (table, index) of `document`, a whole
    valid model: the one just saved, or one about to be. It ends the database
    transaction before it reads any data."""
    if not places:
        return []
    document = _stamped(settings, state, document, places)
    found: list[tuple[Finding, _Trial | None]] = []
    for table, index in places:
        replaces = str(document["tables"][table]["rls"][index]["replaces"]["table"])
        try:
            trial = _trial(db, settings, state, document, table)
        except ApiError as exc:
            found.append((Finding(table, index, replaces, error=exc.message), None))
            continue
        found.append((Finding(table, index, replaces), trial))
    everyone, left_out = _people(db)
    db.rollback()
    result = []
    for finding, ready in found:
        if ready is not None:
            people = _compare_everyone(settings, runtime, ready, everyone)
            finding = replace(
                finding,
                wider=tuple(p["who"] for p in people if p.get("more")),
                not_checked=tuple(p["who"] for p in people if p.get("error")),
                left_out=left_out,
            )
        result.append(finding)
    return result


def warnings_before(
    db: Session,
    settings: Settings,
    runtime: Any,
    state: State,
    document: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """The warnings a save of `document` (a whole valid model) would give about the
    replacements it declares. It ends the database transaction."""
    places = [(table, index) for table, index, _, _ in declared(document, state.stored)]
    findings = check_declared(db, settings, runtime, state, document, places)
    return [warning for finding in findings for warning in finding.warnings()]


def record(
    db: Session, actor: Principal, author_type: str, version: int, findings: Sequence[Finding]
) -> None:
    """Audit what the check found for the replacements a save declared, so the log says
    when one gives wider access, wherever it was saved from."""
    for finding in findings:
        detail: dict[str, Any] = {
            "table": finding.table,
            "rule": finding.index + 1,
            "replaces": finding.replaces,
            "version": version,
            "widerAccess": list(finding.wider),
        }
        if finding.error:
            detail["notChecked"] = finding.error
        elif finding.not_checked:
            detail["notChecked"] = list(finding.not_checked)
        if finding.left_out:
            detail["peopleNotChecked"] = finding.left_out
        audit.record(
            db,
            action="model.rls_replacement_checked",
            actor=actor,
            actor_type=author_type,
            target_type="workspace_model",
            target_id=finding.table,
            detail=detail,
        )
    db.commit()
