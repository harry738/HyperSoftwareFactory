"""Assurance packs, contract version 1 (RM-100, slice 5): what a pack, its inputs and its result must look like.

A pack is a folder of project-neutral checks the operator installs and pins by digest: pack.json, a judge script, an
optional collect script and any files they read. Nothing here runs one. Design: reference/design/rm100-contracts.md

  manifest_problem(manifest, pack_id, version)       why a parsed pack.json is not that installed pack, or None
  inputs_problem(manifest, inputs)                   why a project's inputs do not fit the manifest, or None
  result_problem(data, manifest, inputs, commit)     why result.json's bytes do not prove a PASS, or None
  folder_sha256(folder)                              the folder digest the operator pins
  copy_pack(source, dest)                            copy a pack into a fresh folder; the digest of the copy

Each *_problem names the field. inputs_problem and result_problem take a manifest that manifest_problem accepted.
folder_sha256 and copy_pack raise ValueError for a folder they refuse or cannot read.

`python factory/bin/packs.py digest <folder>` prints a folder's digest.
"""

import hashlib
import json
import math
import os
import re
import reprlib
import stat
import sys
from pathlib import Path

import proc  # used only inside functions, so proc can import this module too

CONTRACT = 1
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")  # SemVer core only: no + or - in a path
SCRIPT = re.compile(r"(?!\.)[A-Za-z0-9_.-]+")
REQUIRED = ("contract", "id", "version", "summary", "judge", "inputs", "timeout_minutes")
OPTIONAL = ("collect", "services", "base", "items")
ELEMENTS = ("string", "number", "path")
TYPES = ("string", "number", "boolean", "path", "list")
RESULT = ("contract", "pack", "version", "commit", "result", "findings", "summary")

_repr = reprlib.Repr()
_repr.maxstring = _repr.maxother = 80
_show = _repr.repr  # quotes and cuts a value from a file, so it cannot add a line to a log or to checks.md


def _contract_problem(data):
    """A version is read only as the JSON integer: true, 1.0 and "1" are not 1."""
    v = data["contract"]
    if type(v) is not int or v != CONTRACT:
        return f"contract: {_show(v)} is not a version this engine reads (it reads {CONTRACT})"
    return None


def manifest_problem(manifest, pack_id, version):
    """Why a parsed pack.json is not a contract 1 manifest for the pack and version the config installed, or None."""
    if not isinstance(manifest, dict):
        return "pack.json: give it as an object"
    if "contract" in manifest and (why := _contract_problem(manifest)):
        return why  # before the keys: another version may have others
    if missing := [k for k in REQUIRED if k not in manifest]:
        return f"{missing[0]}: missing"
    if unknown := sorted(set(manifest) - {*REQUIRED, *OPTIONAL}):
        return f"{unknown[0]}: unknown setting; a pack may set {', '.join((*REQUIRED, *OPTIONAL))}"
    if not (isinstance(manifest["id"], str) and re.fullmatch(proc.PROJECT_NAME, manifest["id"])):
        return f"id: {_show(manifest['id'])} is not a pack name; {proc.PROJECT_NAME_RULE}"
    if manifest["id"] != pack_id:
        return f"id: {_show(manifest['id'])} is not the installed pack {_show(pack_id)}"
    if not (isinstance(manifest["version"], str) and VERSION.fullmatch(manifest["version"])):
        return f"version: {_show(manifest['version'])} is not <major>.<minor>.<patch>, with nothing after it"
    if manifest["version"] != version:
        return f"version: {_show(manifest['version'])} is not the installed version {_show(version)}"
    if not (isinstance(manifest["summary"], str) and manifest["summary"].strip()):
        return "summary: give it as one line of text"
    for key in ("collect", "judge"):
        if key in manifest and not (isinstance(manifest[key], str) and SCRIPT.fullmatch(manifest[key])):
            return f"{key}: {_show(manifest[key])} is not a file name in the pack folder"
    for key in ("services", "base"):
        if not isinstance(manifest.get(key, False), bool):
            return f"{key}: give it as true or false"
    minutes = manifest["timeout_minutes"]
    if type(minutes) is not int or not 1 <= minutes <= 60:
        return "timeout_minutes: give it as a whole number from 1 to 60"
    if not isinstance(manifest["inputs"], dict):
        return "inputs: give it as an object"
    for name, spec in manifest["inputs"].items():
        if why := _declaration_problem(spec):
            return f"inputs.{name}{why}"
    if "items" in manifest:
        items = manifest["items"]
        if not (isinstance(items, str) and manifest["inputs"].get(items, {}).get("type") == "list"):
            return f"items: {_show(items)} is not the name of a list input"
    return None


def _declaration_problem(spec):
    """Why one entry of the manifest's inputs is not a declaration, starting with its setting, or None."""
    if not isinstance(spec, dict):
        return ": give it as an object"
    if spec.get("type") not in TYPES:
        return f".type: give it as one of {', '.join(TYPES)}"
    if unknown := sorted(set(spec) - ({"type", "of", "min_items"} if spec["type"] == "list" else {"type"})):
        return f".{unknown[0]}: unknown setting for a {spec['type']} input"
    if spec["type"] == "list":
        if spec.get("of") not in ELEMENTS:
            return f".of: give it as one of {', '.join(ELEMENTS)}"
        if type(spec.get("min_items")) is not int or spec["min_items"] < 0:
            return ".min_items: a list must declare it, as a whole number: 1 or more if the pack cannot run without it"
    return None


def inputs_problem(manifest, inputs):
    """Why inputs, a project's settings for the pack, are not exactly what the manifest declares, or None. Whether a
    path input names a file in the candidate's tree is the gate's check, when it has built that tree."""
    if not isinstance(inputs, dict):
        return "inputs: give it as an object"
    if unknown := sorted(set(inputs) - set(manifest["inputs"])):
        return f"inputs.{unknown[0]}: the pack has no such input; it has {', '.join(manifest['inputs']) or 'none'}"
    for name, spec in manifest["inputs"].items():
        if name not in inputs:
            return f"inputs.{name}: missing"
        values = {f"inputs.{name}": inputs[name]}
        if spec["type"] == "list":
            value = inputs[name]
            if not isinstance(value, list):
                return f"inputs.{name}: give it as a list"
            if len(value) < spec["min_items"]:
                return f"inputs.{name}: give at least {spec['min_items']}, not {len(value)}"
            values = {f"inputs.{name}[{i}]": v for i, v in enumerate(value)}
        for where, value in values.items():
            if why := _value_problem(spec.get("of", spec["type"]), value):
                return f"{where}: {why}"
    return None


def _value_problem(kind, value):
    if kind == "boolean":
        return None if isinstance(value, bool) else "give it as true or false"
    if kind == "number":  # json.loads reads NaN and Infinity, which inputs.json could not hold as JSON
        ok = type(value) is int or (type(value) is float and math.isfinite(value))
        return None if ok else "give it as a number"
    if not isinstance(value, str):
        return "give it as text"
    if kind == "path" and (value.startswith("/") or "\\" in value or "\0" in value or re.match("[A-Za-z]:", value)
                           or {"", ".", ".."} & set(value.split("/"))):
        return f"{_show(value)} is not a path inside the repo (relative, / separators, no . or .. part)"
    return None


def _no_repeats(pairs):
    """json.loads keeps the last of two equal keys, so a second "status" could hide a FAIL: refuse both."""
    if len(dict(pairs)) != len(pairs):
        raise ValueError("a key is there twice")
    return dict(pairs)


def result_problem(data, manifest, inputs, commit):
    """Why data, result.json's bytes as proc.read_output() gives them, do not prove a PASS of this pack on commit with
    these inputs, or None. That the judge exited 0 is the caller's check. Every field is required, no other is
    allowed, and a finding is PASS or FAIL, so nothing the judge wrote is passed over."""
    if data is None:
        return "result.json: missing, too large, or a link"
    try:
        result = json.loads(data.decode("utf-8"), object_pairs_hook=_no_repeats)
    except (ValueError, RecursionError) as e:
        return f"result.json: not valid JSON ({e})"
    if not isinstance(result, dict):
        return "result.json: give it as an object"
    if "contract" in result and (why := _contract_problem(result)):
        return why
    if missing := [k for k in RESULT if k not in result]:
        return f"{missing[0]}: missing"
    if unknown := sorted(set(result) - set(RESULT)):
        return f"{_show(unknown[0])}: unknown field"
    for key, want in (("pack", manifest["id"]), ("version", manifest["version"]), ("commit", commit)):
        if result[key] != want:
            return f"{key}: {_show(result[key])} is not {_show(want)}"
    if not isinstance(result["summary"], str):
        return "summary: give it as text"
    findings = result["findings"]
    if not isinstance(findings, list):
        return "findings: give it as a list"
    if not findings:
        return "findings: empty, and a bare PASS proves nothing"
    for i, f in enumerate(findings):
        if not (isinstance(f, dict) and set(f) == {"id", "status"} and isinstance(f["id"], str)):
            return f"findings[{i}]: give it as an id (text) and a status, and nothing else"
        if f["status"] not in ("PASS", "FAIL"):
            return f"findings[{i}].status: {_show(f['status'])} is not PASS or FAIL"
    if failed := [f["id"] for f in findings if f["status"] == "FAIL"]:
        return f"findings: {_show(failed[0])} is FAIL ({len(failed)} of {len(findings)} failed)"
    if result["result"] != "PASS":
        return f"result: {_show(result['result'])} is not PASS"
    if "items" in manifest:
        name, passed = manifest["items"], {f["id"] for f in findings}
        for v in inputs[name]:  # a number's id is its text in inputs.json
            if (want := f"{name}:{v if isinstance(v, str) else json.dumps(v)}") not in passed:
                return f"findings: no PASS for {_show(want)}"
    return None


def _link(p):
    return os.path.islink(p) or getattr(os.path, "isjunction", lambda _: False)(p)


def _files(folder):
    """[(path under folder as bytes, content)] of every file in it, sorted by those bytes. Raises ValueError when
    anything in it is a link (never followed) or a special file, or has a name the digest's lines cannot hold.
    # ponytail: the whole pack is in memory; packs are scripts. Only the operator writes the folder, so a file is
    # checked and then opened: the copy's own digest is what the gate compares."""
    folder, found = Path(folder), []

    def unreadable(e):
        raise e
    try:
        if _link(folder):
            raise ValueError(f"{folder} is a link; give the pack folder itself")
        for root, dirs, names in os.walk(folder, onerror=unreadable, followlinks=False):
            for name in dirs + names:  # each is checked before os.walk could step into it
                path = Path(root) / name
                rel = path.relative_to(folder).as_posix()
                raw = os.fsencode(rel)
                try:
                    raw.decode("utf-8")
                except UnicodeDecodeError:
                    raise ValueError(f"{_show(rel)} in {folder}: the name is not UTF-8") from None
                if b"\n" in raw or b"\0" in raw:
                    raise ValueError(f"{_show(rel)} in {folder}: the name holds a newline or NUL")
                mode = path.lstat().st_mode
                if _link(path) or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                    raise ValueError(f"{_show(rel)} in {folder} is a link or a special file; a pack holds only files and folders")
                if stat.S_ISREG(mode):
                    found.append((raw, path.read_bytes()))
    except OSError as e:
        raise ValueError(f"{folder} cannot be read: {e}") from None
    return sorted(found)


def folder_sha256(folder):
    """The folder digest, contract 1: sha256 over one line per file, sorted by path bytes, each line the path under the
    folder (UTF-8, / separators), a NUL, the lowercase hex sha256 of the file's bytes and a newline. Empty folders and
    file modes do not count. Raises ValueError as _files does."""
    return hashlib.sha256(b"".join(name + b"\0" + hashlib.sha256(data).hexdigest().encode("ascii") + b"\n"
                                   for name, data in _files(folder))).hexdigest()


def copy_pack(source, dest):
    """Copy the pack folder source to dest, which must not exist yet, and return folder_sha256(dest): the digest of
    what will run, not of what was read. Raises ValueError, before writing anything, for a folder _files refuses."""
    files, dest = _files(source), Path(dest)
    try:
        dest.mkdir(parents=True)
        for name, data in files:
            path = dest / os.fsdecode(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    except OSError as e:
        raise ValueError(f"the pack cannot be copied to {dest}: {e}") from None
    return folder_sha256(dest)


def main(argv):
    if len(argv) != 2 or argv[0] != "digest":
        sys.exit("usage: python factory/bin/packs.py digest <folder>")
    try:
        print(folder_sha256(argv[1]))
    except ValueError as e:
        sys.exit(f"packs: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
