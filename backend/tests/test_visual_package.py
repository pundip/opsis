"""What a visual package must be (opsis.visuals.package), and the page one runs in
(opsis.visuals.frame). No database: installing them is in test_visuals.py.

The cases are in sdk/visuals/tests/cases.json, which the command `npx opsis-viz` is tested
with too: a package it accepts is one that Opsis accepts.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import re
import struct
import zipfile
from collections.abc import Mapping
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from opsis.dashboards.manifests import load_manifests
from opsis.visuals import frame
from opsis.visuals import package as packages

SPEC_DIR = Path("/app/spec")
LIBS = Path("/app/visual-libs")
BUILT_IN = load_manifests(Path("/app/visuals"), SPEC_DIR)
KIT = Path(os.environ.get("OPSIS_REPO_ROOT", "/repo")) / "sdk" / "visuals"
CASES = json.loads((KIT / "tests" / "cases.json").read_text(encoding="utf-8"))
BASE: dict[str, Any] = CASES["base"]


def content(value: Any) -> bytes:
    if isinstance(value, Mapping) and set(value) == {"repeat", "times"}:
        return (value["repeat"] * value["times"]).encode()
    if isinstance(value, str):
        return value.encode()
    return json.dumps(value).encode()


def package_files(
    manifest: Mapping[str, Any] | None = None, files: Mapping[str, Any] | None = None
) -> dict[str, bytes]:
    """The base package of the cases, changed: `manifest` its manifest, `files` its files. A
    null takes a key or a file away."""
    changed = {**BASE["manifest.json"], **(manifest or {})}
    found = {**BASE, "manifest.json": {k: v for k, v in changed.items() if v is not None}}
    found.update(files or {})
    return {name: content(value) for name, value in found.items() if value is not None}


def zipped(files: Mapping[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    made = io.BytesIO()
    with zipfile.ZipFile(made, "w", compression) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return made.getvalue()


def make_package(
    manifest: Mapping[str, Any] | None = None, files: Mapping[str, Any] | None = None
) -> bytes:
    return zipped(package_files(manifest, files))


def read(data: bytes) -> packages.Checked:
    return packages.read(data, SPEC_DIR, BUILT_IN)


@pytest.mark.parametrize("case", CASES["cases"], ids=lambda case: case["name"])
def test_shared_cases(case: dict[str, Any]) -> None:
    files = package_files(case.get("manifest"), case.get("files"))
    if "folder" in case:
        files = {f"{case['folder']}/{name}": data for name, data in files.items()}
    checked = read(zipped(files))
    found = [*checked.problems, *checked.warnings]
    assert {p["path"] for p in checked.problems} == set(case.get("problems", [])), found
    assert {p["path"] for p in checked.warnings} == set(case.get("warnings", [])), found
    for words in case.get("says", []):
        assert any(words in p["message"] for p in found), (words, found)
    assert (checked.package is None) == bool(case.get("problems"))


def test_a_package_gives_what_is_in_it() -> None:
    files = {"README.md": "# Bars \u00e9", "icon.svg": "<svg/>"}
    checked = read(make_package({"icon": "icon.svg"}, files))
    assert checked.package is not None
    assert checked.package.readme == "# Bars \u00e9"
    assert (
        checked.package.icon == "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode()
    )
    sample = checked.package.sample
    assert sample is not None
    assert (sample["rowCount"], sample["truncated"], sample["highlight"]) == (3, False, None)
    again = packages.reopen(make_package(), checked.package.manifest, SPEC_DIR)
    assert again.text("entry") == BASE["visual.js"]
    assert again.readme is None


def test_sample_data_that_miscounts_is_cut_to_the_rows_it_has() -> None:
    """An AI that writes long columns loses count. They are only for trying the visual out."""
    given = json.loads(content(BASE["sample-data.json"]))
    given["columns"][0].append("West")
    given["highlight"] = [given["columns"][0], [1]]
    checked = read(make_package(files={"sample-data.json": given}))
    assert [p["path"] for p in checked.warnings] == [
        "sample-data.json#/columns",
        "sample-data.json#/highlight",
    ]
    assert checked.package is not None
    sample = checked.package.sample
    assert sample is not None
    assert sample["rowCount"] == 1
    assert sample["columns"] == [["North"], [10.5]]
    assert sample["highlight"] == [["North"], [1]]


# ---- zips that are not what they seem -----------------------------------------------------


def patched(data: bytes, signature: bytes, offset: int, value: bytes) -> bytes:
    """A zip with some bytes of each record of one kind changed."""
    made = bytearray(data)
    at = data.find(signature)
    while at != -1:
        made[at + offset : at + offset + len(value)] = value
        at = data.find(signature, at + 4)
    return bytes(made)


LOCAL, CENTRAL = b"PK\x03\x04", b"PK\x01\x02"


def test_zips_that_are_damaged_or_odd_are_refused() -> None:
    good = make_package()
    cases = {
        "not a zip": (b"hello", "not a zip"),
        "empty": (b"", "not a zip"),
        "cut off": (good[:-40], "not a zip"),
        "no files": (zipped({}), "no manifest.json"),
        "packed another way": (zipped(package_files(), zipfile.ZIP_BZIP2), "ordinary zip"),
        "encrypted": (patched(patched(good, LOCAL, 6, b"\x01\x00"), CENTRAL, 8, b"\x01\x00"), "encrypted"),
        "too large": (good + b"\0" * (5 * 1024 * 1024), "The most is 5.0 MB"),
        "up a folder": (zipped({**package_files(), "../evil.js": b"x"}), "in a folder"),
        "an absolute path": (zipped({**package_files(), "/etc/evil": b"x"}), "in a folder"),
        "a drive": (zipped({**package_files(), "C:\\evil.js": b"x"}), "in a folder"),
        "only dots": (zipped({**package_files(), "..": b"x"}), "letters, digits"),
        "a hidden file": (zipped({**package_files(), ".env": b"x"}), "letters, digits"),
        "not text": (make_package(files={"visual.js": None}) and zipped({**package_files(), "visual.js": b"\xff\xfe\x00"}), "not UTF-8"),
        "half a character": (make_package(files={"manifest.json": '{"id": "\\ud800"}'}), "not valid JSON"),
        "a zero character": (make_package(files={"manifest.json": '{"id": "\\u0000"}'}), "zero character"),
        "nested too deep": (make_package(files={"manifest.json": "[" * 100_000}), "manifest.json"),
    }  # fmt: skip
    for name, (data, words) in cases.items():
        checked = read(data)
        assert checked.package is None, name
        assert any(words in f"{p['path']} {p['message']}" for p in checked.problems), (
            name,
            checked.problems,
        )


def test_a_zip_that_lies_about_its_sizes_is_stopped_while_it_is_read() -> None:
    bomb = zipped({**package_files(), "notes.txt": b"\0" * (40 * 1024 * 1024)})
    assert len(bomb) < 100_000
    lying = patched(
        patched(bomb, CENTRAL, 24, struct.pack("<I", 10)), LOCAL, 22, struct.pack("<I", 10)
    )
    for data in (bomb, lying):
        checked = read(data)
        assert checked.package is None
        assert len(checked.problems) == 1


def test_hostile_code_does_not_slow_the_scan_down() -> None:
    """Each of these once made an expression look at the same text over and over."""
    for text in ("\n", "export{ a ", "\nimport a ", "url( ", "location . "):
        big = text * (2_000_000 // len(text))
        checked = read(make_package({"style": "s.css"}, {"visual.js": big, "s.css": big}))
        assert checked.package is not None


# ---- the page ------------------------------------------------------------------------------


def page_of(
    manifest: Mapping[str, Any] | None = None, files: Mapping[str, Any] | None = None
) -> str:
    checked = read(make_package(manifest, files))
    assert checked.package is not None, checked.problems
    return gzip.decompress(frame.render(checked.package, LIBS)).decode()


def payload_of(page: str) -> dict[str, Any]:
    found = re.search(
        r'<script type="application/json" id="opsis-package">(.*?)</script>', page, re.S
    )
    assert found is not None
    result: dict[str, Any] = json.loads(found[1])
    return result


def test_the_page_runs_our_script_and_no_other() -> None:
    page = page_of()
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    assert len(scripts) == 1
    assert scripts[0] == frame.runtime()
    assert "\r" not in scripts[0]
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
    sent = frame.headers()
    policy = dict(part.split(" ", 1) for part in sent["Content-Security-Policy"].split("; "))
    assert policy == {
        "default-src": "'none'",
        "script-src": f"'sha256-{digest}' blob:",
        "style-src": "'unsafe-inline'",
        "img-src": "data:",
        "font-src": "data:",
        "connect-src": "'none'",
        "frame-src": "'none'",
        "worker-src": "'none'",
        "form-action": "'none'",
        "base-uri": "'none'",
        "require-trusted-types-for": "'script'",
        "trusted-types": "opsis",
        "frame-ancestors": "'self'",
        "sandbox": "allow-scripts",
    }
    assert sent["Connection-Allowlist"] == "()"
    assert sent["X-Frame-Options"] == "SAMEORIGIN"
    # The page says the same itself, but for the two that only work in a header.
    said = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page)
    assert said is not None
    inside = said[1].replace("&#x27;", "'")
    assert (
        inside + "; frame-ancestors 'self'; sandbox allow-scripts"
        == sent["Content-Security-Policy"]
    )
    assert page.index("http-equiv") < page.index("<style>") < page.index("<script")


class Tags(HTMLParser):
    """The tags of a page, as a browser finds them, and the text in each."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.found: list[list[str]] = []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self.found.append([tag, ""])

    def handle_data(self, data: str) -> None:
        if self.found:
            self.found[-1][1] += data


def test_nothing_in_a_package_can_end_its_place_in_the_page() -> None:
    code = "export function create() { return '</script><script>alert(1)</script><!--'; }"
    style = "a::after { content: '</style><script>alert(2)</script>' }"
    name = "</title><script>alert(3)</script>"
    page = page_of({"name": name, "style": "s.css"}, {"visual.js": code, "s.css": style})
    tags = Tags(page).found
    assert [tag for tag, _ in tags] == [
        "html", "head", "meta", "meta", "title", "style", "style", "script", "body", "script",
    ]  # fmt: skip
    assert tags[4][1].strip() == name
    assert tags[6][1].strip() == style.replace("</", "<\\/")
    assert tags[9][1].strip() == frame.runtime().strip()
    # `<!--` and then `<script` would let a script go on past its end.
    assert "<" not in tags[7][1].strip()
    assert payload_of(page)["code"] == code


def test_libraries_come_only_when_asked_for() -> None:
    assert payload_of(page_of())["libraries"] == {}
    found = payload_of(page_of({"libraries": ["echarts@6", "d3@7"]}))["libraries"]
    assert sorted(found) == ["d3", "echarts"]
    assert "Licensed to the Apache Software Foundation" in found["echarts"]
    assert "Mike Bostock" in found["d3"]


def test_the_address_changes_with_the_package_and_with_opsis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = frame.revision("a" * 64, LIBS)
    assert frame.revision("a" * 64, LIBS) == first
    assert frame.revision("b" * 64, LIBS) != first
    frame._build.cache_clear()
    monkeypatch.setattr(frame, "BASE_STYLE", "body{}")
    assert frame.revision("a" * 64, LIBS) != first
    frame._build.cache_clear()


def test_the_schemas_allow_the_same_ids_as_the_page() -> None:
    """An id is part of an address, and `not-installed` must never be one."""
    manifest = json.loads((SPEC_DIR / "visual-manifest.schema.json").read_text(encoding="utf-8"))
    pattern = manifest["properties"]["id"]["pattern"]
    assert re.fullmatch(pattern, "not-installed") is None
    assert set(frame.LIBRARIES) == set(manifest["properties"]["libraries"]["items"]["enum"])
