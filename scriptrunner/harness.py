"""Runs one script, as a user without rights, and leaves what it gave in files.

server.py starts it with the request on its standard input: the code, the script's keys,
what it remembers, and its limits. Keys are never on the command line, in the environment or
on the disk. The script runs in this same process, so nothing that this leaves behind is
trusted: server.py and Opsis check it.

    out/tables/<n>/part-00000.parquet ...   the rows of table number n
    out/secrets.json                        keys that the script replaced
    out/result.json                         its tables and what it wants to remember
    out/error.json                          or why it stopped
"""

from __future__ import annotations

import importlib.util
import json
import linecache
import os
import resource
import signal
import sys
import traceback
import types
from pathlib import Path
from typing import Any

NAME = "script.py"


class Stopped(BaseException):
    """Somebody stopped the run, or its time was up."""


def _stop(*_: object) -> None:
    raise Stopped


def _limits(request: dict[str, Any]) -> None:
    """Limits that the script cannot raise again. server.py watches time, memory and disk."""
    largest = int(request.get("maxFileBytes") or 2**34)
    for which, value in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, largest),
        (resource.RLIMIT_NOFILE, 1024),
        (resource.RLIMIT_NPROC, 256),
    ):
        hard = resource.getrlimit(which)[1]
        value = value if hard == resource.RLIM_INFINITY else min(value, hard)
        resource.setrlimit(which, (value, value))
    try:  # when memory runs out, the script goes first
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass


def _load_opsis() -> Any:
    """The `opsis` that a script imports: the file next to this one, and no other."""
    spec = importlib.util.spec_from_file_location("opsis", Path(__file__).with_name("opsis.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["opsis"] = module
    spec.loader.exec_module(module)
    return module


def _line(exc: BaseException) -> int | None:
    """The line of the script that was running, the innermost one of its own."""
    if isinstance(exc, SyntaxError) and exc.filename == NAME:
        return exc.lineno
    found = None
    for frame in traceback.extract_tb(exc.__traceback__):
        if frame.filename == NAME:
            found = frame.lineno
    return found


def _show(exc: BaseException) -> None:
    """The traceback, from the script's own first line on."""
    trace = exc.__traceback__
    while trace is not None and trace.tb_frame.f_code.co_filename != NAME:
        trace = trace.tb_next
    traceback.print_exception(type(exc), exc, trace, file=sys.stderr)


def main() -> int:
    request = json.load(sys.stdin.buffer)
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    _limits(request)
    opsis = _load_opsis()
    out = Path("out")
    opsis._begin(request, out)
    code = request.pop("code")
    del request
    signal.signal(signal.SIGTERM, _stop)
    linecache.cache[NAME] = (len(code), None, code.splitlines(keepends=True), NAME)
    module = types.ModuleType("__main__")
    module.__dict__["__file__"] = NAME
    sys.modules["__main__"] = module
    sys.argv = [NAME]
    sys.path.insert(0, os.getcwd())
    stopped = False
    try:
        try:
            exec(compile(code, NAME, "exec", dont_inherit=True), module.__dict__)
        except Stopped:
            stopped = True
        except SystemExit as exc:
            if exc.code not in (None, 0):
                raise
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # the rest is quick, and is waited for
        result = {**opsis._finish(), "stopped": stopped}
        opsis._write_json("result.json", result)
    except BaseException as exc:
        _show(exc)
        if isinstance(exc, SystemExit):
            kind, message = "SystemExit", f"The script ended itself with {exc.code!r}."
        else:
            kind, message = type(exc).__name__, str(exc).strip()
        found = {"type": kind, "message": message[:4000], "line": _line(exc)}
        opsis._write_json("error.json", found)
        return 1
    return 0


if __name__ == "__main__":
    status = main()
    sys.stdout.flush()
    sys.stderr.flush()
    # Threads that a script left behind would keep the process alive.
    os._exit(status)
