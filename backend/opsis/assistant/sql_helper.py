"""Ask the agent, in SQL Lab and the transform editor (BUILD_BRIEF_V2 4.4, ADR-040).

One request and no conversation: the person's words, the SQL they have (and its
error, to fix it) and the columns of the datasets and transforms they may use go to
the model. It may run drafts with `try_sql`, as the person (their rows only, a few at
a time), and answers with `propose_sql` (the SQL and what it does) or, to explain, in
words. Nothing is saved: the person puts the proposal in the editor, or not.

Bounded: at most MAX_MODEL_CALLS model calls and MAX_TRIES runs, within the
assistant's budgets of output tokens and time. Usage is recorded with the key it ran
on, and each request is audited as `assistant.sql_request`.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, TypeVar

import anyio.to_thread
from jsonschema import Draft202012Validator
from sqlalchemy.orm import Session

from opsis.assistant import choices
from opsis.assistant.loop import Totals
from opsis.assistant.providers import Call, Provider, ProviderError, ToolCall, ToolResult
from opsis.auth.principal import Permission
from opsis.db.models import AssistantUsage, UserApiKey
from opsis.errors import ApiError
from opsis.mcp import tools
from opsis.services import audit, sql_lab, transforms
from opsis.services.history import DATE_COLUMN

log = logging.getLogger("opsis.assistant")
T = TypeVar("T")

MAX_MODEL_CALLS = 6
MAX_TRIES = 4
TRY_ROWS = 10
PREVIEW_ROWS = 50
PER_CALL_MAX_TOKENS = 8_000
MIN_CALL_TOKENS = 1_000
MAX_SECONDS = 240
MAX_TABLES = 80
MAX_COLUMNS = 120
MAX_TEXT = 4_000

SYSTEM = """You help a person write SQL in Opsis, a business intelligence tool. Opsis runs \
the SQL with DuckDB over its datasets and transforms, as the person: they see only the rows \
they may see.

The rules for SQL here:
- One SELECT. WITH, joins, UNION, window functions and GROUP BY are fine. No other kind of \
statement.
- Read only the tables listed, by name. Never files, URLs, other databases, table functions \
such as read_csv, or system tables.
- In a transform step, `prev` is the step before it, with the columns listed for it. The first \
step reads datasets and transforms by name.
- Write DuckDB SQL. Quote a name with double quotes when it needs it. SELECT * EXCLUDE (...), \
SELECT * REPLACE (expr AS col) and SELECT * RENAME (old AS new) keep a step short.
- Keep it readable: clear names, one idea per step, and no more than the request needs.

How to work:
- Run a draft with try_sql to see its first rows, or the error and where it is. Fix it and \
try again: you have a few tries.
- When it works, call propose_sql with the SQL and a short explanation in plain English (one \
to three sentences): what it does and anything the person should check. Then stop. Nothing \
is saved: the person decides whether to use it.
- When asked to explain SQL, answer in plain English (a short paragraph or a few bullets) and \
do not call propose_sql.
- Never make up a table or column: use those listed, or those try_sql shows."""


def _helper_tool(name: str, title: str, description: str, schema: dict[str, Any]) -> tools.Tool:
    """A tool only this helper offers (its calls are run here, not by tools.call)."""

    def not_here(ctx: tools.ToolContext, db: Session, args: dict[str, Any]) -> Any:
        raise ApiError(404, "unknown_tool", f"{name} is not available here.")

    return tools.Tool(
        name, title, description, schema, not_here, "read", Permission.DATASETS_EDIT,
        assistant_only=True,
    )  # fmt: skip


TRY_SQL = _helper_tool(
    "try_sql",
    "Try SQL",
    "Run a draft and see its first rows (at most 10) and its columns, read as the person "
    "may see them, or the error and where it is. Nothing is saved. In the transform editor "
    "it runs as the step being written, so `prev` is the step before. "
    'Example input: {"sql": "SELECT fund, SUM(amount) AS total FROM gifts GROUP BY fund"}',
    {
        "type": "object",
        "properties": {"sql": {"type": "string", "minLength": 1, "maxLength": 20000}},
        "required": ["sql"],
        "additionalProperties": False,
    },
)
PROPOSE_SQL = _helper_tool(
    "propose_sql",
    "Propose SQL",
    "Give the person the SQL to use and a short explanation in plain English. They see it "
    "with a preview and choose whether to use it; nothing is saved. Call it once, last. "
    'Example input: {"sql": "SELECT * REPLACE (trim(fund) AS fund) FROM prev", '
    '"explanation": "Removes spaces at the start and end of each fund name."}',
    {
        "type": "object",
        "properties": {
            "sql": {"type": "string", "minLength": 1, "maxLength": 20000},
            "explanation": {"type": "string", "minLength": 1, "maxLength": 2000},
        },
        "required": ["sql", "explanation"],
        "additionalProperties": False,
    },
)
HELPER_TOOLS = (TRY_SQL, PROPOSE_SQL)


class Helper:
    """One request. `ask` holds what the editor sent: `where` ("sql_lab" or
    "transform"), `request` (the person's words), `sql`, `error` (to fix), `explain`,
    and for a transform the draft `definition` and the `stepId` being written."""

    def __init__(
        self,
        ctx: tools.ToolContext,
        provider: Provider,
        option: choices.Option | None,
        ask: Mapping[str, Any],
    ) -> None:
        self.ctx = ctx
        self.settings = ctx.settings
        self.provider = provider
        self.option = option
        self.ask = ask
        self.where = str(ask.get("where") or "sql_lab")
        self.totals = Totals()
        self.tries = 0
        self.started = time.monotonic()
        self.deadline = self.started + min(self.settings.assistant_timeout_seconds, MAX_SECONDS)
        self.proposal: dict[str, Any] | None = None
        self.answer = ""
        self.outcome = "done"
        self.failure: str | None = None

    # ---- plumbing ------------------------------------------------------------------

    async def _db(self, work: Callable[[Session], T]) -> T:
        def run() -> T:
            with self.ctx.session_factory() as db:
                return work(db)

        return await anyio.to_thread.run_sync(run)

    def _definition_with(self, sql: str) -> dict[str, Any]:
        """The draft transform with the step being written set to `sql`."""
        document = copy.deepcopy(dict(self.ask.get("definition") or {}))
        if document.get("mode") == "query":
            document["query"] = sql
            return document
        step_id = self.ask.get("stepId")
        for step in document.get("steps") or []:
            if step.get("id") == step_id:
                step["sql"] = sql
                step.pop("action", None)
                step["enabled"] = True
                return document
        raise ApiError(404, "not_found", f"There is no step {step_id!r} in the draft.")

    def _run(self, db: Session, sql: str, rows: int) -> dict[str, Any]:
        """Run SQL as the person: as SQL Lab does, or as the step being written."""
        runtime = self.ctx.runtime
        if self.where == "transform":
            step = (
                None
                if self.ask.get("definition", {}).get("mode") == "query"
                else self.ask.get("stepId")
            )
            return transforms.preview_step(
                db, self.settings, runtime, self.ctx.principal, self._definition_with(sql), step,
                limit=rows,
            )  # fmt: skip
        return sql_lab.run(
            db, self.settings, runtime, self.ctx.principal, sql, limit=rows, keep=False
        )

    # ---- what the model is told ----------------------------------------------------

    def _context(self, db: Session) -> str:
        lines: list[str] = []
        if self.where == "transform":
            document = self.ask.get("definition") or {}
            name = document.get("name") or "a new transform"
            steps = document.get("steps") or []
            index = next(
                (i for i, s in enumerate(steps) if s.get("id") == self.ask.get("stepId")), None
            )
            if document.get("mode") == "query" or index is None:
                lines.append(f"Where: the transform editor, writing the query of {name}.")
            else:
                lines.append(
                    f"Where: the transform editor, step {index + 1} of {len(steps)} "
                    f"({steps[index].get('name')!r}) of {name}."
                )
                earlier = [s for s in steps[:index] if s.get("enabled", True)]
                if earlier:
                    prev = self._prev_columns(db, document, str(earlier[-1].get("id")))
                    lines.append(f"`prev` (the step before, {earlier[-1].get('name')!r}): {prev}")
        else:
            lines.append("Where: SQL Lab, a query of its own (at most 1,000 rows come back).")
        lines.append("")
        lines.append("Tables you may read (name, kind: column type, ...):")
        listed = [t for t in sql_lab.schema(db, self.ctx.principal) if t["hasData"]]
        for table in listed[:MAX_TABLES]:
            columns = ", ".join(f"{c['name']} {c['type']}" for c in table["columns"][:MAX_COLUMNS])
            more = " ..." if len(table["columns"]) > MAX_COLUMNS else ""
            lines.append(f"- {table['name']} ({table['kind']}): {columns}{more}")
            if table["raw"]:
                lines.append(
                    f"- raw.{table['name']} (raw data): what each load of {table['name']} brought, "
                    "as its source gave it, before Opsis cleaned it"
                )
            if table["history"]:
                lines.append(
                    f"- history.{table['name']} (history): the rows of {table['name']} as they "
                    f"were at the end of each day that is kept, with that day in {DATE_COLUMN}"
                )
        if len(listed) > MAX_TABLES:
            lines.append(f"- ... and {len(listed) - MAX_TABLES} more tables.")
        sql = str(self.ask.get("sql") or "").strip()
        if sql:
            lines += ["", "The SQL now:", "```sql", sql[:MAX_TEXT], "```"]
        error = self.ask.get("error")
        if isinstance(error, Mapping) and error.get("message"):
            where = ""
            if error.get("line"):
                where = f" (line {error['line']}" + (
                    f", column {error['column']})" if error.get("column") else ")"
                )
            lines.append(f"It fails with: {str(error['message'])[:1000]}{where}")
        lines.append("")
        verb = "Explain this SQL" if self.ask.get("explain") else "The request"
        lines.append(f"{verb}: {str(self.ask.get('request') or '').strip()[:MAX_TEXT]}")
        return "\n".join(lines)

    def _prev_columns(self, db: Session, document: Mapping[str, Any], step_id: str) -> str:
        try:
            found = transforms.preview_step(
                db, self.settings, self.ctx.runtime, self.ctx.principal, document, step_id, limit=1
            )
        except ApiError as exc:
            return f"(not known: {exc.message})"
        if found.get("error"):
            return f"(not known: that step fails with {found['error'].get('message')})"
        return ", ".join(f"{c['name']} {c['type']}" for c in found.get("columns") or [])

    # ---- the request ---------------------------------------------------------------

    async def run(self) -> AsyncIterator[tuple[str, Any]]:
        """Events for the editor: `step` for each draft run, then `done`. Usage is
        recorded however the request ends, the person leaving included."""
        recorded = False
        try:
            try:
                async for event in self._work():
                    yield event
            except ProviderError as error:
                self.outcome = "error"
                self.failure = error.message
            except Exception:
                log.exception("assistant: the SQL request failed")
                self.outcome = "error"
                self.failure = (
                    "Something went wrong in the assistant. The details are in the server log."
                )
            preview = None
            if self.proposal is not None:
                sql = self.proposal["sql"]
                try:
                    preview = await self._db(lambda db: self._run(db, sql, PREVIEW_ROWS))
                except ApiError as exc:
                    preview = {"error": {"kind": "request", "message": exc.message}}
            recorded = True
            await self._finish()
            yield (
                "done",
                {
                    "outcome": self.outcome,
                    "proposal": self.proposal,
                    "answer": self.answer,
                    "preview": preview,
                    "tries": self.tries,
                    "message": self.failure or self._message(),
                },
            )
        finally:
            if not recorded:
                self.outcome = "stopped"
                with contextlib.suppress(BaseException):
                    await asyncio.shield(self._finish())

    async def _work(self) -> AsyncIterator[tuple[str, Any]]:
        history = [self.provider.user_message(await self._db(self._context))]
        await self.provider.check(None)
        while True:
            if self.totals.model_calls >= MAX_MODEL_CALLS:
                self.outcome = "budget"
                return
            remaining = self.settings.assistant_max_output_tokens - self.totals.output_tokens
            left = self.deadline - time.monotonic()
            if left <= 0:
                self.outcome = "timed_out"
                return
            if remaining < MIN_CALL_TOKENS:
                self.outcome = "budget"
                return
            call = Call(SYSTEM, HELPER_TOOLS, history, min(PER_CALL_MAX_TOKENS, remaining))
            try:
                reply = await asyncio.wait_for(
                    self.provider.complete(call, lambda event, data: None), timeout=left
                )
            except TimeoutError:
                self.outcome = "timed_out"
                return
            self.totals.add(reply)
            await self.provider.check(reply)
            history.extend(reply.messages)
            if not reply.calls:
                self.answer = reply.text.strip()
                if reply.stop == "refusal":
                    self.outcome = "refused"
                return
            results = []
            for item in reply.calls:
                result, step = await self._call(item)
                results.append(result)
                if step is not None:
                    yield "step", step
            history.extend(self.provider.tool_results(results))
            if self.proposal is not None:
                self.answer = reply.text.strip()
                return

    def _message(self) -> str | None:
        if self.outcome == "budget":
            return "The agent used its budget for one request before it finished."
        if self.outcome == "timed_out":
            return "The agent took too long and was stopped."
        if self.outcome == "refused":
            return "The model declined this request."
        if self.proposal is None and not self.answer:
            return "The agent did not propose any SQL. Try asking in a different way."
        return None

    async def _call(self, call: ToolCall) -> tuple[ToolResult, dict[str, Any] | None]:
        tool = {t.name: t for t in HELPER_TOOLS}.get(call.name)
        if tool is None:
            return ToolResult(
                call.id,
                call.name,
                f"Error (unknown_tool): Use try_sql or propose_sql, not {call.name}.",
                is_error=True,
            ), None
        if call.arguments is None:
            return ToolResult(
                call.id,
                call.name,
                "Error (invalid_json): The arguments were not valid JSON. Send them again as one "
                "JSON object.",
                is_error=True,
            ), None
        problems = [
            e.message[:200]
            for e in Draft202012Validator(tool.input_schema).iter_errors(call.arguments)
        ]
        if problems:
            return ToolResult(
                call.id,
                call.name,
                f"Error (invalid_arguments): {'; '.join(problems)}. Send them as in the example.",
                is_error=True,
            ), None
        if call.name == "propose_sql":
            self.proposal = {
                "sql": str(call.arguments["sql"]).strip(),
                "explanation": str(call.arguments["explanation"]).strip(),
            }
            return ToolResult(
                call.id, call.name, "Proposed. The person sees it with a preview. Stop here."
            ), None
        if self.tries >= MAX_TRIES:
            return ToolResult(
                call.id,
                call.name,
                "Not run: no tries are left. Propose your best SQL with propose_sql, saying what "
                "is not checked.",
                is_error=True,
            ), None
        self.tries += 1
        sql = str(call.arguments["sql"])
        started = time.monotonic()
        try:
            found = await self._db(lambda db: self._run(db, sql, TRY_ROWS))
        except ApiError as exc:
            found = {"error": {"kind": "request", "message": exc.message}}
        error = found.get("error")
        shown: dict[str, Any]
        if error:
            shown = {
                "error": {
                    key: error.get(key)
                    for key in ("title", "message", "line", "column", "stepName")
                    if error.get(key) is not None
                }
            }
        else:
            shown = {
                "columns": found.get("columns"),
                "rows": found.get("rows"),
                "rowCount": found.get("rowCount"),
            }
        text = json.dumps(shown, ensure_ascii=False, separators=(",", ":"), default=str)
        step = {
            "tool": "try_sql",
            "ok": not error,
            "sql": sql[:MAX_TEXT],
            "error": shown.get("error"),
            "ms": int((time.monotonic() - started) * 1000),
        }
        return ToolResult(call.id, call.name, text[:20_000], is_error=bool(error)), step

    async def _finish(self) -> None:
        totals = self.totals
        option = self.option
        summary = {
            "where": self.where,
            "outcome": self.outcome,
            "provider": self.provider.name,
            "source": option.source if option else None,
            "keyId": str(option.key_id) if option and option.key_id else None,
            "model": totals.model or self.provider.model,
            "modelCalls": totals.model_calls,
            "tries": self.tries,
            "proposed": self.proposal is not None,
            "inputTokens": totals.input_tokens,
            "cachedTokens": totals.cached_tokens,
            "outputTokens": totals.output_tokens,
            "seconds": int(time.monotonic() - self.started),
        }
        principal = self.ctx.principal

        def record(db: Session) -> None:
            if option is not None and totals.model_calls:
                db.add(
                    AssistantUsage(
                        user_id=principal.user_id,
                        key_id=option.key_id,
                        key_label=option.key_label,
                        source=option.source,
                        provider=self.provider.name,
                        model=str(summary["model"])[:200],
                        input_tokens=totals.input_tokens,
                        cached_tokens=totals.cached_tokens,
                        output_tokens=totals.output_tokens,
                    )
                )
                key = db.get(UserApiKey, option.key_id) if option.key_id else None
                if key is not None:
                    key.last_used_at = datetime.now(UTC)
            name = (
                (self.ask.get("definition") or {}).get("name")
                if self.where == "transform"
                else None
            )
            audit.record(
                db,
                action="assistant.sql_request",
                actor=principal,
                target_type="dataset" if self.where == "transform" else "sql_lab",
                target_id=str(name)[:100] if name else None,
                detail=summary,
            )
            db.commit()

        try:
            await self._db(record)
        except Exception:
            log.exception("assistant: could not record the end of a SQL request")
