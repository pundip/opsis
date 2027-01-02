"""Asks the service that runs scripts (scriptrunner/server.py), over a Unix socket in a small
volume that only the two share. What it answers comes from code that people wrote, so it is
checked here and where it is used."""

from __future__ import annotations

import http.client
import json
import socket
import struct
from contextlib import suppress
from pathlib import Path
from typing import Any

from opsis.errors import ApiError
from opsis.settings import Settings, is_loopback

API_PORT = 8080  # where the api listens, in its container
MAX_ANSWER = 64_000_000
MAX_PART = 8 * 2**30


class _Connection(http.client.HTTPConnection):
    """HTTP over a Unix socket."""

    def __init__(self, path: Path, timeout: float) -> None:
        super().__init__("scripts", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def _unavailable() -> ApiError:
    return ApiError(
        503,
        "scripts_unavailable",
        "The service that runs scripts does not answer. An admin can start it (the `scripts` "
        "profile in COMPOSE_PROFILES).",
    )


class ScriptRunner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _ask(self, method: str, path: str, body: Any = None, *, timeout: float = 30) -> Any:
        connection = _Connection(self.settings.script_socket, timeout)
        try:
            connection.request(method, path, None if body is None else json.dumps(body))
            answer = connection.getresponse()
            data = answer.read(MAX_ANSWER + 1)
        except (OSError, http.client.HTTPException):
            raise _unavailable() from None
        finally:
            connection.close()
        try:
            found = json.loads(data) if len(data) <= MAX_ANSWER else None
        except ValueError:
            found = None
        if not isinstance(found, dict):
            raise ApiError(502, "script_failed", "The service that runs scripts answered nonsense.")
        if answer.status >= 400:
            message = str(found.get("message") or "")[:500]
            if found.get("kind") == "busy":
                raise ApiError(409, "busy", "Another script is being tested. Try again shortly.")
            if answer.status == 404:
                raise ApiError(404, "not_found", "This run is no longer there. Start it again.")
            raise ApiError(400, "invalid_script", f"The script cannot be run: {message}")
        return found

    def about(self) -> dict[str, Any]:
        """Its Python, and the packages that scripts have without asking."""
        found: dict[str, Any] = self._ask("GET", "/healthz", timeout=5)
        return {"python": found.get("python"), "packages": found.get("packages") or {}}

    def start(
        self,
        *,
        code: str,
        packages: list[str],
        secrets: dict[str, str],
        state: dict[str, Any],
        minutes: float,
        testing: bool,
        replace: bool = True,
    ) -> str:
        """Starts a run, and says what it is called there. It ends a run that is still going
        there, unless `replace` says not to. (One job runs at a time, so a job that still
        runs there was left by a restart.)"""
        settings = self.settings
        request = {
            "slot": "test" if testing else "job",
            "replace": replace,
            "code": code,
            "packages": packages,
            "secrets": secrets,
            "state": state,
            "testing": testing,
            "timezone": settings.workspace_timezone,
            "addresses": own_addresses(settings),
            "port": settings.http_port,
            "limits": {
                "seconds": minutes * 60,
                "memoryBytes": settings.script_memory_mb * 2**20,
                "diskBytes": settings.script_disk_mb * 2**20,
            },
        }
        return str(self._ask("POST", "/runs", request)["id"])

    def status(self, run: str, wait: float = 0) -> dict[str, Any]:
        """How a run is going. With `wait`, it waits so many seconds for the end."""
        found: dict[str, Any] = self._ask("GET", f"/runs/{run}?wait={wait:g}", timeout=wait + 30)
        return found

    def stop(self, run: str) -> None:
        self._ask("POST", f"/runs/{run}/stop")

    def forget(self, run: str) -> None:
        """Removes all that the run left there. It would be removed before the next one too."""
        with suppress(ApiError):
            self._ask("DELETE", f"/runs/{run}", timeout=60)

    def fetch(self, run: str, table: int, parts: int, folder: Path) -> list[Path]:
        """The files of one table, in `folder`."""
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for part in range(parts):
            target = folder / f"part-{part:05d}.parquet"
            connection = _Connection(self.settings.script_socket, 120)
            try:
                connection.request("GET", f"/runs/{run}/files/{table}/{part}")
                answer = connection.getresponse()
                if answer.status != 200:
                    raise ApiError(502, "script_failed", "A file that the script wrote is gone.")
                left = int(answer.headers.get("Content-Length") or 0)
                if left > MAX_PART:
                    raise ApiError(502, "script_failed", "A file that the script wrote is huge.")
                with target.open("wb") as file:
                    while data := answer.read(1 << 20):
                        file.write(data)
                        left -= len(data)
                if left != 0:
                    raise ApiError(502, "script_failed", "A file of the script came in part.")
            except (OSError, http.client.HTTPException):
                raise _unavailable() from None
            finally:
                connection.close()
            files.append(target)
        return files


def own_addresses(settings: Settings) -> list[list[Any]]:
    """Every address where Opsis or its database could answer, as this container sees it. The
    service tries them all before a script runs, and does not run it when one answers."""
    found = set()
    for host, port in (
        (socket.gethostname(), API_PORT),
        ("api", API_PORT),
        (settings.postgres_host, settings.postgres_port),
    ):
        try:
            for entry in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
                found.add((str(entry[4][0]), port))
        except OSError:
            continue
    gateway = _gateway()
    if gateway:
        found.add((gateway, settings.http_port))
    # A server's own address on its network. The address that people type is not among them:
    # it may be a proxy for more than Opsis, or open to everybody, and it asks for a sign-in.
    bound = settings.bind_address
    if not (is_loopback(bound) or bound == "0.0.0.0" or ":" in bound):
        found.add((bound, settings.http_port))
    return [list(address) for address in sorted(found)]


def _gateway() -> str | None:
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            fields = line.split()
            if fields[1] == "00000000" and int(fields[3], 16) & 2:
                return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
    except (OSError, IndexError, ValueError):
        pass
    return None
