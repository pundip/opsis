"""Small jobs that server.py has done by another user than itself.

It runs as root, but without the rights that root usually has: it can become another user
and nothing else. So whatever belongs to a script's user, that user does.

    helper.py ask <process>    ask one process of this user to end
    helper.py stop             end every process of this user
    helper.py clear <folder>   the same, and remove all that this user left anywhere
    helper.py size <folder>    how many bytes this user keeps
    helper.py reach            which of the addresses on standard input answer
    helper.py install <folder> <package>...   packages in a folder of their own
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

USERS = range(10010, 10020)  # never this service's own user, nor anybody else's
ELSEWHERE = ("/tmp", "/var/tmp", "/dev/shm")
KEPT_SETS = 20  # sets of extra packages


def _others() -> list[int]:
    """This user's other processes, the ended ones aside."""
    found = []
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            status = Path(entry.path, "status").read_text()
        except OSError:
            continue
        fields = dict(line.split(":\t", 1) for line in status.splitlines() if ":\t" in line)
        if fields["Uid"].split()[0] == str(os.getuid()) and not fields["State"].startswith("Z"):
            found.append(int(entry.name))
    return found


def ask(process: str) -> None:
    try:
        os.kill(int(process), signal.SIGTERM)
    except ProcessLookupError:
        pass


def stop() -> None:
    if os.getuid() not in USERS:
        raise SystemExit("This is for the users of scripts only.")
    for _ in range(200):
        for what in (signal.SIGSTOP, signal.SIGKILL):  # stopped ones start no others
            try:
                os.kill(-1, what)
            except ProcessLookupError:
                return
        if not _others():
            return
        time.sleep(0.02)
    raise SystemExit("Some of the script's processes do not end.")


def _remove(path: str) -> None:
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)
    except OSError:
        pass


def clear(folder: str) -> None:
    stop()
    for place in (folder, *ELSEWHERE):
        if not os.path.isdir(place):
            continue
        for entry in os.scandir(place):
            if entry.stat(follow_symlinks=False).st_uid == os.getuid():
                if entry.is_dir(follow_symlinks=False):
                    os.chmod(entry.path, 0o700)
                    for parent, folders, _ in os.walk(entry.path):  # a script may have shut some
                        for name in folders:
                            inside = os.path.join(parent, name)
                            if not os.path.islink(inside):
                                os.chmod(inside, 0o700)
                _remove(entry.path)
    for name in ("run", "run/out", "run/home", "run/tmp"):
        os.mkdir(os.path.join(folder, name), 0o750)


def size(folder: str) -> None:
    total = 0
    for place in (folder, *ELSEWHERE):
        for parent, _, files in os.walk(place):
            for name in files:
                try:
                    found = os.lstat(os.path.join(parent, name))
                except OSError:
                    continue
                if found.st_uid == os.getuid():
                    total += found.st_blocks * 512
    print(total)


def _answers(address: list[object]) -> bool:
    try:
        with socket.create_connection((str(address[0]), int(str(address[1]))), timeout=2):
            return True
    except (OSError, ValueError):
        return False


def reach() -> None:
    addresses = json.load(sys.stdin)
    with ThreadPoolExecutor(max_workers=16) as pool:
        found = list(pool.map(_answers, addresses))
    print(json.dumps([a for a, yes in zip(addresses, found, strict=True) if yes]))


def install(folder: str, *packages: str) -> None:
    """An environment with these packages on top of the image's own. Only ready-made ones
    (wheels): nothing of a package runs while it is installed."""
    place = Path(folder)
    building = place.with_suffix(".tmp")
    shutil.rmtree(building, ignore_errors=True)
    venv = [sys.executable, "-I", "-m", "venv", "--system-site-packages", "--without-pip"]
    subprocess.run([*venv, str(building)], check=True)
    pip = [sys.executable, "-I", "-m", "pip", "--python", str(building / "bin" / "python")]
    options = ["--only-binary=:all:", "--no-cache-dir", "--no-input", "--progress-bar=off"]
    options += ["--disable-pip-version-check", "--no-compile", "--quiet"]
    done = subprocess.run([*pip, "install", *options, "--", *packages])
    if done.returncode != 0:
        shutil.rmtree(building, ignore_errors=True)
        raise SystemExit(done.returncode)
    (building / "ready").touch()
    building.rename(place)
    sets = sorted(place.parent.glob("*/ready"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in sets[KEPT_SETS:]:
        shutil.rmtree(old.parent, ignore_errors=True)


if __name__ == "__main__":
    actions = {
        "ask": ask,
        "stop": stop,
        "clear": clear,
        "size": size,
        "reach": reach,
        "install": install,
    }
    # Others may read a set of packages, and only this service a script's files.
    os.umask(0o022 if sys.argv[1] == "install" else 0o027)
    actions[sys.argv[1]](*sys.argv[2:])
