"""Scan results, parsed and compared with the base (RM-011, slice 6a of reference/design/rm090-assurance.md): the
exit-code table per tool, strict JSON, fingerprints, the multiset difference, the range patch and the policy per kind.
The gitleaks, osv-scanner and semgrep reports are canned: no scanner, model or network is needed.

Run from anywhere: python factory/test_scan.py
"""

import contextlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import proc  # noqa: E402
import scan  # noqa: E402

BLOCK_ALL = {"secrets": "block", "deps": "block", "sast": "block"}
NO_PATCH = b""


# canned reports, in the shape each tool writes

def leaks(*found, tree="candidate"):
    """gitleaks: (rule, path, start line[, end line]) each."""
    return json.dumps([{"RuleID": f[0], "Description": "a rule", "StartLine": f[2], "EndLine": f[-1], "StartColumn": 1,
                        "EndColumn": 9, "Match": "REDACTED", "Secret": "REDACTED", "SymlinkFile": "", "Commit": "",
                        "File": f"/work/{tree}/{f[1]}" if tree else f"/work/{f[1]}", "Entropy": 3.5, "Author": "",
                        "Email": "", "Date": "", "Message": "", "Tags": [], "Fingerprint": "x"} for f in found]).encode()


def osv(*found, tree="candidate"):
    """osv-scanner: (manifest, ecosystem, package, version, vuln id, max_severity) each."""
    return json.dumps({"results": [
        {"source": {"path": f"/work/{tree}/{manifest}", "type": "lockfile"},
         "packages": [{"package": {"name": name, "version": version, "ecosystem": ecosystem},
                       "vulnerabilities": [{"id": vuln, "aliases": ["CVE-0000-0001"], "modified": "x"}],
                       "groups": [{"ids": [vuln], "aliases": [vuln], "max_severity": score}]}]}
        for manifest, ecosystem, name, version, vuln, score in found], "experimental_config": {}}).encode()


def semgrep(*found, tree="candidate", errors=()):
    """semgrep: (rule, path, line, severity) each; errors: levels."""
    return json.dumps({"version": "1.0.0", "paths": {"scanned": []}, "results": [
        {"check_id": rule, "path": f"/work/{tree}/{path}", "start": {"line": line, "col": 1, "offset": 0},
         "end": {"line": line, "col": 5, "offset": 4},
         "extra": {"message": "m", "severity": severity, "metadata": {}, "lines": "requires login"}}
        for rule, path, line, severity in found],
        "errors": [{"code": 3, "level": level, "type": "Syntax error", "message": "m"} for level in errors]}).encode()


def reader(files):
    return lambda path: files.get(path)


def judged(policies=None, base_files=None, files=None, base=None, patch=NO_PATCH, **runs):
    """judge() with clean runs for every tool, except those given as secrets=, secrets_range=, deps= or sast=, each
    (code, report). base: the same for the base tree."""
    clean = {"secrets": (0, b"[]"), "secrets-range": (0, b"[]"), "deps": (128, b""), "sast": (0, semgrep())}
    counts = {kind: scan.base_counts(kind, scan.Run(*(base or {}).get(kind, clean[kind])), reader(base_files or {}))
              for kind in scan.KINDS}
    given = {name.replace("_", "-"): run for name, run in runs.items()}
    return scan.judge(policies or BLOCK_ALL, counts, {k: scan.Run(*r) for k, r in {**clean, **given}.items()},
                      reader(files or {}), patch)


def refused(call, *args):
    try:
        call(*args)
    except scan.ScanError as e:
        return str(e)
    raise AssertionError(f"{call.__name__}{args} was accepted")


# exit codes

def test_exit_codes_per_tool():
    files = {"a.py": b"one\n", "package-lock.json": b"{}"}
    leak, vuln, bug = leaks(("r", "a.py", 1)), osv(("package-lock.json", "npm", "p", "1", "V-1", "9.8")), semgrep(("r", "a.py", 1, "ERROR"))
    for kind, code, report, want in [
            ("secrets", 0, b"[]", 0), ("secrets", 3, leak, 1), ("secrets", 1, leak, None), ("secrets", 126, leak, None),
            ("deps", 0, osv(), 0), ("deps", 1, vuln, 1), ("deps", 128, None, 0), ("deps", 128, b"no packages", 0),
            ("deps", 3, vuln, None), ("deps", 127, osv(), None), ("deps", 129, osv(), None),
            ("sast", 0, semgrep(), 0), ("sast", 0, bug, 1), ("sast", 1, bug, None), ("sast", 2, semgrep(), None),
            *((kind, code, report, None) for kind, report in (("secrets", b"[]"), ("deps", osv()), ("sast", semgrep()))
              for code in (None, -9, 124, 125, 137))]:
        run = scan.Run(code, report)
        if want is None:
            assert "exit" in refused(scan.base_counts, kind, run, reader(files)), (kind, code)
        else:
            tree = {"secrets": leaks(("r", "a.py", 1), tree="base"), "sast": semgrep(("r", "a.py", 1, "ERROR"), tree="base"),
                    "deps": osv(("package-lock.json", "npm", "p", "1", "V-1", "9.8"), tree="base")}
            run = run._replace(report=tree[kind]) if want else run
            assert sum(map(len, scan.base_counts(kind, run, reader(files)).values())) == want, (kind, code)


def test_an_exit_code_is_an_integer():
    """Python has False == 0.0 == 0: neither is a tool that said it is clean."""
    for kind, codes, report in [("secrets", (False, 0.0, -0.0, 3.0), b"[]"), ("secrets_range", (False, 0.0), b"[]"),
                                ("deps", (False, True, 1.0, 128.0), osv(("l", "npm", "p", "1", "V", "9.8"))),
                                ("sast", (False, 0.0), semgrep())]:
        for code in codes:
            verdict, problems, _ = judged(**{kind: (code, report)})
            assert verdict == "FAIL" and "exit" in problems[0], (kind, code, problems)


def test_gitleaks_exit_1_is_a_tool_error_and_3_is_findings():
    files = {"a.py": b"token = example\n"}
    verdict, problems, diffs = judged(files=files, secrets=(1, leaks(("r", "a.py", 1))))
    assert verdict == "FAIL" and "exit 1" in problems[0] and "secrets" not in diffs, (problems, diffs)
    verdict, problems, diffs = judged(files=files, secrets=(3, leaks(("r", "a.py", 1))))
    assert verdict == "FAIL" and not problems and len(diffs["secrets"].blocking) == 1, (problems, diffs)
    report_only = {**BLOCK_ALL, "secrets": "report"}
    assert judged(report_only, files=files, secrets=(1, b"[]"))[0] == "FAIL", "a tool error fails under any policy"


def test_a_findings_code_with_no_finding_is_not_a_clean_scan():
    for kind, code, report in [("secrets", 3, b"[]"), ("secrets-range", 3, b"[]"), ("deps", 1, osv())]:
        verdict, problems, _ = judged(**{kind.replace("-", "_"): (code, report)})
        assert verdict == "FAIL" and "lists none" in problems[0], (kind, problems)
    # the other way round, a finding in the report counts whatever the code says
    assert judged(files={"a.py": b"x\n"}, secrets=(0, leaks(("r", "a.py", 1))))[0] == "FAIL"


# strict JSON

def test_malformed_json_fails():
    good = {"secrets": leaks(("r", "a.py", 1)), "secrets_range": b"[]", "deps": osv(), "sast": semgrep()}
    for name, report in good.items():
        for bad in (None, b"", b"null", b"{}" if name.startswith("secrets") else b"[]", b"[" * 100_000, report[:-1],
                    report + b"x", b"\xff\xfe", b'{"results": [], "results": [], "errors": []}',
                    b'{"results": [], "errors": [], "x": NaN}', b'{"results": {}, "errors": []}',
                    b'{"results": [1], "errors": []}', b"[1]"):
            code = 3 if name == "secrets" else 0
            verdict, problems, _ = judged(files={"a.py": b"x\n"}, **{name: (code, bad)})
            assert verdict == "FAIL" and "could not be read" in problems[0], (name, bad and bad[:40], problems)


def test_a_field_missing_or_of_another_type_fails():
    files = {"a.py": b"one\n"}
    for kind, code, report, paths in [
            ("secrets", 3, leaks(("r", "a.py", 1)), [(0, "RuleID"), (0, "File"), (0, "StartLine")]),
            ("secrets_range", 3, leaks(("r", "range.patch", 1), tree=None),
             [(0, "RuleID"), (0, "File"), (0, "StartLine"), (0, "EndLine")]),
            ("deps", 1, osv(("a.lock", "npm", "p", "1", "V-1", "9.8")),
             [("results",), ("results", 0, "source"), ("results", 0, "source", "path"), ("results", 0, "packages"),
              ("results", 0, "packages", 0, "package"), ("results", 0, "packages", 0, "package", "name"),
              ("results", 0, "packages", 0, "package", "ecosystem"), ("results", 0, "packages", 0, "package", "version"),
              ("results", 0, "packages", 0, "vulnerabilities", 0, "id")]),
            ("sast", 0, semgrep(("r", "a.py", 1, "ERROR"), errors=["warn"]),
             [("results",), ("errors",), ("errors", 0, "level"), ("results", 0, "check_id"), ("results", 0, "path"),
              ("results", 0, "start"), ("results", 0, "start", "line"), ("results", 0, "extra"),
              ("results", 0, "extra", "severity")])]:
        for path in paths:
            for change in ("drop", None, True, 1.0):
                data = json.loads(report)
                at = data
                for key in path[:-1]:
                    at = at[key]
                if change == "drop":
                    del at[path[-1]]
                else:
                    at[path[-1]] = change
                verdict, problems, _ = judged(files=files, **{kind: (code, json.dumps(data).encode())})
                assert verdict == "FAIL" and path[-1] in problems[0], (kind, path, change, problems)


def test_a_problem_never_quotes_the_report():
    report = b'[{"Match": "example-credential" oops'
    _, problems, _ = judged(secrets=(3, report))
    assert problems and "example-credential" not in str(problems), problems


# the difference between base and candidate

def test_only_a_finding_new_against_the_base_blocks():
    base_files = {"a.py": b"import os\ntoken = one\n"}
    files = {"a.py": b"import os\n\n\n    token  =  one\nother = two\n", "b.py": b"token = one\n"}
    base = {"secrets": (3, leaks(("key", "a.py", 2), tree="base"))}
    verdict, problems, diffs = judged(base_files=base_files, files=files, base=base, secrets=(3, leaks(("key", "a.py", 4))))
    assert verdict == "PASS" and not problems, "moved down and re-indented: the same finding"
    assert diffs["secrets"].new == [] and [f.line for f in diffs["secrets"].known] == [4], diffs
    for other in (("key", "a.py", 5), ("key", "b.py", 1), ("pem", "a.py", 4)):  # another line, another file, another rule
        verdict, _, diffs = judged(base_files=base_files, files=files, base=base, secrets=(3, leaks(other)))
        (new,) = diffs["secrets"].new
        assert verdict == "FAIL" and (new.rule, new.path, new.line) == other and diffs["secrets"].blocking == [new], other


def test_whitespace_that_splits_a_word_makes_another_line():
    """Its amount does not count; whether there is any does."""
    base = {"secrets": (3, leaks(("key", "a.py", 1), tree="base"))}
    for now, verdict in [(b"\tpass  word ", "PASS"), (b"password", "FAIL"), (b"pass wo rd", "FAIL")]:
        got = judged(base_files={"a.py": b"pass word\n"}, files={"a.py": now + b"\n"}, base=base,
                     secrets=(3, leaks(("key", "a.py", 1))))
        assert got[0] == verdict and not got[1], (now, got)


def test_a_duplicated_vulnerable_line_is_new():
    base_files, files = {"a.py": b"eval(x)\n"}, {"a.py": b"eval(x)\npass\neval(x)\n"}
    base = {"sast": (0, semgrep(("eval", "a.py", 1, "ERROR"), tree="base"))}
    verdict, _, diffs = judged(base_files=base_files, files=files, base=base,
                               sast=(0, semgrep(("eval", "a.py", 1, "ERROR"), ("eval", "a.py", 3, "ERROR"))))
    assert verdict == "FAIL" and [f.line for f in diffs["sast"].new] == [3] and len(diffs["sast"].known) == 1, diffs
    # as many copies as the base has are all known, and one more is one new
    two = [("eval", "a.py", line, "ERROR") for line in (1, 3)]
    for now, new in [(files["a.py"], []), (files["a.py"] + b"eval(x)\n", [4])]:
        got = judged(base_files=files, files={"a.py": now}, base={"sast": (0, semgrep(*two, tree="base"))},
                     sast=(0, semgrep(*two, *(("eval", "a.py", line, "ERROR") for line in new))))
        assert got[0] == ("FAIL" if new else "PASS") and [f.line for f in got[2]["sast"].new] == new, (now, got)
        assert [f.line for f in got[2]["sast"].known] == [1, 3], (now, got)
    # and one copy fewer than the base is no finding at all
    verdict, _, diffs = judged(base_files=files, files=base_files, sast=(0, semgrep(("eval", "a.py", 1, "ERROR"))),
                               base={"sast": (0, semgrep(("eval", "a.py", 1, "ERROR"), ("eval", "a.py", 3, "ERROR"), tree="base"))})
    assert verdict == "PASS" and diffs["sast"].new == [], diffs


def test_a_dependency_is_its_ecosystem_package_vulnerability_and_manifest():
    old = ("web/package-lock.json", "npm", "left", "1.0.0", "V-1", "7.5")
    base = {"deps": (1, osv(old, tree="base"))}
    for changed, is_new in [({}, False), ({3: "1.0.1"}, False), ({0: "package-lock.json"}, True), ({1: "PyPI"}, True),
                            ({2: "right"}, True), ({4: "V-2"}, True)]:
        now = tuple(changed.get(i, part) for i, part in enumerate(old))
        verdict, problems, diffs = judged(base=base, deps=(1, osv(now)))
        assert not problems and (verdict == "FAIL") == is_new == bool(diffs["deps"].new), (changed, problems, diffs)
    (found,) = judged(deps=(1, osv(old)))[2]["deps"].new
    assert (found.kind, found.rule, found.path, found.line, found.severity) == ("deps", "V-1", old[0], None, "high"), found
    assert found.package == "npm left 1.0.0", "the builder has to know what to upgrade"


def test_base_counts_survive_a_json_cache():
    files = {"a.py": b"eval(x)\neval(x)\n"}
    counts = scan.base_counts("sast", scan.Run(0, semgrep(("e", "a.py", 1, "ERROR"), ("e", "a.py", 2, "ERROR"), tree="base")),
                              reader(files))
    assert list(counts.values()) == [["error", "error"]] and json.loads(json.dumps(counts)) == counts, counts
    assert "eval" not in json.dumps(counts) and "a.py" not in json.dumps(counts), "fingerprints only, never tool output"
    counts = scan.base_counts("deps", scan.Run(1, osv(("l", "npm", "p", "1", "V", "9.8"), ("l", "npm", "p", "2", "V", ""),
                                                      ("l", "npm", "p", "1", "W", "5.0"), tree="base")), reader({}))
    assert list(counts.values()) == [["critical", None], ["medium"]] and json.loads(json.dumps(counts)) == counts, counts


def test_a_base_result_that_is_not_whole_fails():
    """It comes back from a cache. A count nobody checked could make every copy of a finding a known one."""
    files = {"a.py": b"token = one\n"}
    runs = {"secrets": scan.Run(3, leaks(*[("r", "a.py", 1)] * 3)), "secrets-range": scan.Run(0, b"[]"),
            "deps": scan.Run(128, None), "sast": scan.Run(0, semgrep())}
    (key,) = scan.base_counts("secrets", scan.Run(3, leaks(("r", "a.py", 1), tree="base")), reader(files))
    empty = {kind: {} for kind in scan.KINDS}
    _, problems, diffs = scan.judge(BLOCK_ALL, {**empty, "secrets": {key: [None]}}, runs, reader(files), NO_PATCH)
    assert not problems and (len(diffs["secrets"].known), len(diffs["secrets"].new)) == (1, 2), (problems, diffs)
    for bad in (None, [], [key] * 3, "x", *({key: count} for count in (
            3, True, math.inf, 1e9, "555", None, {}, [], [1], [True], [["high"]], {"high": 3}))):
        verdict, problems, _ = scan.judge(BLOCK_ALL, {**empty, "secrets": bad}, runs, reader(files), NO_PATCH)
        assert verdict == "FAIL" and "base" in problems[0], (bad, problems)
    for base, given in [(None, runs), ([], runs), (empty, None), (empty, [])]:
        verdict, problems, _ = scan.judge(BLOCK_ALL, base, given, reader(files), NO_PATCH)
        assert verdict == "FAIL" and len(problems) == 3, (base, problems)


def test_a_file_level_finding_is_the_whole_file():
    """A gitleaks rule on the path alone reports line 0: a replaced key file is a new finding."""
    base = {"secrets": (3, leaks(("p12", "id.p12", 0), tree="base"))}
    for content, verdict in [(b"\x00same\nfile", "PASS"), (b"\x00other\nfile", "FAIL")]:
        got = judged(base_files={"id.p12": b"\x00same\nfile"}, files={"id.p12": content}, base=base,
                     secrets=(3, leaks(("p12", "id.p12", 0))))
        assert got[0] == verdict and not got[1], (content, got)


def test_a_finding_the_engine_cannot_read_fails():
    files = {"a.py": b"one\n"}
    for path, line in [("gone.py", 1), ("a.py", 3), ("a.py", -1)]:
        for name, report, code in [("secrets", leaks(("r", path, line)), 3), ("sast", semgrep(("r", path, line, "INFO")), 0)]:
            verdict, problems, _ = judged({**BLOCK_ALL, name: "report"}, files=files, **{name: (code, report)})
            assert verdict == "FAIL" and problems, (name, path, line)
    got = judged(files={"a.py": b"one\ntwo"}, secrets=(3, leaks(("r", "a.py", 2))))
    assert not got[1] and [f.line for f in got[2]["secrets"].new] == [2], "a last line may have no newline"
    # refused by its name: a reader that joins it to a folder would find a file
    for path in ("../a.py", "x/../a.py", "/etc/passwd", "./a.py", "x/./a.py", "x//a.py", "a.py/", "a.py/.", "..", ".", ""):
        for name, report, code in [("secrets", leaks(("r", path, 1)), 3), ("sast", semgrep(("r", path, 1, "INFO")), 0),
                                   ("deps", osv((path, "npm", "p", "1", "V", "9.8")), 1)]:
            verdict, problems, _ = judged({**BLOCK_ALL, name: "report"}, files={path: b"one\n"}, **{name: (code, report)})
            assert verdict == "FAIL" and "outside" in problems[0], (name, path, problems)
    # a path in the other tree, or in none
    for tree in ("base", "candidate-2", "candidate/.."):
        assert judged(files=files, secrets=(3, leaks(("r", "a.py", 1), tree=tree)))[1], tree
    assert judged(files=files, secrets=(3, leaks(("r", "a.py", 1), tree=None)))[1]
    assert judged(files=files, secrets=(3, leaks(("r", "a.py", 1)).replace(b"/work/candidate/", b"")))[1], "a relative path"
    assert judged(deps=(1, osv(("../x.lock", "npm", "p", "1", "V", "9.8"))))[1]


def test_a_windows_path_is_outside_the_tree():
    """There a backslash separates folders and a colon names a drive or a stream; elsewhere both are letters."""
    system = proc.WINDOWS
    try:
        for path in ("..\\..\\outside.txt", "x\\a.py", "C:/a.py", "C:\\a.py", "\\\\?\\C:\\a.py", "a.py::$DATA"):
            for windows in (True, False):
                proc.WINDOWS = windows
                verdict, problems, _ = judged(files={path: b"x\n"}, secrets=(3, leaks(("r", path, 1))))
                assert verdict == "FAIL" and ["outside" in p for p in problems] == [True] * windows, (path, windows, problems)
    finally:
        proc.WINDOWS = system


def test_a_line_ends_at_a_newline_and_nowhere_else():
    """Split at a lone carriage return too, the engine would read another line than the one the finding is on."""
    for before in (b"a\rb", b"a\x0cb", b"a\x0bb", "a\u2028b".encode()):
        got = judged(base_files={"a.py": before + b"\ntoken = one\n"}, files={"a.py": before + b"\ntoken = two\n"},
                     base={"secrets": (3, leaks(("key", "a.py", 2), tree="base"))}, secrets=(3, leaks(("key", "a.py", 2))))
        assert got[0] == "FAIL" and not got[1] and len(got[2]["secrets"].new) == 1, (before, got)


def test_the_order_and_size_of_a_report_do_not_multiply_the_work():
    """The branch can shape a report, and the scans share the gate's budget."""
    read = Counter()

    def reads(path):
        read[path] += 1
        return b"x = 1\n" * 50
    hits = [("r", f"{name}.py", line) for line in range(1, 51) for name in "ab"]
    runs = {"secrets": scan.Run(3, leaks(*hits)), "secrets-range": scan.Run(0, b"[]"), "deps": scan.Run(128, None),
            "sast": scan.Run(0, semgrep(*((*hit, "ERROR") for hit in hits)))}
    _, problems, diffs = scan.judge(BLOCK_ALL, {kind: {} for kind in scan.KINDS}, runs, reads, NO_PATCH)
    assert not problems and [len(diffs[kind].new) for kind in ("secrets", "sast")] == [100, 100], problems
    assert read == {"a.py": 2, "b.py": 2}, f"once for each kind, not once for each finding: {read}"

    size, count = 100_000, 2000
    spent = time.process_time()  # not the clock on the wall: a busy machine is not a slow parser
    patch = HEAD + b"@@ -1,%d +1,%d @@\n" % (size, size) + b" x\n" * size
    assert ranged(*[("key", "range.patch", 7, size)] * count, patch=patch)[0] == "PASS", "every row is context"
    line = b"+" + b"x y " * 50_000 + b"\n"
    got = ranged(*[("key", "range.patch", 7)] * count, patch=HEAD + b"@@ -0,0 +1 @@\n" + line, files={"a": line[1:]},
                 secrets=(3, leaks(*[("key", "a", 1)] * count)))
    assert got[0] == "FAIL" and not got[1], got[1]
    assert time.process_time() - spent < 10, "the work grew with findings times rows"


def test_a_path_the_system_refuses_fails_and_does_not_crash():
    with tempfile.TemporaryDirectory(prefix="scan-") as d:
        def read(path):
            with open(os.path.join(d, path), "rb") as f:
                return f.read()
        runs = {"secrets-range": scan.Run(0, b"[]"), "deps": scan.Run(128, None), "sast": scan.Run(0, semgrep())}
        for path in ("a\0b", "a\ud800b", "gone.py"):
            runs["secrets"] = scan.Run(3, leaks(("r", path, 1)))
            verdict, problems, _ = scan.judge(BLOCK_ALL, {kind: {} for kind in scan.KINDS}, runs, read, NO_PATCH)
            assert verdict == "FAIL" and "cannot read the file" in problems[0], (path, problems)
    for kind, report in [("secrets", (3, leaks(("r", "a.py", 1)))), ("sast", (0, semgrep(("r", "a.py", 1, "INFO"))))]:
        _, problems, _ = judged(files={"a.py": "one\n"}, **{kind: report})
        assert "cannot read the file" in problems[0], "a reader that gives text and not bytes"


def test_a_missing_base_or_scan_fails():
    files = {"a.py": b"one\n"}
    runs = {"secrets": scan.Run(0, b"[]"), "secrets-range": scan.Run(0, b"[]"), "deps": scan.Run(128, b""),
            "sast": scan.Run(0, semgrep())}
    base = {kind: {} for kind in scan.KINDS}
    assert scan.judge(BLOCK_ALL, base, runs, reader(files), NO_PATCH)[0] == "PASS"
    for name in runs:
        left = {k: r for k, r in runs.items() if k != name}
        assert scan.judge(BLOCK_ALL, base, left, reader(files), NO_PATCH)[0] == "FAIL", name
    for kind in scan.KINDS:
        left = {k: c for k, c in base.items() if k != kind}
        verdict, problems, _ = scan.judge(BLOCK_ALL, left, runs, reader(files), NO_PATCH)
        assert verdict == "FAIL" and "base" in problems[0], (kind, problems)
    assert scan.judge(BLOCK_ALL, base, runs, reader(files), None)[0] == "FAIL", "no range.patch"
    for run in (scan.Run(0, "[]"), scan.Run(0, [])):  # read as text, or parsed already
        assert "no report" in scan.judge(BLOCK_ALL, base, {**runs, "secrets": run}, reader(files), NO_PATCH)[1][0], run
    for run in ((0, b"[]"), "clean", 0):
        assert "did not run" in scan.judge(BLOCK_ALL, base, {**runs, "secrets": run}, reader(files), NO_PATCH)[1][0], run


# the range patch

PATCH = b"""commit 1111111111111111111111111111111111111111

diff --git a/a.py b/a.py
index 1..2 100644
--- a/a.py
+++ b/a.py
@@ -1,3 +1,2 @@
 keep
-token = one
 end
commit 2222222222222222222222222222222222222222

diff --git a/a.py b/a.py
index 2..3 100644
--- a/a.py
+++ b/a.py
@@ -10,2 +10,4 @@ def f():
 keep
+token = one
+++ b/not-a-header
 end
"""
ROW = {text: n for n, text in enumerate(PATCH.decode().split("\n"), 1)}
HEAD = b"commit 3\n\ndiff --git a/a b/a\n--- a/a\n+++ b/a\n"  # a patch of the file "a", up to its first hunk


def ranged(*found, patch=PATCH, **more):
    return judged(patch=patch, secrets_range=(3, leaks(*found, tree=None)), **more)


def test_a_secret_added_and_removed_inside_the_range_is_new():
    verdict, problems, diffs = ranged(("key", "range.patch", ROW["+token = one"]))
    assert verdict == "FAIL" and not problems, problems
    (found,) = diffs["secrets"].new
    assert (found.kind, found.rule, found.path, found.line) == ("secrets", "key", "a.py", 11), "where the builder finds it"
    assert diffs["secrets"].blocking == [found]
    assert judged({**BLOCK_ALL, "secrets": "report"}, patch=PATCH,
                  secrets_range=(3, leaks(("key", "range.patch", ROW["+token = one"]), tree=None)))[0] == "PASS"


def test_the_one_line_of_a_new_file_is_added():
    """git leaves a count of 1 out: "+1" is one row."""
    patch = (b"commit 3\n\ndiff --git a/k b/k\nnew file mode 100644\nindex 0..1\n--- /dev/null\n+++ b/k\n"
             b"@@ -0,0 +1 @@\n+token = one\n")
    verdict, problems, diffs = ranged(("key", "range.patch", 9), patch=patch)
    assert verdict == "FAIL" and not problems and [(f.path, f.line) for f in diffs["secrets"].new] == [("k", 1)], problems


def test_a_range_finding_that_adds_nothing_is_not_new():
    for row in ("-token = one", " keep", "+++ b/a.py", "@@ -1,3 +1,2 @@", "commit " + "1" * 40, ""):  # "": after the last
        verdict, problems, diffs = ranged(("key", "range.patch", ROW[row]))
        assert verdict == "PASS" and not problems and diffs["secrets"].new == [], (row, problems, diffs)


def test_an_added_line_that_looks_like_a_header_is_added():
    (found,) = ranged(("key", "range.patch", ROW["+++ b/not-a-header"]))[2]["secrets"].new
    assert (found.path, found.line) == ("a.py", 12)


def test_a_range_finding_over_several_lines_is_new_when_it_adds_any():
    """A key whose first line was already there: only its body is new."""
    start = ROW["+token = one"] - 1
    (found,) = ranged(("pem", "range.patch", start, start + 3))[2]["secrets"].new
    assert (found.path, found.line) == ("a.py", 11), found


def test_a_new_secret_still_in_the_tree_is_listed_once():
    line = b"token = one\n"
    verdict, _, diffs = ranged(("key", "range.patch", ROW["+token = one"]), files={"a.py": b"\n" * 6 + line},
                               secrets=(3, leaks(("key", "a.py", 7))))
    assert verdict == "FAIL" and [(f.path, f.line) for f in diffs["secrets"].new] == [("a.py", 7)], diffs


def test_a_secret_the_base_has_is_new_when_the_range_adds_it_again():
    files = {"a.py": b"token = one\n"}
    verdict, _, diffs = ranged(("key", "range.patch", ROW["+token = one"]), files=files, base_files=files,
                               base={"secrets": (3, leaks(("key", "a.py", 1), tree="base"))}, secrets=(3, leaks(("key", "a.py", 1))))
    assert verdict == "FAIL" and len(diffs["secrets"].known) == 1 and len(diffs["secrets"].new) == 1, diffs


def test_a_range_report_or_patch_that_does_not_fit_fails():
    total = PATCH.count(b"\n") + 1
    for found in [("key", "range.patch", 0), ("key", "range.patch", total + 1), ("key", "range.patch", 5, 4),
                  ("key", "range.patch", 5, total + 1), ("key", "candidate/a.py", 1)]:
        verdict, problems, _ = ranged(found)
        assert verdict == "FAIL" and problems, found
    for patch in (HEAD + b"@@ -1 +1,3 @@\n x\n+y\n", HEAD + b"@@ -1 +1,3 @@\n x\n+y", HEAD + b"@@ -1,2 +1 @@\n+x\n+y\n-z\n",
                  HEAD + b"@@ -1 +1 @@\nx\n", HEAD + b"@@ -1,2 +1 @@\n+x\n-y\n",
                  b"commit 3\n\ndiff --cc a\n--- a/a\n+++ b/a\n@@@ -1,1 -1,1 +1,2 @@@\n  x\n++y\n"):
        verdict, problems, _ = ranged(("key", "range.patch", 1), patch=patch)
        assert verdict == "FAIL" and "range.patch" in problems[0], (patch, problems)


def test_a_patch_that_is_not_a_git_log_is_not_a_clean_one():
    """With nothing found in it, too: gitleaks and this file would both have read something else than the range."""
    sha, hunk = b"1" * 40, b"@@ -0,0 +1 @@\n+token = one\n"
    top, diff, old, new = HEAD.split(b"\n", 2)[0] + b"\n\n", *(row + b"\n" for row in HEAD.split(b"\n")[2:5])
    for good in (b"", PATCH, HEAD + hunk, HEAD.replace(b"+++ b/a", b'+++ "b/\\303\\251 \\"\\t"') + hunk,
                 HEAD.replace(b"+++ b/a", b"+++ b/\xff") + hunk,  # core.quotePath=false, a name that is not UTF-8
                 HEAD + hunk + b"\\ No newline at end of file\n"):
        assert judged(patch=good)[0] == "PASS", good
    for patch in (b"not a patch\n+token = one\n", hunk, HEAD + hunk + b"+token = two\n",
                  # a header with a row missing, twice or out of its place
                  *(top + b"".join(rows) + hunk for rows in ([diff, new], [diff, old], [diff, new, old], [diff, old, old, new],
                                                             [diff, old, new, new], [diff, old, new, b"index 1..2\n"])),
                  HEAD + hunk + old + new + hunk,
                  # git diff: what one commit adds and the next removes is not in it
                  diff + old + new + hunk,
                  # git log -p, as it writes a commit: nothing of a merge, and no sign that something is left out
                  *(b"commit " + sha + b"\n" + rows + b"\n" + HEAD + hunk for rows in (
                      b"Merge: 1 2\n", b"Author: A <a@example.test>\n", b"Date:   Thu Jan 1 00:00:00 1970 +0000\n",
                      b"\n    subject\n", b"\nNotes:\n    a note\n")),
                  # other settings of git: colours, another format of the commit, no prefixes, a submodule in words
                  PATCH.replace(b"commit ", b"\x1b[33mcommit "), b"\x1b[1m" + HEAD + hunk, sha + b" subject\n" + HEAD + hunk,
                  HEAD.replace(b"a/a b/a", b"a a").replace(b" a/a", b" a").replace(b" b/a", b" a") + hunk, top + b"Submodule s 1..2:\n",
                  # content that is not there: a file called binary, a merge of three branches
                  top + diff + b"index 1..2 100644\nBinary files a/a and b/a differ\n",
                  top + diff + b"index 1..2 100644\nGIT binary patch\n",
                  top + b"diff: warning: Skipping remerge-diff for octopus merges.\n",
                  # cut short, inside a row and between two
                  HEAD + hunk[:-4], HEAD + hunk + b"diff --git a/b", HEAD + b"@@ -1,2 +1,2 @@\n keep\n",
                  HEAD, HEAD.removesuffix(new), HEAD + hunk + diff + old, HEAD + hunk + diff + old + new, HEAD + HEAD + hunk,
                  *(HEAD + hunk + row + hunk for row in (b"diff --git a/b b/b\n", b"commit 4\n\n", b"\n")),
                  (HEAD + hunk).replace(b"\n", b"\r\n"),
                  # numbers and paths git does not write
                  HEAD + b"@@ -1 +1," + b"9" * 5000 + b" @@\n+x\n", HEAD + b"@@ -" + b"9" * 5000 + b" +1 @@\n+x\n",
                  *(HEAD.replace(b"+++ b/a", f'+++ "b/{name}'.encode()) + hunk
                    for name in ('\\389"', '\\²²²"', '\\٣٣٣"', '\\777"', '\\x"', '\\"', 'a', 'a"b"'))):
        for run in ((0, b"[]"), (3, leaks(("key", "range.patch", 1), tree=None))):
            verdict, problems, _ = judged(patch=patch, secrets_range=run)
            assert verdict == "FAIL" and "range.patch" in problems[0] and "token" not in problems[0], (patch[:200], problems)


@contextlib.contextmanager
def history(message, *commits):
    """A repository with these commits, each (branch, the branches it comes from, {path: bytes, (mode, bytes), or None to
    delete it}) on top of the first of those. Gives its folder, git(*args) and patch(commits, *options): the range.patch
    of a range, with more options of git if given."""
    stream = b""
    for branch, parents, files in commits:
        stream += b"commit refs/heads/%s\ncommitter t <t@example.test> 0 +0000\ndata %d\n%s\n" % (branch, len(message), message)
        for word, parent in zip([b"from", *[b"merge"] * len(parents)], parents):
            stream += b"%s refs/heads/%s\n" % (word, parent)
        for path, data in files.items():
            mode, data = data if isinstance(data, tuple) else (b"644", data)
            stream += b"D %s\n" % path.encode() if data is None else (
                b"M %s inline %s\ndata %d\n%s\n" % (mode, path.encode(), len(data), data))
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, LC_ALL="C")  # its texts are translated
    with tempfile.TemporaryDirectory(prefix="scan-") as repo:
        def git(*args, **more):
            done = subprocess.run(["git", "-C", repo, *args], env=env, capture_output=True, timeout=120, **more)
            assert done.returncode == 0, (args, done.stderr)
            return done.stdout
        git("init", "-q")
        git("fast-import", "--quiet", input=stream)
        yield Path(repo), git, lambda commits, *options: git(*options, *scan.LOG, commits)


def test_the_added_lines_of_a_real_git_log():
    first, second = {"a b.py": b"one\n\ntwo\nthree", "gone.py": b"x\n"}, {
        "a b.py": b"zero\none\n\ntwo\r\nthree\nfour\x0c\nlast", "déà.py": b"++ x\n-- y\n@@ -1 +1 @@\n", "gone.py": None}
    with history(b"subject\n\n+++ b/x\n@@ -1 +1,9 @@\n+body", (b"one", [], first), (b"two", [b"one"], second),
                 (b"three", [b"two"], {"a b.py": None, "déà.py": None})) as (_, _, patch):
        # true: an empty context line has no leading space
        patches = [patch("one..three", "-c", f"diff.suppressBlankEmpty={value}") for value in ("false", "true")]
        coloured = patch("one..three", "-c", "color.ui=always")
    assert "range.patch" in refused(scan.added_lines, coloured)
    assert patches[0] != patches[1]
    for patch in patches:
        rows, added, got = patch.split(b"\n"), scan.added_lines(patch), {}
        assert all(rows[n - 1] == b"+" + text for n, (_, _, text) in added.items()), added
        for path, line, text in added.values():
            got.setdefault(path, {})[line] = text
        assert got == {"a b.py": {1: b"zero", 4: b"two\r", 5: b"three", 6: b"four\x0c", 7: b"last"},
                       "déà.py": {1: b"++ x", 2: b"-- y", 3: b"@@ -1 +1 @@"}}, got


def test_a_first_commit_merged_in_is_in_the_range_patch_whatever_the_clone_says():
    with history(b"subject", (b"base", [], {"a": b"one\n"}), (b"root", [], {"k": b"token = root\n"}),
                 (b"tip", [b"base", b"root"], {})) as (_, _, patch):
        for shown in ("true", "false"):
            added = scan.added_lines(patch("base..tip", "-c", f"log.showRoot={shown}")).values()
            assert ("k", 1, b"token = root") in added, (shown, added)


def test_a_branch_cannot_hide_an_added_line_from_the_range_patch():
    """What git log leaves out by itself, each added in one commit and gone in the next: a file .gitattributes calls
    binary, and what a merge commit changed that is in neither branch."""
    with history(b"subject", (b"old", [], {"a": b"one\n"}), (b"base", [b"old"], {"c": b"token = in the base\n"}),
                 (b"side", [b"old"], {"b": b"side\n"}), (b"work", [b"old"], {"notes": b"token = notes\n"}),
                 (b"three", [b"work", b"side", b"base"], {"b": b"side\n", "c": b"token = in the base\n"}),
                 (b"merge", [b"work", b"side"], {"b": b"side\n", "a": b"one\ntoken = merge\n", "notes": None}),
                 (b"sync", [b"merge", b"base"], {"c": b"token = in the base\n"}),  # its lines are not the branch's
                 (b"tip", [b"sync"], {"a": b"one\n"})) as (repo, git, patch):
        (repo / ".gitattributes").write_bytes(b"notes -diff\n")  # as the branch has it checked out
        found = {(path, text) for path, _, text in scan.added_lines(patch("base..tip")).values()}
        assert found == {("b", b"side"), ("notes", b"token = notes"), ("a", b"token = merge")}, found
        assert "range.patch" in refused(scan.added_lines, patch("base..three")), "git does not compare such a merge"
        # without LOG's options the secrets are not there, and the patch is refused and not read as clean
        for args in (("log", "-p", "--no-ext-diff", "--no-textconv"), ("diff", "-p")):
            plain = git(*args, "base..tip")
            assert b"+token = merge" not in plain and "range.patch" in refused(scan.added_lines, plain), (args, plain)


def test_a_conflict_a_rename_and_a_mode_are_read():
    """Every row git log writes above a hunk, or with none: a file that moved, an empty one, a merge done by hand."""
    body = b"".join(b"line %d\n" % n for n in range(9))
    old = {"a": b"1\n2\n3\n", "bin": b"\0\n", "moved": body, "edited": b"x" + body, "src": b"y" + body, "run": b"run\n"}
    left = {"a": b"1\nleft\n3\n", "bin": b"\0left\n", "empty": b"", "moved": None, "to": body}
    right = {"a": b"1\nright\n3\n", "bin": b"\0right\n", "edited": None, "by": b"x" + body + b"token = by\n"}
    merge = {**right, "a": b"1\ntoken = both\n3\n", "bin": b"\0token = bin\n"}
    tip = {"empty": None, "copy": b"y" + body, "src": b"y" + body + b"more\n", "run": (b"755", b"run\n")}
    with history(b"subject", (b"old", [], old), (b"left", [b"old"], left), (b"right", [b"old"], right),
                 (b"merge", [b"left", b"right"], merge), (b"tip", [b"merge"], tip)) as (_, _, patch):
        patch = patch("old..tip", "-c", "diff.renames=copies")
    for row in (b"remerge CONFLICT (content): Merge conflict in a", b"remerge warning: Cannot merge binary files: bin",
                b"similarity index 100%", b"rename from moved", b"rename to to", b"copy from src", b"copy to copy",
                b"new file mode 100644", b"deleted file mode 100644", b"old mode 100644", b"new mode 100755"):
        assert b"\n" + row in patch, (row, patch)
    found = {(path, text) for path, _, text in scan.added_lines(patch).values()}
    assert found == {("a", b"left"), ("a", b"right"), ("a", b"token = both"), ("bin", b"\0left"), ("bin", b"\0right"),
                     ("bin", b"\0token = bin"), ("by", b"token = by"), ("src", b"more")}, found


def test_a_secret_the_branch_only_takes_out_is_not_new():
    """The base has renamed the file, or changed the line, and the branch then merged the base: only an added line
    counts, whatever a removed one is."""
    old, fixed = b"a\ntoken = old\nb\nc\nd\ne\nf\n", b"a\ntoken = env()\nb\nc\nd\ne\nf\n"
    base = {"g.py": old, "h.py": b"h" + old.replace(b"old", b"new")}
    tip = {"g.py": fixed, "h.py": b"h" + fixed}
    with history(b"subject", (b"old", [], {"f.py": old, "h.py": b"h" + old}), (b"base", [b"old"], {"f.py": None, **base}),
                 (b"work", [b"old"], {"f.py": fixed, "h.py": tip["h.py"]}),
                 (b"sync", [b"work", b"base"], {"f.py": None, **tip})) as (_, _, patch):
        patch = patch("base..sync")
    rows = [n for n, row in enumerate(patch.split(b"\n"), 1) if row.startswith(b"-token = ")]
    assert len(rows) > 2, patch
    got = ranged(*(("key", "range.patch", n) for n in rows), patch=patch, base_files=base, files=tip,
                 base={"secrets": (3, leaks(("key", "g.py", 2), ("key", "h.py", 2), tree="base"))})
    assert got[0] == "PASS" and not got[1] and got[2]["secrets"].new == [], got


def test_what_else_the_clone_holds_does_not_change_the_patch():
    """A note on a commit, a ref that replaces one, and a driver that .gitattributes names for a file."""
    with history(b"subject", (b"old", [], {"a": b"one\n", "b": b"one\n"}), (b"add", [b"old"], {"a": b"one\ntoken = a\n"}),
                 (b"work", [b"add"], {"a": b"one\n", "b": b"one\ntoken = b\n"}),
                 (b"tip", [b"work"], {"b": b"one\n"})) as (repo, git, patch):
        before = patch("old..tip")
        assert [found[:2] for found in scan.added_lines(before).values()] == [("b", 2), ("a", 2)], before
        git("-c", "user.name=t", "-c", "user.email=t@example.test", "notes", "add", "-m", "a note\n+++ b/x", "tip")
        git("replace", "add", "old")
        (repo / ".gitattributes").write_bytes(b"b diff=hide\n")
        hide = ("-c", "diff.hide.textconv=echo", "-c", "diff.hide.command=echo")
        plain = git(*hide, "log", "-p", "old..tip")
        assert b"a note" in plain and b"+token" not in plain, "each of the three shows in a plain git log"
        assert patch("old..tip", *hide) == before
    assert "--no-ext-diff" in scan.LOG, "git log runs no such command unless told to; the design says it all the same"


# policy

def test_severity_against_the_policy_of_each_kind():
    def deps(policy, score):
        return judged({**BLOCK_ALL, "deps": policy}, deps=(1, osv(("l", "npm", "p", "1", "V", score))))

    def sast(policy, severity):
        return judged({**BLOCK_ALL, "sast": policy}, files={"a.py": b"x\n"}, sast=(0, semgrep(("r", "a.py", 1, severity))))
    high, critical, error = {"block_at": "high"}, {"block_at": "critical"}, {"block_at": "error"}
    for call, policy, severity, verdict in [
            (deps, high, "6.9", "PASS"), (deps, high, "7.0", "FAIL"), (deps, high, "10.0", "FAIL"),
            (deps, critical, "8.9", "PASS"), (deps, critical, "9.0", "FAIL"),
            (deps, "block", "0.1", "FAIL"), (deps, "report", "10.0", "PASS"),
            # no usable score (a malicious-package advisory has none): it blocks, it is not low
            *((deps, at, score, "FAIL") for at in (high, critical) for score in ("", None, "0.0", "-1", "nan", "HIGH", 5.0)),
            (sast, error, "INFO", "PASS"), (sast, error, "WARNING", "PASS"), (sast, error, "LOW", "PASS"),
            (sast, error, "MEDIUM", "PASS"), (sast, error, "ERROR", "FAIL"), (sast, error, "HIGH", "FAIL"),
            (sast, error, "CRITICAL", "FAIL"), (sast, error, "SOMETHING-NEW", "FAIL"),
            (sast, "block", "INFO", "FAIL"), (sast, "report", "ERROR", "PASS")]:
        got, problems, diffs = call(policy, severity)
        assert got == verdict and not problems, (call.__name__, policy, severity, problems)
        (diff,) = [d for d in diffs.values() if d.new]
        assert len(diff.new) == 1 and len(diff.blocking) == (verdict == "FAIL"), diff


def test_a_score_is_a_decimal_from_0_to_10():
    """float() takes more texts than that. None of them is a score osv-scanner writes, so its severity is unknown."""
    for scores, severity in [(("9.0", "9.8", "10", "10.0"), "critical"), (("7.0", "7", "8.9"), "high"),
                             (("4.0", "5", "6.99"), "medium"), (("0.1", "3.9"), "low"),
                             (("0", "0.0", "", None, 5, 5.0, True, "-1", "+5.0", "nan", "inf", "Infinity", "1e400", "1e0", " 5 ",
                               "5\n", "0_5", "3_0", "5.", ".5", "05.0", "0x9", "10.1", "11", "99.9", "\u0663", "\u0660.\u0665",
                               "\u0669.\u0668", "\uff15"), None)]:
        for score in scores:
            got = judged({**BLOCK_ALL, "deps": {"block_at": "critical"}}, deps=(1, osv(("l", "npm", "p", "1", "V", score))))
            assert not got[1] and [f.severity for f in got[2]["deps"].new] == [severity], (score, got)
            assert got[0] == ("FAIL" if severity in (None, "critical") else "PASS"), (score, got)


def test_one_blocking_finding_among_others_fails():
    """Wherever it is in the report."""
    low, bad = ("l", "npm", "p", "1", "V-1", "2.0"), ("l", "npm", "q", "1", "V-2", "9.8")
    for found in ([low, bad], [bad, low], [low, bad, (*low[:4], "V-3", "3.0")]):
        verdict, problems, diffs = judged({**BLOCK_ALL, "deps": {"block_at": "high"}}, deps=(1, osv(*found)))
        assert verdict == "FAIL" and not problems and len(diffs["deps"].new) == len(found), (found, problems)
        assert [f.rule for f in diffs["deps"].blocking] == ["V-2"], diffs
    files = {"a.py": b"one\ntwo\n"}
    for found in ([("r", "a.py", 1, "INFO"), ("s", "a.py", 2, "ERROR")], [("s", "a.py", 2, "ERROR"), ("r", "a.py", 1, "INFO")]):
        got = judged({**BLOCK_ALL, "sast": {"block_at": "error"}}, files=files, sast=(0, semgrep(*found)))
        assert got[0] == "FAIL" and [f.rule for f in got[2]["sast"].blocking] == ["s"], got


def test_every_id_of_a_group_has_its_severity():
    report = json.loads(osv(("l", "npm", "p", "1", "G-1", "5.0")))
    package = report["results"][0]["packages"][0]
    package["vulnerabilities"].append({"id": "P-1"})
    for score, severity, verdict in [("5.0", "medium", "PASS"), ("7.5", "high", "FAIL")]:
        package["groups"] = [{"ids": ["G-1", "P-1"], "max_severity": score}]
        got = judged({**BLOCK_ALL, "deps": {"block_at": "high"}}, deps=(1, json.dumps(report).encode()))
        assert got[0] == verdict and [f.severity for f in got[2]["deps"].new] == [severity] * 2, got


def test_the_order_of_a_deps_report_does_not_change_the_verdict():
    """An id in two groups has the worse of their severities, and none is the worst."""
    report = json.loads(osv(("l", "npm", "p", "1", "V", "9.8")))
    for scores, severity, verdict in [(("9.8", "1.0"), "critical", "FAIL"), (("5.0", "3.9"), "medium", "PASS"),
                                      (("9.8", None), None, "FAIL"), (("1.0", ""), None, "FAIL")]:
        for order in (scores, scores[::-1]):
            report["results"][0]["packages"][0]["groups"] = [{"ids": ["V"], "max_severity": score} for score in order]
            got = judged({**BLOCK_ALL, "deps": {"block_at": "high"}}, deps=(1, json.dumps(report).encode()))
            assert got[0] == verdict and [f.severity for f in got[2]["deps"].new] == [severity], (order, got)
    # one copy in the base and two now, with two severities: the worse one is the new one
    base = {"deps": (1, osv(("l", "npm", "p", "1", "V", "1.0"), tree="base"))}
    now = [("l", "npm", "p", "1", "V", "1.0"), ("l", "npm", "p", "2", "V", "9.8")]
    for order in (now, now[::-1]):
        got = judged({**BLOCK_ALL, "deps": {"block_at": "high"}}, base=base, deps=(1, osv(*order)))
        assert got[0] == "FAIL" and [f.severity for f in got[2]["deps"].new] == ["critical"], (order, got)


def test_a_vulnerability_no_group_scores_blocks():
    report = json.loads(osv(("l", "npm", "p", "1", "V", "1.0")))
    package = report["results"][0]["packages"][0]
    for groups in ([], [{"ids": ["OTHER"], "max_severity": "1.0"}], [{"ids": ["V"]}]):
        package["groups"] = groups
        got = judged({**BLOCK_ALL, "deps": {"block_at": "critical"}}, deps=(1, json.dumps(report).encode()))
        assert got[0] == "FAIL" and not got[1] and got[2]["deps"].new[0].severity is None, (groups, got)
    package["groups"] = [{"ids": [["V"], {"V": 1}, None, 1], "max_severity": "1.0"}]  # none of these is the id "V"
    got = judged({**BLOCK_ALL, "deps": {"block_at": "critical"}}, deps=(1, json.dumps(report).encode()))
    assert got[0] == "FAIL" and not got[1] and got[2]["deps"].new[0].severity is None, got
    del package["groups"], package["vulnerabilities"]  # osv-scanner leaves an empty list out
    assert judged(deps=(0, json.dumps(report).encode()))[0] == "PASS"


def test_a_semgrep_error_entry_fails_and_a_warning_does_not():
    for errors, verdict in [([], "PASS"), (["warn", "info"], "PASS"), (["warn", "error"], "FAIL"), (["ERROR"], "FAIL"),
                            (["fatal"], "FAIL")]:
        got = judged(sast=(0, semgrep(errors=errors)))
        assert got[0] == verdict and bool(got[1]) == (verdict == "FAIL"), (errors, got)


def test_a_kind_that_is_off_is_not_read():
    verdict, problems, diffs = judged({**BLOCK_ALL, "deps": "off", "sast": "off"}, deps=(127, None), sast=(2, None))
    assert verdict == "PASS" and not problems and set(diffs) == {"secrets"}, (problems, diffs)


def test_a_policy_the_design_does_not_name_fails():
    """Also with nothing found: a typo must not read as a clean scan."""
    for kind, policy in [("secrets", {"block_at": "high"}), ("deps", {"block_at": "error"}), ("deps", {"block_at": "low"}),
                         ("sast", {"block_at": "high"}), ("deps", {"block_at": ["high"]}), ("deps", {"block_at": "high", "x": 1}),
                         *((kind, policy) for kind in scan.KINDS for policy in (None, True, False, "", "Block", {}, []))]:
        verdict, problems, _ = judged({**BLOCK_ALL, kind: policy})
        assert verdict == "FAIL" and "policy" in problems[0], (kind, policy, problems)
    for policies in ({}, {"secrets": "block", "deps": "block"}, {**BLOCK_ALL, "db_max_age_days": 7}, None, "block"):
        verdict, problems, _ = scan.judge(policies, {}, {}, reader({}), NO_PATCH)
        assert verdict == "FAIL" and "policy" in problems[0], policies


def test_one_unreadable_kind_does_not_hide_the_others():
    verdict, problems, diffs = judged(files={"a.py": b"x\n"}, secrets=(1, None), sast=(0, semgrep(("r", "a.py", 1, "ERROR"))))
    assert verdict == "FAIL" and len(problems) == 1 and len(diffs["sast"].blocking) == 1, (problems, diffs)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
