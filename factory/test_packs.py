"""Assurance-pack contract v1 (RM-100, slice 5): packs.py accepts a pack.json, a project's inputs and a judge's
result.json only when they meet the contract, and names the field when they do not; a pack folder's digest has one
exact format; and a pack is copied without following a link, then digested on the copy. Nothing runs a pack yet.

Run from anywhere: python factory/test_packs.py
No git, Docker, network or model. The FIFO, socket and newline cases need POSIX and say so when they are skipped.
"""

import copy
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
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


def manifest_says(manifest, expect, pack_id="web-smoke", version="1.0.0"):
    why = packs.manifest_problem(manifest, pack_id, version)
    assert why and expect in why, f"{expect!r} is not in {why!r} for {manifest!r}"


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
    assert "\n" not in why and len(why) < 400, f"the judge's text must not reach checks.md whole: {why!r}"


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


def test_a_folder_that_cannot_be_read_is_refused():
    refused(lambda: packs.folder_sha256(TMP / "no-such-folder"), "no-such-folder")
    refused(lambda: packs.folder_sha256(folder("a-file", VECTOR) / "judge.sh"), "judge.sh")


def test_a_pack_is_copied_byte_for_byte_and_the_digest_is_of_the_copy():
    source = folder("source", {**VECTOR, "bin/data": bytes(range(256))})
    want = packs.folder_sha256(source)
    dest = TMP / "runs" / "001-x" / "job"
    assert packs.copy_pack(source, dest) == want == packs.folder_sha256(dest)
    assert (dest / "bin" / "data").read_bytes() == bytes(range(256)) and (dest / "judge.sh").read_bytes() == VECTOR["judge.sh"]
    refused(lambda: packs.copy_pack(source, dest), "job")  # only ever into a fresh folder: nothing stale is left in it
    real = Path.write_bytes
    Path.write_bytes = lambda self, data: real(self, data + b"#")
    try:
        assert packs.copy_pack(source, TMP / "torn") not in (want, None), "the digest is of what was written"
    finally:
        Path.write_bytes = real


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
