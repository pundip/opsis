"""The script service's own tests, in its container: with the rights, networks and limits that
it runs with. They ask it over its socket, as Opsis does (scripts/smoke.mjs runs them):

    docker compose exec -T scriptrunner python -I -B /app/test_scriptrunner.py
"""

from __future__ import annotations

import http.client
import io
import json
import os
import socket
import sys
import textwrap
import unittest
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

SOCKET = "/run/scripts/run.sock"
LIMITS = {"seconds": 60, "memoryBytes": 700 * 2**20, "diskBytes": 200 * 2**20}
NOBODY = [["127.0.0.1", 9]]  # nothing listens there, and it says so at once


class Connection(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


def ask(method: str, path: str, body: Any = None) -> tuple[int, bytes]:
    connection = Connection("scripts", timeout=90)
    connection.request(method, path, None if body is None else json.dumps(body))
    answer = connection.getresponse()
    data = answer.read()
    connection.close()
    return answer.status, data


def start(code: str, slot: str = "test", **more: Any) -> str:
    request = {
        "slot": slot, "code": textwrap.dedent(code), "limits": LIMITS, "addresses": NOBODY,
        "port": 8080, "replace": True, **more,
    }  # fmt: skip
    status, data = ask("POST", "/runs", request)
    assert status == 202, data
    return str(json.loads(data)["id"])


def finish(run: str) -> dict[str, Any]:
    while True:
        found: dict[str, Any] = json.loads(ask("GET", f"/runs/{run}?wait=20")[1])
        if found["status"] == "done":
            return {**found, "id": run}


def run(code: str, slot: str = "test", **more: Any) -> dict[str, Any]:
    return finish(start(code, slot, **more))


def rows(found: dict[str, Any], table: int = 0) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for part in range(found["result"]["tables"][table]["parts"]):
        status, data = ask("GET", f"/runs/{found['id']}/files/{table}/{part}")
        assert status == 200, data
        result += pq.read_table(io.BytesIO(data)).to_pylist()
    return result


class Results(unittest.TestCase):
    def test_rows_state_and_log(self) -> None:
        found = run(
            """
            import opsis, pandas
            print("hello", opsis.secret("KEY"), opsis.state["seen"])
            for page in range(3):
                opsis.save("orders", [{"id": page * 2 + i, "tags": ["a"]} for i in range(2)])
            opsis.save("frame", pandas.DataFrame({"n": [1.5, None], "s": ["x", None]}))
            opsis.state["seen"] = 6
            """,
            secrets={"KEY": "k-123"},
            state={"seen": 0},
        )
        self.assertIsNone(found["error"])
        self.assertEqual(found["log"], "hello k-123 0\n")
        self.assertEqual(found["result"]["state"], {"seen": 6})
        self.assertEqual([t["rows"] for t in found["result"]["tables"]], [6, 2])
        self.assertEqual([r["id"] for r in rows(found)], list(range(6)))
        self.assertEqual(rows(found)[0]["tags"], '["a"]')
        self.assertEqual(rows(found, 1), [{"n": 1.5, "s": "x"}, {"n": None, "s": None}])

    def test_an_error_says_where(self) -> None:
        found = run("import opsis\n\nraise ValueError('no such page')\n")
        self.assertEqual(
            found["error"],
            {"kind": "script", "message": "no such page", "type": "ValueError", "line": 3},
        )
        self.assertIn('File "script.py", line 3', found["log"])
        self.assertNotIn("harness", found["log"])

    def test_a_test_run_keeps_the_first_rows_and_hands_them_over_when_stopped(self) -> None:
        code = """
            import opsis, time
            opsis.save("t", ({"n": n} for n in range(5000)))
            print("waiting")
            time.sleep(60)
            """
        name = start(code, testing=True, keep=1000)
        while "waiting" not in json.loads(ask("GET", f"/runs/{name}")[1])["log"]:
            pass
        ask("POST", f"/runs/{name}/stop")
        found = finish(name)
        self.assertEqual(found["result"]["ended"]["kind"], "stopped")
        self.assertEqual(found["result"]["tables"][0]["rows"], 5000)
        self.assertEqual(len(rows(found)), 1000)

    def test_a_replaced_key_survives_a_failed_run(self) -> None:
        found = run(
            "import opsis\nopsis.set_secret('TOKEN', 'new one')\nraise SystemExit(3)\n",
            secrets={"TOKEN": "old one"},
        )
        self.assertEqual(found["replacedKeys"], {"TOKEN": "new one"})
        self.assertEqual(found["error"]["kind"], "script")


class Confined(unittest.TestCase):
    def test_this_service_has_no_rights_but_to_become_another_user(self) -> None:
        for process in Path("/proc").iterdir():
            if not process.name.isdigit():
                continue
            command = (process / "cmdline").read_bytes().split(b"\0")
            if command[0] == b"python" and command[-2:] == [b"/app/server.py", b""]:
                status = (process / "status").read_text()
        both = (1 << 6) | (1 << 7)  # CAP_SETGID, CAP_SETUID
        for which in ("CapPrm", "CapEff", "CapBnd"):
            held = int(status.split(f"{which}:\t")[1].split()[0], 16)
            self.assertEqual(held, both, which)

    def test_a_script_has_no_rights_and_no_way_to_get_them(self) -> None:
        found = run(
            """
            import os, subprocess, socket
            from pathlib import Path
            status = Path("/proc/self/status").read_text()
            for which in ("CapPrm", "CapEff", "CapAmb"):
                print(which, int(status.split(which + ":")[1].split()[0], 16))
            print("nnp", status.split("NoNewPrivs:")[1].split()[0])
            print("user", os.getuid(), os.getgid(), os.getgroups())

            def attempt(name, do):
                try:
                    do()
                except (OSError, subprocess.CalledProcessError) as exc:
                    print(name, "refused")
                else:
                    print(name, "DONE")

            def socket_of_this_service():
                socket.socket(socket.AF_UNIX).connect("/run/scripts/run.sock")

            route = ["ip", "route", "del", "blackhole", "172.16.0.0/12"]
            server = next(p for p in os.listdir("/proc") if p.isdigit() and
                          b"server.py" in Path("/proc", p, "cmdline").read_bytes())
            attempt("root", lambda: os.setuid(0))
            attempt("other user", lambda: os.setuid(10010))
            attempt("group", lambda: os.setgid(10001))
            attempt("route", lambda: subprocess.run(route, check=True, capture_output=True))
            attempt("socket", socket_of_this_service)
            attempt("kill", lambda: os.kill(int(server), 9))
            attempt("memory", lambda: open(f"/proc/{server}/mem", "rb").read(1))
            attempt("environment", lambda: open(f"/proc/{server}/environ", "rb").read(1))
            attempt("other files", lambda: os.listdir("/work/job"))
            attempt("code", lambda: open("/app/server.py", "a"))
            attempt("packages", lambda: open("/work/packages/x", "w"))
            attempt("disk", lambda: open("/etc/x", "w"))
            """
        )
        self.assertIsNone(found["error"], found["log"])
        self.assertNotIn("DONE", found["log"])
        self.assertEqual(found["log"].count("refused"), 12, found["log"])
        self.assertIn("nnp 1\nuser 10011 10011 []", found["log"])
        self.assertIn("CapPrm 0\nCapEff 0\nCapAmb 0", found["log"])

    def test_networks_of_docker_and_of_the_computer_lead_nowhere(self) -> None:
        """Every address near this container's own, on the ports that Opsis, its database and
        a laptop's services have."""
        found = run(
            """
            import socket, struct
            from concurrent.futures import ThreadPoolExecutor
            from pathlib import Path

            lines = [l.split() for l in Path("/proc/net/route").read_text().splitlines()[1:]]
            gateway = next(l[2] for l in lines if l[1] == "00000000" and l[2] != "00000000")
            gateway = socket.inet_ntoa(struct.pack("<L", int(gateway, 16)))
            first, second = gateway.split(".")[:2]
            hosts = [gateway, "host.docker.internal", "gateway.docker.internal",
                     "169.254.169.254", "192.168.65.254", "192.168.65.1"]
            hosts += [f"172.{n}.0.{last}" for n in range(16, 32) for last in range(1, 8)
                      if (first, second) != ("172", str(n))]
            ports = (80, 443, 2375, 5432, 8080, 18080, 38080, 38081, 11434)

            def answers(address):
                try:
                    socket.create_connection(address, timeout=1).close()
                    return address
                except OSError:
                    return None

            with ThreadPoolExecutor(64) as pool:
                found = list(pool.map(answers, [(h, p) for h in hosts for p in ports]))
            print("tried", len(found))
            print("reached", [a for a in found if a])
            """
        )
        self.assertIsNone(found["error"], found["log"])
        self.assertIn("reached []\n", found["log"])

    def test_it_does_not_run_when_opsis_can_be_reached(self) -> None:
        with socket.socket() as listening:  # stands in for Opsis
            listening.bind(("127.0.0.1", 0))
            listening.listen()
            port = listening.getsockname()[1]
            found = run("print('ran')", addresses=[*NOBODY, ["127.0.0.1", port]])
        self.assertEqual(found["error"]["kind"], "reach")
        self.assertIn(f"127.0.0.1:{port}", found["error"]["message"])
        self.assertEqual(found["log"], "")
        self.assertEqual(run("print('ran')", addresses=[])["error"]["kind"], "reach")

    def test_keys_are_nowhere_to_be_seen(self) -> None:
        found = run(
            """
            import opsis, os
            from pathlib import Path
            seen = []
            for process in Path("/proc").iterdir():
                for name in ("cmdline", "environ"):
                    try:
                        seen.append((process / name).read_bytes())
                    except OSError:
                        pass
            print("in processes", sum(opsis.secret("KEY").encode() in text for text in seen))
            files = [p for p in Path("/work/test").rglob("*") if p.is_file()]
            print("in files", sum(opsis.secret("KEY").encode() in p.read_bytes() for p in files))
            """,
            secrets={"KEY": "needle-4711"},
        )
        self.assertEqual(found["log"], "in processes 0\nin files 0\n")

    def test_a_link_is_not_followed(self) -> None:
        found = run(
            """
            import opsis, os
            opsis.save("t", [{"a": 1}])
            opsis._tables["t"].close()
            os.remove("out/tables/0/part-00000.parquet")
            os.symlink("/app/server.py", "out/tables/0/part-00000.parquet")
            """
        )
        self.assertIsNone(found["error"], found["log"])
        self.assertEqual(ask("GET", f"/runs/{found['id']}/files/0/0")[0], 400)
        self.assertEqual(ask("GET", f"/runs/{found['id']}/files/../0")[0], 400)


class Limits(unittest.TestCase):
    def test_time(self) -> None:
        found = run("import time\ntime.sleep(60)", limits={**LIMITS, "seconds": 2})
        self.assertEqual(found["error"]["kind"], "time")
        self.assertLess(found["seconds"], 30)

    def test_memory(self) -> None:
        found = run("import time\nkept = b'x' * 900_000_000\ntime.sleep(30)")
        self.assertEqual(found["error"]["kind"], "memory")

    def test_disk(self) -> None:
        found = run(
            "import time\nfor n in range(3):\n"
            "    open(f'f{n}', 'wb').write(b'x' * 100_000_000)\ntime.sleep(30)"
        )
        self.assertEqual(found["error"]["kind"], "disk")

    def test_nothing_is_left_for_the_next_run(self) -> None:
        first = run(
            """
            import subprocess, sys
            from pathlib import Path
            Path("/tmp/left").write_text("x")
            Path("/tmp/shut").mkdir()
            Path("/tmp/shut/in").mkdir()
            Path("/tmp/shut/in/file").write_text("x")
            Path("/tmp/shut/in").chmod(0)
            Path("here").write_text("x")
            subprocess.Popen(["sleep", "300"], start_new_session=True)
            """
        )
        self.assertIsNone(first["error"], first["log"])
        second = run(
            """
            import os
            from pathlib import Path
            print(sorted(os.listdir("/tmp")), sorted(os.listdir(".")))
            others = []
            for process in Path("/proc").iterdir():
                try:
                    status = (process / "status").read_text()
                    mine = status.split("Uid:")[1].split()[0] == str(os.getuid())
                    if process.name.isdigit() and mine and int(process.name) != os.getpid():
                        others.append((process / "cmdline").read_bytes())
                except (OSError, IndexError):
                    pass
            print(others)
            """
        )
        self.assertEqual(second["log"], "[] ['home', 'out', 'tmp']\n[]\n")

    def test_a_long_log_keeps_its_beginning_and_its_end(self) -> None:
        found = run("print('first')\nfor n in range(400_000): print('line', n)\nprint('last')")
        self.assertTrue(found["log"].startswith("first\nline 0\n"))
        self.assertTrue(found["log"].endswith("line 399999\nlast\n"))
        self.assertIn("left out here", found["log"])
        self.assertLess(len(found["log"]), 2_000_000)

    def test_a_job_and_a_test_run_side_by_side(self) -> None:
        job = start("import time\ntime.sleep(4)\nprint('job')", slot="job")
        test = run("print('test')")
        self.assertEqual(test["log"], "test\n")
        self.assertNotEqual(json.loads(ask("GET", f"/runs/{job}")[1])["status"], "done")
        self.assertEqual(ask("POST", "/runs", {"slot": "job", "code": "", "limits": LIMITS})[0], 409)
        self.assertEqual(finish(job)["log"], "job\n")


class Packages(unittest.TestCase):
    def test_only_names_with_versions(self) -> None:
        for wrong in ("requests", "git+https://example.com/x", "--index-url=x", "a==1 b==2", "./x"):
            request = {"slot": "test", "code": "", "limits": LIMITS, "packages": [wrong]}
            self.assertEqual(ask("POST", "/runs", request)[0], 400, wrong)

    def test_a_package_is_installed_once(self) -> None:
        try:
            socket.create_connection(("pypi.org", 443), timeout=5).close()
        except OSError:
            self.skipTest("There is no way to PyPI from here.")
        code = "import iniconfig, requests\nprint(iniconfig.__name__)"
        first = run(code, packages=["iniconfig==2.0.0"])
        self.assertIsNone(first["error"], first["log"])
        self.assertIn("Installing iniconfig==2.0.0\n", first["log"])
        self.assertEqual(run(code, packages=["iniconfig==2.0.0"])["log"], "iniconfig\n")
        missing = run("print('ran')", packages=["iniconfig==99.0.0"])
        self.assertEqual(missing["error"]["kind"], "packages")


if __name__ == "__main__":
    passed = unittest.main(verbosity=1, exit=False).result.wasSuccessful()
    sys.stdout.flush()
    sys.stderr.flush()
    # As harness.py ends: a library's threads can bring a process down while it ends.
    os._exit(0 if passed else 1)
