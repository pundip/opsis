"""Tables for other tools: an address for each table, as CSV, JSON or Parquet (v3 L4, ADR-048).

GET /api/tables                  the tables that the caller may read
GET /api/tables/gifts            one of them: its columns and addresses
GET /api/tables/gifts.csv        its rows (also .json and .parquet), with `columns`, `filter`,
                                 `sort`, `limit` and `offset`

For people whose role builds and who may export, with a session or an access token. A token
comes as a bearer token, or as the password of a basic sign-in, which Power BI and Excel use.
Every file that is sent is in the audit log.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable
from typing import Annotated, Any

import anyio
from anyio.to_thread import run_sync
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.types import Message, Receive, Scope, Send

from opsis.api.deps import client_ip, get_db, get_principal, get_settings
from opsis.auth.principal import Permission, Principal
from opsis.errors import ApiError
from opsis.query.engine import QueryError
from opsis.services import audit, grants, table_files, tokens
from opsis.services.query import QueryRuntime
from opsis.settings import Settings

router = APIRouter(prefix="/api")
log = logging.getLogger("opsis.tables")

# How long a request waits for its turn. Proxies give up after a minute without an answer.
TURN_SECONDS = 45
# A file goes out in pieces of this size. Who takes none for so long is gone.
PIECE = 256 * 1024
STALLED_SECONDS = 60


# ---- who ---------------------------------------------------------------------------------


def _token_in(header: str) -> str:
    """The access token in an Authorization header: as a bearer token, or as the password of
    a basic sign-in, whatever its user name is."""
    scheme, _, rest = header.partition(" ")
    if scheme.lower() == "bearer":
        return rest.strip()
    if scheme.lower() == "basic":
        try:
            return base64.b64decode(rest.strip(), validate=True).decode().partition(":")[2].strip()
        except ValueError:
            return ""
    return ""


def _challenge(request: Request) -> dict[str, str]:
    """Tells a tool that a basic sign-in works. Not for a browser, which would ask for a name
    and a password in a window of its own instead of showing Opsis's sign-in page."""
    browser = request.headers.get("user-agent", "").startswith("Mozilla/")
    return {} if browser else {"WWW-Authenticate": 'Basic realm="Opsis", charset="UTF-8"'}


def reader(
    request: Request, settings: Settings = Depends(get_settings), db: Session = Depends(get_db)
) -> Principal:
    """Who reads: somebody signed in, or the owner of an access token."""
    authorization = request.headers.get("authorization")
    if authorization is not None:
        found = tokens.authenticate(db, _token_in(authorization), for_tables=True)
        if found is None:
            raise ApiError(
                401,
                "invalid_token",
                "The access token is not valid. It may be mistyped, expired or revoked. Send it "
                "as a bearer token, or as the password of a basic sign-in.",
                headers=_challenge(request),
            )
        principal = found
    else:
        try:
            principal = get_principal(request, settings, db)
        except ApiError as exc:
            if exc.status == 401:
                exc.headers = _challenge(request)
            raise
    if not principal.can(Permission.DATASETS_EDIT):
        raise ApiError(403, "forbidden", f"Your role ({principal.role}) does not read tables.")
    if not principal.has_scope("read"):
        raise ApiError(403, "forbidden", "This access token does not have the `read` scope.")
    if not grants.allowed(db, grants.EXPORT, principal.user_id):
        raise ApiError(
            403, "export_forbidden", "You may not take data out of Opsis. Ask an admin to allow it."
        )
    return principal


# ---- sending ---------------------------------------------------------------------------------


class CutOffError(Exception):
    """A file that ends before it is complete. Raised once its first part is sent: the server
    then closes the connection without the end that it owes, and the other side can tell."""


class TableResponse(StreamingResponse):
    """Sends a table while it is read, and stops reading when nobody takes it any more."""

    def __init__(
        self,
        reading: table_files.Reading,
        done: Callable[[], None],
        *,
        name: str,
        seconds: float,
        headers: dict[str, str],
        media_type: str,
    ) -> None:
        super().__init__(content=iter(()), headers=headers, media_type=media_type)
        self._reading = reading
        self._done = done
        self._name = name
        self._seconds = seconds
        self._problem: BaseException | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with anyio.create_task_group() as group:

                def end(problem: BaseException | None = None) -> None:
                    self._problem = problem
                    self._reading.stop()
                    group.cancel_scope.cancel()

                async def watch() -> None:
                    while (await receive())["type"] != "http.disconnect":
                        pass
                    end()

                async def clock() -> None:
                    await anyio.sleep(self._seconds)
                    end(TimeoutError(f"it took longer than {self._seconds / 60:g} minutes"))

                group.start_soon(watch)
                group.start_soon(clock)
                try:
                    await self._send(send)
                except (QueryError, TimeoutError) as exc:
                    end(exc)
                group.cancel_scope.cancel()
        finally:
            self._reading.close()
            self._done()
        if self._problem is not None:
            log.warning("sending the table %s was cut off: %s", self._name, self._problem)
            raise CutOffError(f"The table {self._name} could not be sent to its end.")

    async def _send(self, send: Send) -> None:
        async def out(message: Message) -> None:
            with anyio.fail_after(STALLED_SECONDS):
                await send(message)

        await out({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
        while (piece := await run_sync(self._reading.piece)) is not None:
            for start in range(0, len(piece), PIECE):
                body = piece[start : start + PIECE]
                await out({"type": "http.response.body", "body": body, "more_body": True})
        await out({"type": "http.response.body", "body": b"", "more_body": False})


async def _start(reading: table_files.Reading, request: Request, seconds: float) -> None:
    """Run the query up to its first rows, for as long as somebody waits for them."""
    late = False
    problem: ApiError | None = None
    async with anyio.create_task_group() as group:

        async def watch() -> None:
            while (await request.receive())["type"] != "http.disconnect":
                pass
            reading.stop()

        async def clock() -> None:
            nonlocal late
            await anyio.sleep(seconds)
            late = True
            reading.stop()

        group.start_soon(watch)
        group.start_soon(clock)
        try:
            await run_sync(reading.start)
        except ApiError as exc:
            problem = exc
        group.cancel_scope.cancel()
    if late:
        message = f"Reading the table took longer than {seconds / 60:g} minutes and was stopped."
        raise ApiError(408, "query_timeout", message)
    if problem is not None:
        raise problem


async def _turn(runtime: QueryRuntime) -> None:
    """Wait for a slot without holding one of the threads that answer requests."""
    with anyio.move_on_after(TURN_SECONDS):
        while not runtime.readers.acquire(blocking=False):
            await anyio.sleep(0.2)
        return
    raise ApiError(
        503,
        "busy",
        "Other tables are being read right now. Try again shortly.",
        headers={"Retry-After": "15"},
    )


# ---- routes -----------------------------------------------------------------------------------


@router.get("/tables")
def list_tables(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(reader),
) -> dict[str, Any]:
    return {"tables": table_files.tables(db, settings, principal)}


@router.get("/tables/{name}.{form}")
async def read_table(
    name: str,
    form: str,
    request: Request,
    columns: Annotated[list[str], Query()] = [],  # noqa: B006 - FastAPI copies it
    filter: Annotated[list[str], Query(max_length=50)] = [],  # noqa: B006
    sort: Annotated[list[str], Query()] = [],  # noqa: B006
    limit: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    version: str = "",
    bom: bool = False,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(reader),
) -> TableResponse:
    if request.scope.get("http_version") == "1.0":
        raise ApiError(
            505,
            "http_version",
            "A table needs HTTP/1.1: with HTTP/1.0 nobody can tell a file that broke off from a "
            "whole one. If Opsis is behind nginx, set proxy_http_version 1.1 there.",
        )
    asked = table_files.Asked(columns, filter, sort, limit, offset, version)
    plan = await run_sync(table_files.plan, db, settings, principal, name, form, asked)
    await run_sync(db.rollback)  # no database connection is held while waiting and sending

    runtime: QueryRuntime = request.app.state.query_runtime
    await _turn(runtime)
    reading: table_files.Reading | None = None
    try:
        rows = await run_sync(
            lambda: runtime.engine.read(plan.query, plan.rows, threads=plan.threads)
        )
        reading = table_files.Reading(rows, form, limited=plan.limited, mark=bom and form == "csv")
        await _start(reading, request, settings.table_read_max_minutes * 60)

        def record() -> None:
            """In the audit log before the first row is sent."""
            detail: dict[str, Any] = {"table": name, "format": form}
            if columns:
                detail["columns"] = columns
            if filter:  # without the values, which can be about a person
                detail["filters"] = [":".join(text.split(":")[:2]) for text in filter]
            if limit is not None or offset:
                detail |= {"limit": limit, "offset": offset}
            if principal.token is not None:
                detail["token"] = principal.token
            audit.record(
                db,
                action="table.read",
                actor=principal,
                target_type="dataset",
                target_id=str(plan.dataset.id),
                detail=detail,
                ip=client_ip(request),
            )
            db.commit()

        await run_sync(record)
        return TableResponse(
            reading,
            runtime.readers.release,
            name=name,
            seconds=settings.table_read_max_minutes * 60,
            media_type=table_files.FORMATS[form],
            headers={
                "Content-Disposition": f'attachment; filename="{name}.{form}"',
                "Cache-Control": "no-store",
                "Opsis-Version": plan.version,
                "Opsis-Data-As-Of": plan.as_of.isoformat(),
            },
        )
    except BaseException:
        if reading is not None:
            reading.close()
        runtime.readers.release()
        raise


@router.get("/tables/{name}")
def describe_table(
    name: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(reader),
) -> dict[str, Any]:
    found = table_files.tables(db, settings, principal, only=name)
    if not found:
        raise ApiError(409, "no_data", f"{name} has no data yet. Wait for its refresh or build.")
    return found[0]
