"""What an imported visual's package (.opsisviz) must be: a small zip with a manifest, one
JavaScript module and perhaps a style, an icon, sample data, a README and a licence.

`read` checks what can be checked without running the code, and says what is wrong in words
a person, or the AI that wrote it, can act on. None of it protects Opsis from the code: the
sandbox does that (`opsis.visuals.frame`), so what looks forbidden in the code is a warning.

The limits and what is looked for are in spec/visual-package.rules.json. The command
`npx opsis-viz` (sdk/visuals/opsis-viz.mjs) has the same checks from the same file, and
sdk/visuals/tests/cases.json holds both to the same answers.
"""

from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, NoReturn

from opsis.dashboards.manifests import Manifest, config_validator
from opsis.semantic.model import Problem, schema_problems, schema_validator

MANIFEST = "manifest.json"
README = "README.md"
# The files a manifest names, and the key it names each one under.
NAMED = ("entry", "style", "icon", "sampleData")
NUMBERS = ("integer", "float", "decimal")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?")


@dataclass(frozen=True)
class Package:
    """A package that passed every check."""

    manifest: Manifest
    files: Mapping[str, bytes]

    def text(self, key: str) -> str | None:
        """The text of the file the manifest names under `key`, if it names one."""
        name = self.manifest.get(key)
        return None if name is None else _text(self.files[name])

    @property
    def sample(self) -> dict[str, Any] | None:
        """Its sample data, with the parts that may be left out filled in."""
        text = self.text("sampleData")
        if text is None:
            return None
        data = {"truncated": False, "highlight": None, **json.loads(text)}
        data["rowCount"] = _rows(data)
        for part in ("columns", "highlight"):
            if data[part]:
                data[part] = [values[: data["rowCount"]] for values in data[part]]
        return data

    @property
    def readme(self) -> str | None:
        found = next((name for name in self.files if name.lower() == README.lower()), None)
        return None if found is None else _text(self.files[found], errors="replace")

    @property
    def icon(self) -> str | None:
        """Its icon as a data address. It is only ever shown as an image, where an SVG
        runs no script and loads nothing."""
        name = self.manifest.get("icon")
        if name is None:
            return None
        kind = "image/png" if name.endswith(".png") else "image/svg+xml"
        return f"data:{kind};base64,{base64.b64encode(self.files[name]).decode()}"


@dataclass(frozen=True)
class Checked:
    """What `read` found. There is a package only when there are no problems."""

    package: Package | None
    problems: list[Problem] = field(default_factory=list)
    warnings: list[Problem] = field(default_factory=list)


class _Unreadable(Exception):
    """Something so wrong that there is nothing more to check."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(message)
        self.problem: Problem = {"path": path, "message": message}


@lru_cache(maxsize=4)
def rules(spec_dir: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        (spec_dir / "visual-package.rules.json").read_text(encoding="utf-8")
    )
    return found


def reopen(data: bytes, manifest: Manifest, spec_dir: Path) -> Package:
    """A package that passed `read` before."""
    return Package(manifest, _unzip(data, rules(spec_dir)))


def read(data: bytes, spec_dir: Path, built_in: Collection[str]) -> Checked:
    """Check a package. `built_in` has the ids it may not take."""
    given = rules(spec_dir)
    try:
        files = _unzip(data, given)
        manifest = _manifest(files, given)
    except _Unreadable as exc:
        return Checked(None, [exc.problem])
    problems: list[Problem] = []
    warnings: list[Problem] = []

    def wrong(path: str, message: str) -> None:
        problems.append({"path": path, "message": message})

    def look(path: str, message: str) -> None:
        warnings.append({"path": path, "message": message})

    validator = schema_validator(spec_dir, "visual-package.schema.json")
    for problem in schema_problems(validator, manifest):
        wrong(f"{MANIFEST}#{problem['path']}", problem["message"])
    for key in ("id", "version"):  # Python's `$` lets a line break through at the end
        if not problems and manifest[key] != manifest[key].strip():
            wrong(f"{MANIFEST}#/{key}", "It ends with a line break.")
    if problems:
        return Checked(None, problems)  # the checks below take a manifest that is right

    if manifest["id"] in {*built_in, *given["reservedIds"]}:
        wrong(
            f"{MANIFEST}#/id",
            f"{manifest['id']!r} is a visual that Opsis has built in. Use another id, for example "
            f"{'my_' + manifest['id']!r}.",
        )
    if manifest["sdkVersion"] not in given["sdkVersions"]:
        wrong(
            f"{MANIFEST}#/sdkVersion",
            f"The package is written for SDK {manifest['sdkVersion']}. This Opsis has SDK "
            f"{' and '.join(given['sdkVersions'])}.",
        )
    for name, option in manifest["configSchema"]["properties"].items():
        for error in config_validator(option).iter_errors(option["default"]):
            wrong(
                f"{MANIFEST}#/configSchema/properties/{name}/default",
                f"The default does not fit the option: {error.message[:300]}",
            )
    for key in NAMED:
        if key in manifest and manifest[key] not in files:
            wrong(f"{MANIFEST}#/{key}", f"There is no file {manifest[key]!r} in the package.")
    _check_others(wrong, look, manifest, files, given)
    if not problems:
        _check_named(wrong, look, manifest, files, given, spec_dir)
    if problems:
        return Checked(None, problems, warnings)
    return Checked(Package(manifest, files), [], warnings)


# ---- the zip -------------------------------------------------------------------------


def _size(count: int) -> str:
    return f"{count / 1024 / 1024:.1f} MB" if count >= 1024 * 1024 else f"{count / 1024:.0f} kB"


def _unzip(data: bytes, given: Mapping[str, Any]) -> dict[str, bytes]:
    """The files of the zip by name. Every limit holds while it is read: what a zip says
    about its own sizes is not believed."""
    limits = given["limits"]
    if len(data) > limits["zipBytes"]:
        raise _Unreadable(
            "", f"The package is {_size(len(data))}. The most is {_size(limits['zipBytes'])}."
        )
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = _names(archive, given)
            files: dict[str, bytes] = {}
            left = limits["unpackedBytes"]
            for name, info in entries.items():
                if info.flag_bits & 0x1:
                    raise _Unreadable(name, "The file is encrypted. Make the zip without one.")
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise _Unreadable(
                        name,
                        "The file is packed in a way Opsis does not read. Use an ordinary zip.",
                    )
                with archive.open(info) as source:
                    content = source.read(left + 1)
                left -= len(content)
                if left < 0:
                    most = _size(limits["unpackedBytes"])
                    raise _Unreadable("", f"Unpacked, the files come to more than {most}.")
                files[name] = content
            return files
    except _Unreadable:
        raise
    except Exception:  # a damaged or made-up zip fails in many ways
        raise _Unreadable(
            "", "This is not a package: the file is not a zip, or it is damaged."
        ) from None


def _names(archive: zipfile.ZipFile, given: Mapping[str, Any]) -> dict[str, zipfile.ZipInfo]:
    """The files in the zip by their own names. They lie side by side, or together in one
    folder, as some programs pack them."""
    ignored = set(given["ignored"])
    found = [
        (info.filename.replace("\\", "/").split("/"), info)
        for info in archive.infolist()
        if not info.is_dir()
    ]
    found = [(parts, info) for parts, info in found if not ignored & set(parts)]
    if len(found) > given["limits"]["files"]:
        raise _Unreadable(
            "",
            f"The package has {len(found)} files. The most is {given['limits']['files']}: put the "
            "code in one file.",
        )
    folders = {parts[0] for parts, _ in found if len(parts) > 1}
    if len(folders) == 1 and all(len(parts) > 1 for parts, _ in found):
        found = [(parts[1:], info) for parts, info in found]
    names: dict[str, zipfile.ZipInfo] = {}
    for parts, info in found:
        name = "/".join(parts)
        if len(parts) > 1:
            raise _Unreadable(
                name, "The file is in a folder. Put every file at the top of the zip."
            )
        if not re.fullmatch(given["fileName"], name):
            raise _Unreadable(
                name, "Use only letters, digits, dots, dashes and underscores in file names."
            )
        if name.lower() in {other.lower() for other in names}:
            raise _Unreadable(name, "The zip has two files of this name.")
        names[name] = info
    return names


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def _json(files: Mapping[str, bytes], name: str) -> Any:
    try:
        found = json.loads(_text(files[name]), parse_constant=_refuse_constant)
        # Half a character, or a zero one, could be neither stored nor shown.
        again = json.dumps(found, ensure_ascii=False)
        again.encode()
        if "\\u0000" in again:
            raise ValueError("it has a zero character in it")
        return found
    except UnicodeDecodeError:
        raise _Unreadable(name, "The file is not UTF-8 text.") from None
    except RecursionError:
        raise _Unreadable(name, "The file is nested too deep.") from None
    except ValueError as exc:
        raise _Unreadable(name, f"The file is not valid JSON: {exc}.") from None


def _text(content: bytes, errors: str = "strict") -> str:
    return content.decode("utf-8-sig", errors)  # some editors put a mark before the text


def _manifest(files: Mapping[str, bytes], given: Mapping[str, Any]) -> Any:
    if MANIFEST not in files:
        raise _Unreadable(MANIFEST, "The package has no manifest.json, which describes the visual.")
    if len(files[MANIFEST]) > given["limits"]["manifestBytes"]:
        raise _Unreadable(
            MANIFEST, f"The file is larger than {_size(given['limits']['manifestBytes'])}."
        )
    return _json(files, MANIFEST)


# ---- its files -----------------------------------------------------------------------


def _check_others(
    wrong: Any, look: Any, manifest: Manifest, files: Mapping[str, bytes], given: Mapping[str, Any]
) -> None:
    """One file of code, and nothing that is not used."""
    named = {manifest.get(key) for key in NAMED}
    for name in files:
        if name in named or name == MANIFEST:
            continue
        kind = name.rpartition(".")[2].lower() if "." in name else "txt"
        if kind in given["scripts"]:
            wrong(
                name,
                "A package has one file of code, its `entry`: put this code in "
                f"{manifest['entry']}.",
            )
        elif kind not in given["expected"]:
            look(name, "Opsis does not use this file.")


def _check_named(
    wrong: Any,
    look: Any,
    manifest: Manifest,
    files: Mapping[str, bytes],
    given: Mapping[str, Any],
    spec_dir: Path,
) -> None:
    for key in ("entry", "style"):
        name = manifest.get(key)
        if name is None:
            continue
        try:
            text = _text(files[name])
        except UnicodeDecodeError:
            wrong(name, "The file is not UTF-8 text.")
            continue
        for rule in given["scan"][key]:
            matches = re.finditer(rule["find"], text)
            first = next(matches, None)
            if first is not None:
                times = 1 + sum(1 for _ in matches)
                more = f" ({times} times)" if times > 1 else ""
                # Where the code begins, not the line break before it.
                at = first.end() - len(first.group().lstrip())
                line = text.count("\n", 0, at) + 1
                look(f"{name}:{line}", f"It uses {rule['what']}{more}: {rule['why']}.")
        if key == "entry" and not re.search(given["exportsCreate"], text):
            look(name, "No `export function create(host)` was found, which Opsis calls.")
    icon = manifest.get("icon")
    if icon is not None:
        most = given["limits"]["iconBytes"]
        if len(files[icon]) > most:
            wrong(icon, f"The icon is {_size(len(files[icon]))}. The most is {_size(most)}.")
        elif icon.endswith(".png") and not files[icon].startswith(b"\x89PNG\r\n\x1a\n"):
            wrong(icon, "The icon is not a PNG image.")
        elif icon.endswith(".svg") and b"<svg" not in files[icon]:
            wrong(icon, "The icon is not an SVG image.")
    sample = manifest.get("sampleData")
    if sample is not None:
        most = given["limits"]["sampleBytes"]
        if len(files[sample]) > most:
            wrong(
                sample,
                f"The sample data is {_size(len(files[sample]))}. The most is {_size(most)}.",
            )
        else:
            _check_sample(wrong, look, manifest, files, spec_dir)


def _rows(data: Mapping[str, Any]) -> int:
    """How many rows sample data has: as many as its shortest column. An AI that writes them
    column by column loses count easily, and it is only for trying the visual out."""
    columns = [*data["columns"], *(data.get("highlight") or [])]
    return min((len(values) for values in columns), default=0)


def _check_sample(
    wrong: Any, look: Any, manifest: Manifest, files: Mapping[str, bytes], spec_dir: Path
) -> None:
    """Sample data as Opsis would give it: the right shape, each role filled as the manifest
    asks, and values of each field's type."""
    name = manifest["sampleData"]
    try:
        data = _json(files, name)
    except _Unreadable as exc:
        wrong(exc.problem["path"], exc.problem["message"])
        return
    found = schema_problems(schema_validator(spec_dir, "visual-data.schema.json"), data)
    for problem in found[:20]:
        wrong(f"{name}#{problem['path']}", problem["message"])
    if found:
        return
    fields, columns = data["fields"], data["columns"]
    rows = _rows(data)
    for part in ("columns", "highlight"):
        if data.get(part) is None:
            continue
        sizes = [len(values) for values in data[part]]
        if len(sizes) != len(fields):
            wrong(
                f"{name}#/{part}",
                f"There are {len(fields)} fields and {len(sizes)} columns. Each field needs one.",
            )
            return
        if any(size != rows for size in sizes):
            counted = ", ".join(str(size) for size in sizes)
            look(
                f"{name}#/{part}",
                f"All columns should have the same number of values, and they have {counted}. "
                f"Opsis uses the first {rows} of each.",
            )
    if data.get("rowCount", rows) != rows:
        look(f"{name}#/rowCount", f"It says {data['rowCount']}, and there are {rows} rows.")
    filled = Counter(entry["role"] for entry in fields)
    for role in filled:
        if role not in manifest["roles"]:
            known = ", ".join(manifest["roles"]) or "none"
            wrong(f"{name}#/fields", f"The manifest has no role {role!r}. Its roles: {known}.")
    for role, rule in manifest["roles"].items():
        if not rule["min"] <= filled[role] <= rule["max"]:
            wrong(
                f"{name}#/fields",
                f"The role {role!r} takes {rule['min']} to {rule['max']} field(s), and has "
                f"{filled[role]}.",
            )
    for index, entry in enumerate(fields):
        rule = manifest["roles"].get(entry["role"])
        if rule is None:
            continue
        if rule["kind"] == "measure" and entry["type"] not in NUMBERS:
            wrong(f"{name}#/fields/{index}/type", "A measure is an integer, a float or a decimal.")
        wanted = _kind(entry["type"])
        if rule["kind"] != "measure" and rule.get("types") and wanted not in rule["types"]:
            wrong(
                f"{name}#/fields/{index}/type",
                f"The role {entry['role']!r} takes {' or '.join(rule['types'])}.",
            )
        for row, value in enumerate(columns[index]):
            if value is not None and not _fits(value, entry["type"]):
                wrong(
                    f"{name}#/columns/{index}/{row}",
                    f"{json.dumps(value)} is not a value of the type {entry['type']}"
                    + (": write a day as 2026-03-31." if entry["type"] == "date" else ".")
                    + (" Numbers are not in quotes." if entry["type"] in NUMBERS else ""),
                )
                break


def _kind(type_: str) -> str:
    """The type of a field as roles name it."""
    if type_ in NUMBERS:
        return "number"
    return "time" if type_ in ("date", "timestamp") else type_


def _fits(value: Any, type_: str) -> bool:
    if type_ in NUMBERS:
        number = isinstance(value, int | float) and not isinstance(value, bool)
        return number and (type_ != "integer" or float(value).is_integer())
    if type_ == "boolean":
        return isinstance(value, bool)
    if not isinstance(value, str):
        return False
    if type_ == "date":
        return DAY.fullmatch(value) is not None
    if type_ == "timestamp":
        return TIME.fullmatch(value) is not None
    return True
