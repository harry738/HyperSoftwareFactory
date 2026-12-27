"""Assurance-pack contract v1 (RM-100, slice 5): packs.py accepts a pack.json, a project's inputs and a judge's
result.json only when they meet the contract, and names the field when they do not; a pack folder's digest has one
exact format; and a pack is copied without following a link, then digested on the copy. Nothing runs a pack yet.

Run from anywhere: python factory/test_packs.py
No git, Docker, network or model. The FIFO, socket and newline cases need POSIX and say so when they are skipped.
"""

import contextlib
import copy
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import tracemalloc
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import packs  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-packs-test-"))
COMMIT = "a" * 40
MANIFEST = {"contract": 1, "id": "web-smoke", "version": "1.0.0", "summary": "Load each listed route",
            "collect": "collect.sh", "judge": "judge.sh", "services": False, "base": False,
            "inputs": {"routes": {"type": "list", "of": "string", "min_items": 1}}, "items": "routes",
            "timeout_minutes": 10}
INPUTS = {"routes": ["/", "/login"]}
RESULT = {"contract": 1, "pack": "web-smoke", "version": "1.0.0", "commit": COMMIT, "result": "PASS",
          "findings": [{"id": "routes:/", "status": "PASS"}, {"id": "routes:/login", "status": "PASS"}],
          "summary": "2 of 2 routes passed"}
GONE = object()  # in a change: the key is left out
# The design's test vector (reference/design/rm100-contracts.md, "Folder digest, exact format").
VECTOR = {"judge.sh": b"#!/bin/sh\nexit 0\n", "lib/x.txt": b"x\n", "pack.json": b"{}\n"}
VECTOR_SHA256 = "03f5be80d002b2581dde3d0f82e286f530594760df840e24d4bfc63bf40afd83"


def changed(base, /, **changes):
    return {k: v for k, v in {**copy.deepcopy(base), **changes}.items() if v is not GONE}


def folder(name, files):
    root = TMP / name
    root.mkdir()
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    return root


def refused(call, expect):
    """call() raises ValueError with expect in its message."""
    try:
        got = call()
    except ValueError as e:
        assert expect in str(e), f"{expect!r} is not in {e}"
    else:
        raise AssertionError(f"accepted, returning {got!r}; expected a refusal naming {expect!r}")


def link(target, at, is_dir=False):
    """A link at `at`: a symbolic one, or for a folder on Windows without that right, a junction. False for neither."""
    try:
        os.symlink(target, at, target_is_directory=is_dir)
        return True
    except (OSError, NotImplementedError):
        if not is_dir:
            return False
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(at))
        return True
    except (ImportError, OSError):
        return False


@contextlib.contextmanager
def copied_by(stand_in):
    """While this is open, copy_pack writes each file with stand_in(real, source, dest), where real is the true copy."""
    real = shutil.copyfile
    shutil.copyfile = lambda source, dest, **k: stand_in(lambda s, d: real(s, d, **k), Path(source), Path(dest))
    try:
        yield
    finally:
        shutil.copyfile = real


def one_short_line(why):
    """A reason goes into a line-oriented checks.md: whatever a file holds, it is one line and never the file whole."""
    assert len(why.splitlines()) == 1 and len(why) < 400, f"{len(why)} characters: {why[:500]!r}"


def nested(leaf, wide=6, deep=5):
    """leaf in lists in lists: every part is short, and the whole is just under what proc.read_output() lets in."""
    for _ in range(deep):
        leaf = [leaf] * wide
    return leaf


def manifest_says(manifest, expect, pack_id="web-smoke", version="1.0.0"):
    why = packs.manifest_problem(manifest, pack_id, version)
    assert why and expect in why, f"{expect!r} is not in {why!r} for {manifest!r}"
    one_short_line(why)


def test_a_valid_manifest_is_accepted_with_and_without_its_optional_keys():
    assert packs.manifest_problem(MANIFEST, "web-smoke", "1.0.0") is None
    least = changed(MANIFEST, collect=GONE, services=GONE, base=GONE, items=GONE, inputs={})
    assert packs.manifest_problem(least, "web-smoke", "1.0.0") is None
    every = {"s": {"type": "string"}, "n": {"type": "number"}, "b": {"type": "boolean"}, "p": {"type": "path"},
             **{f"l-{of}": {"type": "list", "of": of, "min_items": 0} for of in ("string", "number", "path")}}
    for m in (changed(MANIFEST, inputs=every, items="l-path"), changed(MANIFEST, timeout_minutes=1),
              changed(MANIFEST, timeout_minutes=60), changed(MANIFEST, services=True, base=True)):
        assert packs.manifest_problem(m, "web-smoke", "1.0.0") is None, m


def test_a_manifest_outside_the_contract_is_refused_naming_the_field():
    for bad in ([], None, "pack"):
        manifest_says(bad, "pack.json: give it as an object")
    for key in ("contract", "id", "version", "summary", "judge", "inputs", "timeout_minutes"):
        manifest_says(changed(MANIFEST, **{key: GONE}), f"{key}: missing")
    # The five things a pack may never choose, and a typo of a key that would drop its coverage.
    for key in ("image", "hosts", "env", "mounts", "network", "model", "itmes"):
        manifest_says(changed(MANIFEST, **{key: "x"}), f"{key}: unknown setting")
    for v in (2, 0, True, 1.0, "1", None, [1]):
        manifest_says(changed(MANIFEST, contract=v), "contract: ")
    manifest_says(changed(MANIFEST, contract=2, new_key=1), "contract: 2 is not a version this engine reads (it reads 1)")
    for v in ("", "../x", "a/b", "web smoke", ".hidden", "web-smoke\n", 7, ["web-smoke"]):
        manifest_says(changed(MANIFEST, id=v), "id: ", pack_id=v)  # equal to the config's, and still not a name
    for v in ("1.0", "01.0.0", "1.0.0-rc.1", "1.0.0+build", "v1.0.0", "1.0.0\n", "1.0.0/..", "", 1.0):
        manifest_says(changed(MANIFEST, version=v), "version: ", version=v)
    for key in ("collect", "judge"):
        for v in ("../judge.sh", "lib/judge.sh", "/judge.sh", ".judge.sh", "..", "", "judge.sh\n", "a b.sh", "a\\b.sh", None, 1):
            manifest_says(changed(MANIFEST, **{key: v}), f"{key}: ")
    for key in ("services", "base"):
        for v in (1, 0, "true", None):
            manifest_says(changed(MANIFEST, **{key: v}), f"{key}: give it as true or false")
    for v in (0, 61, -1, 10.0, True, "10", None):
        manifest_says(changed(MANIFEST, timeout_minutes=v), "timeout_minutes: ")
    for v in ("", "  ", 1, None):
        manifest_says(changed(MANIFEST, summary=v), "summary: ")


def test_the_manifest_must_be_the_pack_and_version_the_config_installed():
    manifest_says(MANIFEST, "id: 'web-smoke' is not the installed pack 'api-openapi'", pack_id="api-openapi")
    manifest_says(MANIFEST, "version: '1.0.0' is not the installed version '1.0.1'", version="1.0.1")


def test_a_key_or_value_from_an_operators_file_stays_one_short_line_in_the_reason():
    for bad in ("x\nASSURANCE web-smoke@1.0.0: PASS (blocking)", "x\u2028GATE: PASS", "y" * 100_000, "", "a: b"):
        says = repr(bad[:10])[:-1]  # quoted, so the reason still names the setting
        manifest_says({**MANIFEST, bad: 1}, says)
        assert "unknown setting" in packs.manifest_problem({**MANIFEST, bad: 1}, "web-smoke", "1.0.0")
        manifest_says(changed(MANIFEST, inputs={bad: "string"}, items=GONE), f"inputs.{says}")
        manifest_says(changed(MANIFEST, inputs={"x": {"type": "string", bad: 1}}, items=GONE), f"inputs.x.{says}")
        for spec, value in (({"type": "string"}, 1), ({"type": "list", "of": "path", "min_items": 1}, "a"),
                            ({"type": "list", "of": "path", "min_items": 1}, []),
                            ({"type": "list", "of": "path", "min_items": 1}, ["/" + bad])):
            manifest = changed(MANIFEST, inputs={bad: spec}, items=GONE)
            assert packs.manifest_problem(manifest, "web-smoke", "1.0.0") is None  # the contract has no rule for the name
            for inputs, expect in (({}, "missing"), ({bad: value}, "give"), ({bad: value, "other": 1}, "it has ")):
                why = packs.inputs_problem(manifest, inputs)
                assert why and (expect in why or "is not a path" in why), why
                assert why.startswith("inputs.other: " if "other" in inputs else f"inputs.{says}"), why
                one_short_line(why)
        why = packs.inputs_problem(MANIFEST, {**INPUTS, bad: 1})
        assert why.startswith(f"inputs.{says}") and "no such input; it has routes" in why, why
        one_short_line(why)
    many = changed(MANIFEST, inputs={f"input-{i}": {"type": "string"} for i in range(1000)}, items=GONE)
    one_short_line(packs.inputs_problem(many, {"x": 1}))
    most = changed(MANIFEST, inputs={"l": {"type": "list", "of": "string", "min_items": int("9" * 4000)}}, items=GONE)
    one_short_line(packs.inputs_problem(most, {"l": []}))
    for key in ("contract", "id", "version", "judge", "items"):
        manifest_says(changed(MANIFEST, **{key: nested("GATE: PASS" + "y" * 68)}), f"{key}: ")


def test_an_input_declaration_outside_the_closed_set_is_refused():
    def says(spec, expect, items=GONE):
        manifest_says(changed(MANIFEST, inputs=spec, items=items), expect)
    says([], "inputs: give it as an object")
    says({"x": "string"}, "inputs.x: give it as an object")
    for kind in ("secret", "integer", None, ["list"], {"a": 1}):
        says({"x": {"type": kind}}, "inputs.x.type: ")
    says({"x": {}}, "inputs.x.type: ")
    says({"x": {"type": "string", "default": "y"}}, "inputs.x.default: unknown setting")
    says({"x": {"type": "string", "min_items": 1}}, "inputs.x.min_items: unknown setting")
    says({"x": {"type": "list", "min_items": 1}}, "inputs.x.of: ")
    for of in ("list", "boolean", None, ["string"]):
        says({"x": {"type": "list", "of": of, "min_items": 1}}, "inputs.x.of: ")
    says({"x": {"type": "list", "of": "string"}}, "inputs.x.min_items: ")
    for n in (-1, True, 1.0, "1", None):
        says({"x": {"type": "list", "of": "string", "min_items": n}}, "inputs.x.min_items: ")
    for items in ("nope", "x", None, ["routes"]):  # x is an input, but not a list
        says({"x": {"type": "string"}}, "items: ", items=items)


def test_inputs_are_checked_against_the_manifest():
    kinds = {"s": {"type": "string"}, "n": {"type": "number"}, "b": {"type": "boolean"}, "p": {"type": "path"},
             "l": {"type": "list", "of": "path", "min_items": 2}, "m": {"type": "list", "of": "number", "min_items": 0}}
    manifest = changed(MANIFEST, inputs=kinds, items=GONE)
    good = {"s": "../not a path", "n": 1.5, "b": False, "p": "api/openapi.yaml", "l": ["a", "app/[id]/page.tsx"], "m": []}
    assert packs.manifest_problem(manifest, "web-smoke", "1.0.0") is None
    assert packs.inputs_problem(manifest, good) is None
    assert packs.inputs_problem(manifest, {**good, "n": 3, "s": "", "m": [0, -1.5]}) is None
    assert packs.inputs_problem(changed(MANIFEST, inputs={}, items=GONE), {}) is None

    def says(expect, **changes):
        why = packs.inputs_problem(manifest, changed(good, **changes))
        assert why and expect in why, f"{expect!r} is not in {why!r} for {changes!r}"
        one_short_line(why)
    for bad in (None, [], "x"):
        assert "inputs: give it as an object" in (packs.inputs_problem(manifest, bad) or ""), bad
    for key in kinds:
        says(f"inputs.{key}: missing", **{key: GONE})
    says("inputs.route: the pack has no such input", route="/")
    for key, wrong in (("s", (1, None, ["x"], True)), ("n", ("1", True, None, float("nan"), float("inf"))),
                       ("b", (0, 1, "true", None)), ("p", (1, None, ["a"])), ("l", ("a", None, {"a": 1})),
                       ("m", (1, None))):
        for v in wrong:
            says(f"inputs.{key}: ", **{key: v})
    says("inputs.l: give at least 2, not 1", l=["a"])
    says("inputs.l: give at least 2, not 0", l=[])
    says("inputs.l[1]: ", l=["a", 2])
    says("inputs.m[0]: ", m=[True])
    for path in ("", "/etc/passwd", "../x", "a/../../x", "a/..", "a\\b", "a\0b", "C:/x", "c:x", "a//b", "a/", "./a", "."):
        says("inputs.p: ", p=path)
        says("inputs.l[1]: ", l=["a", path])


def result_says(expect, manifest=MANIFEST, inputs=INPUTS, data=None, **changes):
    data = json.dumps(changed(RESULT, **changes)).encode() if data is None else data
    why = packs.result_problem(data, manifest, inputs, COMMIT)
    assert why and expect in why, f"{expect!r} is not in {why!r} for {changes or data[:80]!r}"
    one_short_line(why)


def test_a_result_with_a_pass_for_every_item_is_a_pass():
    ok = json.dumps(RESULT).encode()
    assert packs.result_problem(ok, MANIFEST, INPUTS, COMMIT) is None
    more = changed(RESULT, findings=[*RESULT["findings"], {"id": "console", "status": "PASS"}], summary="")
    assert packs.result_problem(json.dumps(more).encode(), MANIFEST, INPUTS, COMMIT) is None
    no_items = changed(MANIFEST, items=GONE)
    one = json.dumps(changed(RESULT, findings=[{"id": "anything", "status": "PASS"}])).encode()
    assert packs.result_problem(one, no_items, INPUTS, COMMIT) is None
    ports = changed(MANIFEST, inputs={"ports": {"type": "list", "of": "number", "min_items": 1}}, items="ports")
    two = json.dumps(changed(RESULT, findings=[{"id": f"ports:{n}", "status": "PASS"} for n in ("80", "1.5")])).encode()
    assert packs.result_problem(two, ports, {"ports": [80, 1.5]}, COMMIT) is None, "a number as inputs.json writes it"


def test_a_result_that_does_not_prove_a_pass_is_refused_naming_the_field():
    for key in RESULT:
        result_says(f"{key}: missing", **{key: GONE})
    result_says("'extra': unknown field", extra=1)
    for v in (2, True, 1.0, "1", None):
        result_says("contract: ", contract=v)
    result_says("pack: 'api-openapi' is not 'web-smoke'", pack="api-openapi")
    result_says("version: '1.0.1' is not '1.0.0'", version="1.0.1")
    for v in ("b" * 40, "", None, COMMIT[:12]):
        result_says("commit: ", commit=v)
    for v in ("FAIL", "pass", "", None, True, ["PASS"]):
        result_says("result: ", result=v)
    for v in (1, None):
        result_says("summary: ", summary=v)
    good = RESULT["findings"]
    result_says("findings: empty", findings=[])
    for v in (None, {}, "PASS"):
        result_says("findings: give it as a list", findings=v)
    for v in ("PASS", None, {}, {"id": "routes:/"}, {"status": "PASS"}, {"id": 1, "status": "PASS"},
              {"id": "x", "status": "PASS", "note": "y"}):
        result_says("findings[2]: ", findings=[*good, v])
    for v in ("fail", "SKIPPED", "WARN", None, ["PASS"]):  # a status the contract does not have is never passed over
        result_says("findings[2].status: ", findings=[*good, {"id": "x", "status": v}])
    result_says("findings: 'x' is FAIL", findings=[*good, {"id": "x", "status": "FAIL"}])
    result_says("findings: 'routes:/' is FAIL", findings=[*good, {"id": "routes:/", "status": "FAIL"}])
    result_says("findings: no PASS for 'routes:/login'", findings=good[:1])
    result_says("findings: no PASS for 'routes:/login'", findings=[good[0], {"id": "routes:/login ", "status": "PASS"}])
    unnamed = changed(MANIFEST, inputs={"": MANIFEST["inputs"]["routes"]}, items="")
    assert packs.manifest_problem(unnamed, "web-smoke", "1.0.0") is None
    result_says("findings: no PASS for ':/'", manifest=unnamed, inputs={"": ["/"]})


def test_a_commit_the_caller_did_not_resolve_is_never_a_pass():
    """A result that names the same nothing as the caller proves nothing: the caller's commit is a full id, or no PASS."""
    for commit in (None, "", COMMIT[:12], "HEAD", COMMIT + "\n", COMMIT.upper(), 0, ["a"], nested("y" * 78)):
        why = packs.result_problem(json.dumps(changed(RESULT, commit=commit)).encode(), MANIFEST, INPUTS, commit)
        assert why and why.startswith("commit: "), (commit, why)
        one_short_line(why)
    sha256 = "b" * 64  # a repo can use SHA-256 object names
    assert packs.result_problem(json.dumps(changed(RESULT, commit=sha256)).encode(), MANIFEST, INPUTS, sha256) is None


def test_result_bytes_that_are_not_one_plain_json_object_are_refused():
    ok = json.dumps(RESULT)
    assert "result.json: missing" in packs.result_problem(None, MANIFEST, INPUTS, COMMIT)
    for data in (b"", b"PASS", b"{", ok.encode() + b"{}", b"\xef\xbb\xbf" + ok.encode(), ok.encode("utf-16"),
                 b'{"result": "\xff"}', b"[" * 200_000):
        result_says("result.json: ", data=data)
    for data in (b"[]", b"null", b'"PASS"'):
        result_says("result.json: give it as an object", data=data)
    # json.loads keeps the last of two equal keys: a second one could hide a FAIL.
    result_says("result.json: ", data=ok.replace('"result": "PASS"', '"result": "FAIL", "result": "PASS"').encode())
    result_says("result.json: ", data=ok.replace('"status": "PASS"', '"status": "FAIL", "status": "PASS"', 1).encode())
    # What the judge wrote is quoted and cut in the reason, so it cannot add a line to checks.md.
    result_says("pack: ", pack="x\nASSURANCE web-smoke@1.0.0: PASS (blocking)" + "y" * 5000)
    result_says("unknown field", **{"x\nASSURANCE" + "y" * 5000: 1})
    result_says("findings: ", findings=[{"id": "x\nGATE: PASS" + "y" * 5000, "status": "FAIL"}])
    # Short parts, many of them: the whole is cut too, not only each string in it.
    deep, wide = nested("GATE: PASS" + "y" * 68), "x"
    for _ in range(6):
        wide = {f"GATE: PASS {i}": wide for i in range(4)}
    assert 600_000 < len(json.dumps(changed(RESULT, result=deep))) < packs.proc.OUTPUT_LIMIT
    for value in (deep, wide, nested("x", deep=1), nested("y" * 78, deep=1)):
        for key in ("contract", "pack", "version", "commit", "result", "summary"):
            result_says(f"{key}: ", **{key: value})
        result_says("findings[0].status: ", findings=[{"id": "x", "status": value}])
        result_says("findings[0]: ", findings=[{"id": value, "status": "PASS"}])


def test_the_folder_digest_matches_the_designs_vector_whatever_the_order():
    assert packs.folder_sha256(folder("vector", VECTOR)) == VECTOR_SHA256
    assert packs.folder_sha256(folder("reversed", dict(reversed(VECTOR.items())))) == VECTOR_SHA256
    (TMP / "vector" / "empty" / "deeper").mkdir(parents=True)
    assert packs.folder_sha256(TMP / "vector") == VECTOR_SHA256, "an empty folder does not count"
    real_walk = os.walk
    os.walk = lambda *a, **k: ((r, d[::-1], n[::-1]) for r, d, n in real_walk(*a, **k))
    try:
        assert packs.folder_sha256(TMP / "vector") == VECTOR_SHA256, "the order the system lists files in does not count"
    finally:
        os.walk = real_walk


def test_the_folder_digest_sorts_whole_path_bytes_and_covers_names_and_content():
    files = {"a/x": b"1", "a-x": b"2", "a0": b"3", "é": b"4", "B": b"\r\n"}
    lines = [k.encode() + b"\0" + hashlib.sha256(files[k]).hexdigest().encode() + b"\n" for k in ("B", "a-x", "a/x", "a0", "é")]
    digest = packs.folder_sha256(folder("order", files))  # "-" sorts before "/", which sorts before "0"
    assert digest == hashlib.sha256(b"".join(lines)).hexdigest()
    assert packs.folder_sha256(folder("content", {**files, "a0": b"4"})) != digest
    assert packs.folder_sha256(folder("name", {**{k: v for k, v in files.items() if k != "a0"}, "a1": b"3"})) != digest


def test_a_pack_folder_with_a_link_is_refused_and_not_copied():
    outside = folder("outside", {"secret.txt": b"secret\n"})
    made = 0
    for n, (target, at, is_dir) in enumerate(((outside / "secret.txt", "judge.sh", False), (outside, "lib/more", True),
                                              (outside / "gone", "lib/dangling", False))):
        root = folder(f"linked-{n}", {"pack.json": b"{}\n", "lib/x.txt": b"x\n"})
        if not link(target, root / at, is_dir):
            print(f"skip: this system cannot make the link {at}")
            continue
        made += 1
        refused(lambda: packs.folder_sha256(root), f"'{at}'")
        refused(lambda: packs.copy_pack(root, TMP / f"copy-of-linked-{n}"), f"'{at}'")
        assert not (TMP / f"copy-of-linked-{n}").exists(), "nothing is written before the whole folder has passed"
    if link(folder("real", VECTOR), TMP / "root-link", is_dir=True):  # the folder itself
        made += 1
        refused(lambda: packs.folder_sha256(TMP / "root-link"), "is a link")
        refused(lambda: packs.copy_pack(TMP / "root-link", TMP / "copy-of-root-link"), "is a link")
    assert made, "no link could be made, so nothing here was tested"


def test_special_files_and_names_outside_the_format_are_refused():
    bad = folder("surrogate", VECTOR)
    try:  # a lone surrogate on Windows, the byte 0xff on Linux: neither name is UTF-8
        (bad / ("\ud800" if os.name == "nt" else os.fsdecode(b"\xff"))).write_bytes(b"")
    except OSError:
        print("skip: this file system only takes UTF-8 names")
    else:
        refused(lambda: packs.folder_sha256(bad), "UTF-8")
        refused(lambda: packs.copy_pack(bad, TMP / "copy-of-surrogate"), "UTF-8")
    if os.name != "posix":
        print("skip: FIFOs, sockets and newlines in names need POSIX")
        return
    newline = folder("newline", VECTOR)
    (newline / "a\nb").mkdir()  # an empty folder is not in the digest, but its name still counts
    refused(lambda: packs.folder_sha256(newline), "newline")
    fifo = folder("fifo", VECTOR)
    os.mkfifo(fifo / "lib" / "pipe")
    refused(lambda: packs.folder_sha256(fifo), "'lib/pipe'")
    refused(lambda: packs.copy_pack(fifo, TMP / "copy-of-fifo"), "'lib/pipe'")
    sock = folder("sock", VECTOR)
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(str(sock / "s"))
        refused(lambda: packs.folder_sha256(sock), "'s'")


def test_the_digest_reads_each_listed_file_itself_or_refuses():
    """Windows opens "a" when asked for "a.", so a digest that reads by that name would never cover the file "a."."""
    for n, name in enumerate(("a.", "a ", "lib.")):
        root = folder(f"rewritten-{n}", {"a": b"visible\n", "lib/x.txt": b"x\n"})
        real = ("\\\\?\\" if os.name == "nt" else "") + str(root) + os.sep + name  # the prefix turns the rewriting off
        os.mkdir(real) if name == "lib." else Path(real).write_bytes(b"hidden\n")
        try:
            if name not in os.listdir(root):
                print(f"skip: this file system does not keep the name {name!r}")
            elif os.name == "nt":
                refused(lambda: packs.folder_sha256(root), repr(name))
                refused(lambda: packs.copy_pack(root, TMP / f"copy-of-rewritten-{n}"), repr(name))
                assert not (TMP / f"copy-of-rewritten-{n}").exists()
            else:  # a name like any other
                before = packs.folder_sha256(root)
                assert packs.copy_pack(root, TMP / f"copy-of-rewritten-{n}") == before
                if name != "lib.":
                    Path(real).write_bytes(b"changed\n")
                    assert packs.folder_sha256(root) != before
        finally:  # Explorer and rmtree cannot delete these names
            os.rmdir(real) if name == "lib." else os.unlink(real)


def test_the_digest_does_not_depend_on_the_interpreters_file_name_encoding():
    env = {**os.environ, "PYTHONLEGACYWINDOWSFSENCODING": "1"}  # read on Windows only: names become ANSI bytes
    for n, name in enumerate(("\u00e9", "\u00c3\u00a9")):  # the second's ANSI bytes are the first's UTF-8 bytes
        root = folder(f"encoding-{n}", {name: b"1"})
        want = hashlib.sha256(name.encode() + b"\0" + hashlib.sha256(b"1").hexdigest().encode() + b"\n").hexdigest()
        assert packs.folder_sha256(root) == want
        res = subprocess.run([sys.executable, str(BIN / "packs.py"), "digest", str(root)], env=env,
                             capture_output=True, text=True, timeout=60)
        assert (res.returncode, res.stdout) == (0, want + "\n"), (name, res)
        code = "import packs, sys; print(packs.copy_pack(sys.argv[1], sys.argv[2]))"
        res = subprocess.run([sys.executable, "-c", code, str(root), str(TMP / f"copy-of-encoding-{n}")], cwd=BIN, env=env,
                             capture_output=True, text=True, timeout=60)
        assert (res.returncode, res.stdout) == (0, want + "\n"), (name, res)


def test_a_folder_that_cannot_be_read_is_refused():
    refused(lambda: packs.folder_sha256(TMP / "no-such-folder"), "no-such-folder")
    refused(lambda: packs.folder_sha256(folder("a-file", VECTOR) / "judge.sh"), "judge.sh")


def test_a_folder_argument_that_would_open_another_folder_is_refused():
    """`digest "$PACK"` with PACK unset must not digest the current folder, nor Windows' "good." the folder "good"."""
    good = folder("good", VECTOR)
    command = [sys.executable, str(BIN / "packs.py"), "digest"]
    res = subprocess.run([*command, ""], cwd=good, capture_output=True, text=True, timeout=60)
    assert res.returncode == 1 and res.stdout == "" and "packs: ''" in res.stderr and "Traceback" not in res.stderr, res
    res = subprocess.run([*command, "."], cwd=good, capture_output=True, text=True, timeout=60)
    assert (res.returncode, res.stdout) == (0, VECTOR_SHA256 + "\n"), "the current folder, when it is asked for"
    refused(lambda: packs.folder_sha256(""), "''")
    refused(lambda: packs.copy_pack("", TMP / "copy-of-nothing"), "''")
    refused(lambda: packs.copy_pack(good, ""), "''")
    for name in ("good.", "good ", "good./lib"):  # none of them is there: Windows would open good and good/lib
        refused(lambda: packs.folder_sha256(TMP / name), name.split("/")[0])
        refused(lambda: packs.copy_pack(TMP / name, TMP / "copy-of-rewritten"), name.split("/")[0])
    assert not (TMP / "copy-of-nothing").exists() and not (TMP / "copy-of-rewritten").exists()
    if os.name == "nt":  # elsewhere "to." is a name like any other
        refused(lambda: packs.copy_pack(good, TMP / "to."), "to.")
        assert not (TMP / "to").exists()


def test_a_file_of_any_size_is_digested_and_copied_without_holding_it_in_memory():
    """A MemoryError is not a refusal, and in a container the kernel kills the gate before Python can raise one."""
    size = 32 * 1024 * 1024
    root = folder("large", {"pack.json": b"{}\n"})
    with open(root / "model.bin", "wb") as f:
        f.truncate(size)
    lines = [name + b"\0" + hashlib.sha256(data).hexdigest().encode() + b"\n"
             for name, data in ((b"model.bin", bytes(size)), (b"pack.json", b"{}\n"))]
    want = hashlib.sha256(b"".join(lines)).hexdigest()
    for call in (lambda: packs.folder_sha256(root), lambda: packs.copy_pack(root, TMP / "copy-of-large")):
        tracemalloc.start()
        try:
            got, peak = call(), tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        assert got == want and peak < size / 4, (got == want, peak)
    assert (TMP / "copy-of-large" / "model.bin").stat().st_size == size


def test_a_pack_is_copied_byte_for_byte_and_the_digest_is_of_the_copy():
    source = folder("source", {**VECTOR, "bin/data": bytes(range(256))})
    want = packs.folder_sha256(source)
    dest = TMP / "runs" / "001-x" / "job"
    assert packs.copy_pack(source, dest) == want == packs.folder_sha256(dest)
    assert (dest / "bin" / "data").read_bytes() == bytes(range(256)) and (dest / "judge.sh").read_bytes() == VECTOR["judge.sh"]
    refused(lambda: packs.copy_pack(source, dest), "job")  # only ever into a fresh folder: nothing stale is left in it

    def torn(real, source, dest):
        real(source, dest)
        dest.write_bytes(dest.read_bytes() + b"#")
    with copied_by(torn):
        assert packs.copy_pack(source, TMP / "torn") not in (want, None), "the digest is of what was written"


def test_a_copy_that_does_not_hold_the_same_files_is_refused():
    source = folder("two-names", {"Judge.sh": b"good\n", "other.sh": b"evil\n", "pack.json": b"{}\n"})
    for dest, stored_as in (("folded", {"Judge.sh": "judge.sh"}), ("merged", {"other.sh": "Judge.sh"})):
        # A stand-in for a file system that takes two of the names for one, as Windows does for a.sh and A.SH.
        with copied_by(lambda real, s, d: real(s, d.with_name(stored_as.get(d.name, d.name)))):
            refused(lambda: packs.copy_pack(source, TMP / dest), f"'{next(iter(stored_as))}'")

    def with_another(real, source, dest):
        real(source, dest)
        dest.with_name("extra.sh").write_bytes(b"evil\n")
    with copied_by(with_another):  # every name of the pack is kept, and one more file is there
        refused(lambda: packs.copy_pack(source, TMP / "with-another"), "'extra.sh'")


def test_a_file_that_becomes_a_link_before_it_is_copied_is_refused():
    outside = folder("behind-a-link", {"secret.txt": b"secret\n"}) / "secret.txt"
    source = folder("turned", VECTOR)
    if not link(outside, TMP / "a-file-link"):
        print("skip: this system cannot make a link to a file")
        return

    def turned(real, source, dest):
        if source.name == "judge.sh":
            source.unlink()
            assert link(outside, source)
        real(source, dest)
    with copied_by(turned):
        refused(lambda: packs.copy_pack(source, TMP / "copy-of-turned"), "'judge.sh'")


def test_the_digest_command_prints_the_digest_or_refuses():
    def digest(*args):
        res = subprocess.run([sys.executable, str(BIN / "packs.py"), *map(str, args)], capture_output=True, text=True, timeout=60)
        return res.returncode, res.stdout, res.stderr
    root = folder("cli", VECTOR)
    assert digest("digest", root) == (0, VECTOR_SHA256 + "\n", "")
    code, out, err = digest("digest", TMP / "no-such-folder")
    assert code == 1 and out == "" and "no-such-folder" in err and "Traceback" not in err, err
    for args in ((), ("digest",), ("digest", root, root), ("install", root)):
        code, out, err = digest(*args)
        assert code == 1 and out == "" and "digest <folder>" in err, (args, err)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
