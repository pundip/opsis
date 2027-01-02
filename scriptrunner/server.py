"""Runs the Python scripts that admins write in Opsis (ADR-046).

Opsis asks over a Unix socket, in a small volume that only the two share:

    POST   /runs                          start one: its code, keys, state, packages, limits
    GET    /runs/<id>?wait=<seconds>      how it is going; waits for the end if asked to
    GET    /runs/<id>/files/<table>/<n>   the rows it gave, as Parquet
    POST   /runs/<id>/stop
    DELETE /runs/<id>                     stop it, and remove all that it left
    GET    /healthz

What keeps a script in its place:
  - The container has none of Opsis's secrets, files or networks, a read-only disk and next
    to no rights (compose.yml). start.sh sends Docker's networks and the computer it runs on
    nowhere, and gives up the right to change that before this file runs.
  - Before each run an ordinary user tries every address that Opsis names as its own. If one
    answers, the script does not run.
  - A script runs as a user of its own, without rights. It cannot reach this service, its
    socket, or the files of the other user that runs scripts. This service is root, with the
    right to become another user and no other right.
  - Time, memory, processes and disk are limited. When a run is over, every process of its
    user is ended, and what it left is removed before the next one.

There is one place for jobs and one for tests, so a test need not wait for a long job.
Nothing that comes out of a run is trusted, here or in Opsis.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import secrets
import shutil
import socket
import socketserver
import stat
import struct
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
SOCKET = Path("/run/scripts/run.sock")
WORK = Path("/work")
USERS = {"job": 10010, "test": 10011, "packages": 10012}
OFFERED = (
    "requests", "httpx", "pandas", "numpy", "pyarrow", "openpyxl", "lxml", "beautifulsoup4",
    "python-dateutil",
)  # fmt: skip
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9._,-]+\])?==[A-Za-z0-9.+!_-]+")

MAX_REQUEST = 20_000_000
MAX_RESULT = 20_000_000
LOG_HEAD, LOG_TAIL = 300_000, 700_000
MAX_WAIT = 30.0
GRACE = 10.0  # for a script that is asked to stop, to hand over what it has
INSTALL_SECONDS = 600.0
MIN_FREE = 1_000_000_000  # bytes that a script has to leave free on the disk
FORGET_AFTER = 900.0  # a finished run that nobody asks about any more


class Refused(Exception):
    """A request that is turned down: its HTTP status, and why."""

    def __init__(self, status: int, kind: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.kind = kind


class Failed(Exception):
    """Why a run ended without a result."""

    def __init__(self, kind: str, message: str, **more: Any) -> None:
        super().__init__(message)
        self.found = {"kind": kind, "message": message, **more}


class Log:
    """What a script prints: all of it, or its beginning and its end when it is a lot.
    It is only ever cut between lines, so that Opsis finds every key in it whole."""

    def __init__(self) -> None:
        self._head = bytearray()
        self._tail = bytearray()
        self._dropped = 0
        self._lock = threading.Lock()

    def add(self, data: bytes) -> None:
        with self._lock:
            room = max(0, LOG_HEAD - len(self._head)) if not self._tail else 0
            self._head += data[:room]
            self._tail += data[room:]
            if len(self._tail) > 2 * LOG_TAIL:
                self._dropped += len(self._tail) - LOG_TAIL
                del self._tail[:-LOG_TAIL]

    def text(self, *, complete: bool) -> str:
        with self._lock:
            head, tail, dropped = bytes(self._head), bytes(self._tail), self._dropped
        if dropped:
            head, tail = head[: head.rfind(b"\n") + 1], tail[tail.find(b"\n") + 1 :]
            head += b"... a part of the log is left out here, as it is very long ...\n"
        data = head + tail
        if not complete:
            data = data[: data.rfind(b"\n") + 1]
        return data.decode("utf-8", errors="replace").replace("\0", "")


def _gateway() -> str | None:
    """The address by which this container leaves its network."""
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            fields = line.split()
            if fields[1] == "00000000" and int(fields[3], 16) & 2:
                return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
    except (OSError, IndexError, ValueError):
        pass
    return None


class Place:
    """Where one run at a time takes place: its user, and its folder."""

    def __init__(self, name: str, folder: Path, user: int | None) -> None:
        self.name = name
        self.folder = folder
        self.user = user
        self.run: Run | None = None

    def _as_user(self) -> dict[str, Any]:
        if self.user is None:
            return {}
        return {"user": self.user, "group": self.user, "extra_groups": []}

    def popen(self, command: list[str], **more: Any) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            command, umask=0o027, start_new_session=True, **self._as_user(), **more
        )

    def helper(self, *arguments: str, given: str | None = None, seconds: float = 60) -> str:
        """Something that this place's user does for us (helper.py)."""
        done = subprocess.run(
            [sys.executable, "-I", str(HERE / "helper.py"), *arguments],
            input=given,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=seconds,
            cwd="/",
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
            **self._as_user(),
        )
        if done.returncode != 0:
            raise RuntimeError(f"helper {arguments[0]}: {done.stderr.strip()[-500:]}")
        return done.stdout

    def clear(self) -> None:
        """Nothing of the run before is left, on the disk or running."""
        if self.user is not None:
            self.helper("clear", str(self.folder))
            return
        shutil.rmtree(self.folder / "run", ignore_errors=True)
        for name in ("out", "home", "tmp"):
            (self.folder / "run" / name).mkdir(parents=True)

    def size(self) -> int:
        if self.user is not None:
            return int(self.helper("size", str(self.folder)))
        return sum(f.stat().st_size for f in self.folder.rglob("*") if f.is_file())

    def memory(self, process: int) -> int:
        """Bytes in use by everything that this place's user runs."""
        total = 0
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            try:
                status = Path(entry.path, "status").read_text()
            except OSError:
                continue
            fields = dict(line.split(":\t", 1) for line in status.splitlines() if ":\t" in line)
            mine = (
                int(entry.name) == process
                if self.user is None
                else fields["Uid"].split()[0] == str(self.user)
            )
            if mine:
                for which in ("RssAnon", "RssShmem"):
                    total += int(fields.get(which, "0").split()[0]) * 1024
        return total

    def open(self, *names: str) -> Any:
        """A file that a run left, for reading: an ordinary one, and no link to another."""
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        at = os.open(self.folder / "run", flags | os.O_DIRECTORY)
        try:
            for name in names[:-1]:
                inside = os.open(name, flags | os.O_DIRECTORY, dir_fd=at)
                os.close(at)
                at = inside
            found = os.open(names[-1], flags | os.O_NONBLOCK, dir_fd=at)
        finally:
            os.close(at)
        if not stat.S_ISREG(os.fstat(found).st_mode):
            os.close(found)
            raise OSError("not an ordinary file")
        return os.fdopen(found, "rb")


class Run:
    def __init__(self, runner: Runner, place: Place, request: dict[str, Any]) -> None:
        self.id = secrets.token_hex(16)
        self.runner = runner
        self.place = place
        self.status = "starting"  # starting | packages | running | done
        self.log = Log()
        self.error: dict[str, Any] | None = None
        self.result: dict[str, Any] | None = None
        self.replaced: dict[str, str] = {}  # keys that the script replaced
        self.done = threading.Event()
        self.started = time.monotonic()
        self.ended: float | None = None
        self.asked = time.monotonic()
        self._request = request
        self._stop = threading.Event()
        self._limits = request["limits"]
        self._testing = bool(request.get("testing"))
        self._thread = threading.Thread(target=self._work, name=f"run-{place.name}", daemon=True)

    def begin(self, before: Run | None) -> None:
        self._before = before
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def describe(self) -> dict[str, Any]:
        ended = self.ended if self.ended is not None else time.monotonic()
        return {
            "id": self.id,
            "status": self.status,
            "log": self.log.text(complete=self.done.is_set()),
            "seconds": round(ended - self.started, 1),
            "error": self.error,
            "result": self.result,
            "replacedKeys": self.replaced,
        }

    # ---- one run, from beginning to end, in a thread of its own ----------------------------

    def _work(self) -> None:
        try:
            if self._before is not None:
                self._before.stop()
                self._before.done.wait()
            self.place.clear()
            self._check_reach()
            python = self._python()
            self._execute(python)
        except Failed as exc:
            self.error = exc.found
        except Exception as exc:
            traceback.print_exc()
            self.error = {"kind": "internal", "message": f"{type(exc).__name__}: {exc}"}
        finally:
            self._request = {}  # the keys with it
            self.ended = time.monotonic()
            self.status = "done"
            self.done.set()

    def _check_reach(self) -> None:
        addresses = [[str(host), int(port)] for host, port in self._request.get("addresses") or []]
        if self.place.user is not None:
            if not addresses:
                raise Failed("reach", "Opsis did not name its addresses, so they were not checked.")
            port = int(self._request.get("port") or 8080)
            for host in (_gateway(), "host.docker.internal"):
                if host:
                    addresses.append([host, port])
        found = json.loads(self.place.helper("reach", given=json.dumps(addresses)))
        if found:
            places = ", ".join(f"{host}:{port}" for host, port in found)
            raise Failed(
                "reach",
                f"A script could reach Opsis itself, at {places}. Add what is missing to "
                "SCRIPT_BLOCKED_NETWORKS in .env, such as 192.168.1.50/32 for one address, and "
                "run: docker compose up -d",
            )

    def _python(self) -> str:
        packages = sorted(set(self._request.get("packages") or []))
        if not packages:
            return sys.executable
        self.status = "packages"
        return self.runner.install(packages, self.log)

    def _execute(self, python: str) -> None:
        inside = self.place.folder / "run"
        environment = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(inside / "home"),
            "TMPDIR": str(inside / "tmp"),
            "LANG": "C.UTF-8",
            "TZ": str(self._request.get("timezone") or "UTC"),
        }
        given = {
            key: self._request.get(key) for key in ("code", "secrets", "state", "testing", "keep")
        }
        process = self.place.popen(
            [python, "-I", "-B", "-u", "-X", "utf8", str(HERE / "harness.py")],
            cwd=inside,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.status = "running"
        reader = threading.Thread(target=self._read, args=(process.stdout,), daemon=True)
        reader.start()
        assert process.stdin is not None
        try:
            with process.stdin as pipe:
                pipe.write(json.dumps(given).encode())
        except BrokenPipeError:
            pass  # it ended at once: what it printed says why
        reason = self._watch(process)
        self._end(process)
        reader.join(timeout=10)
        self._collect(process, reason)

    def _read(self, pipe: Any) -> None:
        while data := os.read(pipe.fileno(), 65_536):
            self.log.add(data)

    def _watch(self, process: subprocess.Popen[bytes]) -> Failed | None:
        """Waits for the end, and sees to the limits. Returns why it was ended, if it was."""
        seconds = float(self._limits["seconds"])
        memory = int(self._limits["memoryBytes"])
        disk = int(self._limits["diskBytes"])
        deadline = time.monotonic() + seconds
        next_size = time.monotonic() + 3
        reason: Failed | None = None
        while process.poll() is None:
            try:
                process.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            if self._stop.is_set():
                reason = Failed("stopped", "It was stopped.")
            elif now > deadline:
                reason = Failed("time", f"It ran for longer than {_minutes(seconds)}.")
            if reason is not None:
                self._ask_to_stop(process)
                return reason
            if self.place.memory(process.pid) > memory:
                return Failed("memory", f"It used more than {memory // 2**20:,} MB of memory.")
            if now > next_size:
                next_size = now + 3
                space = shutil.disk_usage(self.place.folder)
                if space.free < MIN_FREE or self.place.size() > disk:
                    return Failed("disk", f"It wrote more than {disk // 2**20:,} MB, or the disk "
                                          "is nearly full.")  # fmt: skip
        return None

    def _ask_to_stop(self, process: subprocess.Popen[bytes]) -> None:
        """A test run then hands over what it found until now."""
        try:
            if self.place.user is None:
                process.terminate()
            else:
                self.place.helper("ask", str(process.pid))
            process.wait(timeout=GRACE)
        except (subprocess.TimeoutExpired, RuntimeError):
            pass

    def _end(self, process: subprocess.Popen[bytes]) -> None:
        """Ends the script, and everything that it started."""
        if self.place.user is not None:
            self.place.helper("stop")
        elif process.poll() is None:
            process.kill()
        process.wait(timeout=30)

    def _collect(self, process: subprocess.Popen[bytes], reason: Failed | None) -> None:
        self.replaced = self._replaced()
        kinds = ("stopped", "time")
        if reason is not None and not (self._testing and reason.found["kind"] in kinds):
            raise reason
        result = self._json("result.json")
        if process.returncode == 0 and isinstance(result, dict):
            self.result = {**result, "ended": reason.found if reason else None}
            return
        error = self._json("error.json")
        if isinstance(error, dict):
            raise Failed(
                "script",
                str(error.get("message") or "")[:4000],
                type=str(error.get("type") or "Error")[:200],
                line=error["line"] if isinstance(error.get("line"), int) else None,
            )
        if reason is not None:
            raise reason
        if process.returncode < 0:
            raise Failed("ended", "It was ended by the system, most likely for want of memory.")
        raise Failed("ended", "It ended without a result.")

    def _json(self, name: str) -> Any:
        try:
            with self.place.open("out", name) as file:
                data = file.read(MAX_RESULT + 1)
            return json.loads(data) if len(data) <= MAX_RESULT else None
        except (OSError, ValueError):
            return None

    def _replaced(self) -> dict[str, str]:
        found = self._json("secrets.json")
        known = self._request.get("secrets") or {}
        if not isinstance(found, dict):
            return {}
        return {k: v for k, v in found.items() if k in known and isinstance(v, str)}


def _minutes(seconds: float) -> str:
    return f"{seconds / 60:g} minutes" if seconds >= 120 else f"{seconds:g} seconds"


class Runner:
    def __init__(self, work: Path = WORK, users: dict[str, int] | None = USERS) -> None:
        """`users` None is for Opsis's own tests: all in one user, with nothing confined."""
        names = users or {}
        self.places = {n: Place(n, work / n, names.get(n)) for n in ("job", "test")}
        self._installer = Place("packages", work / "packages", names.get("packages"))
        if users is None:
            for name in ("job", "test", "packages"):
                (work / name).mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._installing = threading.Lock()

    def start(self, request: dict[str, Any]) -> Run:
        place = self.places.get(str(request.get("slot")))
        if place is None:
            raise Refused(400, "invalid", "There is no such place to run a script.")
        if not isinstance(request.get("code"), str) or not isinstance(request.get("limits"), dict):
            raise Refused(400, "invalid", "The request has no code or no limits.")
        wrong = [p for p in request.get("packages") or [] if not PACKAGE.fullmatch(str(p))]
        if wrong:
            raise Refused(400, "invalid", f"Not a package with a version: {wrong[0]}")
        with self._lock:
            before = place.run
            if before is not None and not before.done.is_set() and not request.get("replace"):
                raise Refused(409, "busy", "Another script is being tried out.")
            run = place.run = Run(self, place, request)
            run.begin(before)
        return run

    def find(self, run_id: str) -> Run:
        for place in self.places.values():
            if place.run is not None and secrets.compare_digest(place.run.id, run_id):
                place.run.asked = time.monotonic()
                return place.run
        raise Refused(404, "unknown", "There is no such run.")

    def forget(self, run: Run) -> None:
        run.stop()
        run.done.wait()
        with self._lock:
            if run.place.run is run:
                run.place.clear()
                run.place.run = None

    def tidy(self) -> None:
        while True:
            time.sleep(60)
            for place in self.places.values():
                run = place.run
                if run is None or not run.done.is_set():
                    continue
                if time.monotonic() - max(run.asked, run.ended or 0) > FORGET_AFTER:
                    try:
                        self.forget(run)
                    except Exception:
                        traceback.print_exc()

    def install(self, packages: list[str], log: Log) -> str:
        name = hashlib.sha256(json.dumps([sys.version, *packages]).encode()).hexdigest()[:32]
        folder = self._installer.folder / name
        python = str(folder / "bin" / "python")
        with self._installing:
            if (folder / "ready").exists():
                return python
            log.add(f"Installing {', '.join(packages)}\n".encode())
            process = self._installer.popen(
                [sys.executable, "-I", str(HERE / "helper.py"), "install", str(folder), *packages],
                cwd="/",
                env={
                    "PATH": "/usr/local/bin:/usr/bin:/bin",
                    "HOME": str(self._installer.folder),
                    "TMPDIR": str(self._installer.folder),
                    "PIP_CONFIG_FILE": "/dev/null",
                },
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            try:
                said, _ = process.communicate(timeout=INSTALL_SECONDS)
            except subprocess.TimeoutExpired:
                said = b"It took longer than ten minutes.\n"
                if self._installer.user is not None:
                    self._installer.helper("stop")
                else:
                    process.kill()
                process.wait()
            log.add(said[-20_000:])
            if process.returncode != 0:
                raise Failed("packages", f"These packages could not be installed: "
                                         f"{', '.join(packages)}.")  # fmt: skip
        return python


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, path: Path, runner: Runner) -> None:
        self.runner = runner
        path.unlink(missing_ok=True)
        before = os.umask(0o117)  # for the group, which Opsis is in, and nobody else
        try:
            super().__init__(str(path), Handler)
        finally:
            os.umask(before)


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"
    timeout = 120

    def address_string(self) -> str:
        return "opsis"

    def log_message(self, *_: Any) -> None:
        """Requests are not logged: Opsis asks every second."""

    def _answer(self, status: int, body: Any) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method: str) -> None:
        parts = urlsplit(self.path)
        names = [name for name in parts.path.split("/") if name]
        try:
            match (method, *names):
                case ("GET", "healthz"):
                    self._answer(200, {"ok": True, "python": sys.version.split()[0],
                                       "packages": versions()})  # fmt: skip
                case ("POST", "runs"):
                    self._answer(202, {"id": self.server.runner.start(self._body()).id})
                case ("GET", "runs", run_id):
                    wait = float(parse_qs(parts.query).get("wait", ["0"])[0])
                    run = self.server.runner.find(run_id)
                    run.done.wait(max(0.0, min(wait, MAX_WAIT)))
                    self._answer(200, run.describe())
                case ("POST", "runs", run_id, "stop"):
                    self.server.runner.find(run_id).stop()
                    self._answer(202, {})
                case ("DELETE", "runs", run_id):
                    self.server.runner.forget(self.server.runner.find(run_id))
                    self._answer(200, {})
                case ("GET", "runs", run_id, "files", table, number):
                    self._file(self.server.runner.find(run_id), int(table), int(number))
                case _:
                    raise Refused(404, "unknown", "There is nothing here.")
        except Refused as exc:
            self._answer(exc.status, {"kind": exc.kind, "message": str(exc)})
        except (ValueError, OSError) as exc:
            self._answer(400, {"kind": "invalid", "message": f"{type(exc).__name__}: {exc}"})

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_REQUEST:
            self.close_connection = True
            raise Refused(413, "too_large", "The request is too large.")
        found = json.loads(self.rfile.read(length))
        if not isinstance(found, dict):
            raise Refused(400, "invalid", "The request is not an object.")
        return found

    def _file(self, run: Run, table: int, number: int) -> None:
        if not run.done.is_set() or run.result is None:
            raise Refused(409, "no_result", "This run has no result.")
        with run.place.open("out", "tables", str(table), f"part-{number:05d}.parquet") as file:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(file.fileno()).st_size))
            self.end_headers()
            shutil.copyfileobj(file, self.wfile, 1 << 20)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_DELETE(self) -> None:
        self._handle("DELETE")


def versions() -> dict[str, str]:
    found = {}
    for name in OFFERED:
        try:
            found[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return found


def healthy() -> bool:
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(4)
        connection.connect(str(SOCKET))
        connection.sendall(b"GET /healthz HTTP/1.1\r\nHost: scripts\r\nConnection: close\r\n\r\n")
        return connection.recv(64).startswith(b"HTTP/1.1 200")


if __name__ == "__main__":
    if sys.argv[1:] == ["healthcheck"]:
        sys.exit(0 if healthy() else 1)
    runner = Runner()
    for place in runner.places.values():
        place.clear()
    threading.Thread(target=runner.tidy, daemon=True).start()
    print("Ready to run scripts.", flush=True)
    Server(SOCKET, runner).serve_forever()
