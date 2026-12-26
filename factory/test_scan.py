"""Scan results, parsed and compared with the base (RM-011, slice 6a of reference/design/rm090-assurance.md): the
exit-code table per tool, strict JSON, fingerprints, the multiset difference, the range patch and the policy per kind.
The gitleaks, osv-scanner and semgrep reports are canned: no scanner, model or network is needed.

Run from anywhere: python factory/test_scan.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import scan  # noqa: E402
from testgit import run_git  # noqa: E402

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
            assert sum(scan.base_counts(kind, run, reader(files)).values()) == want, (kind, code)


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


def test_a_duplicated_vulnerable_line_is_new():
    base_files, files = {"a.py": b"eval(x)\n"}, {"a.py": b"eval(x)\npass\neval(x)\n"}
    base = {"sast": (0, semgrep(("eval", "a.py", 1, "ERROR"), tree="base"))}
    verdict, _, diffs = judged(base_files=base_files, files=files, base=base,
                               sast=(0, semgrep(("eval", "a.py", 1, "ERROR"), ("eval", "a.py", 3, "ERROR"))))
    assert verdict == "FAIL" and [f.line for f in diffs["sast"].new] == [3] and len(diffs["sast"].known) == 1, diffs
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
    assert list(counts.values()) == [2] and json.loads(json.dumps(counts)) == counts, counts
    assert "eval" not in json.dumps(counts) and "a.py" not in json.dumps(counts), "fingerprints only, never tool output"


def test_a_file_level_finding_is_the_whole_file():
    """A gitleaks rule on the path alone reports line 0: a replaced key file is a new finding."""
    base = {"secrets": (3, leaks(("p12", "id.p12", 0), tree="base"))}
    for content, verdict in [(b"\x00same\nfile", "PASS"), (b"\x00other\nfile", "FAIL")]:
        got = judged(base_files={"id.p12": b"\x00same\nfile"}, files={"id.p12": content}, base=base,
                     secrets=(3, leaks(("p12", "id.p12", 0))))
        assert got[0] == verdict and not got[1], (content, got)


def test_a_finding_the_engine_cannot_read_fails():
    files = {"a.py": b"one\n"}
    for path, line in [("gone.py", 1), ("a.py", 3), ("a.py", -1), ("../a.py", 1), ("x/../a.py", 1), ("/etc/passwd", 1),
                       ("./a.py", 1), ("", 1)]:
        for name, report, code in [("secrets", leaks(("r", path, line)), 3), ("sast", semgrep(("r", path, line, "INFO")), 0)]:
            verdict, problems, _ = judged({**BLOCK_ALL, name: "report"}, files=files, **{name: (code, report)})
            assert verdict == "FAIL" and problems, (name, path, line)
    # a path in the other tree, or in none
    for tree in ("base", "candidate-2", "candidate/.."):
        assert judged(files=files, secrets=(3, leaks(("r", "a.py", 1), tree=tree)))[1], tree
    assert judged(files=files, secrets=(3, leaks(("r", "a.py", 1), tree=None)))[1]
    assert judged(files=files, secrets=(3, leaks(("r", "a.py", 1)).replace(b"/work/candidate/", b"")))[1], "a relative path"
    assert judged(deps=(1, osv(("../x.lock", "npm", "p", "1", "V", "9.8"))))[1]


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


# the range patch

PATCH = b"""commit 1111111111111111111111111111111111111111
Author: A <a@example.test>
Date:   Thu Jan 1 00:00:00 1970 +0000

    remove it again
    +++ b/fake.py
    @@ -1 +1,9 @@

diff --git a/a.py b/a.py
index 1..2 100644
--- a/a.py
+++ b/a.py
@@ -1,3 +1,2 @@
 keep
-token = one
 end

commit 2222222222222222222222222222222222222222
Author: A <a@example.test>
Date:   Thu Jan 1 00:00:00 1970 +0000

    add it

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


def test_a_range_finding_that_adds_nothing_is_not_new():
    for row in ("-token = one", " keep", "    +++ b/fake.py", "+++ b/a.py", "    add it", "commit " + "1" * 40):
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
    head = b"diff --git a/a b/a\n--- a/a\n+++ b/a\n"
    for patch in (head + b"@@ -1 +1,3 @@\n x\n+y\n", head + b"@@ -1 +1,3 @@\n x\n+y", head + b"@@ -1,2 +1 @@\n+x\n+y\n-z\n",
                  head + b"@@ -1 +1 @@\nx\n",
                  b"diff --cc a\n--- a/a\n+++ b/a\n@@@ -1,1 -1,1 +1,2 @@@\n  x\n++y\n"):
        verdict, problems, _ = ranged(("key", "range.patch", 1), patch=patch)
        assert verdict == "FAIL" and "range.patch" in problems[0], (patch, problems)


def test_the_added_lines_of_a_real_git_log():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    for who in ("AUTHOR", "COMMITTER"):
        env.update({f"GIT_{who}_NAME": "t", f"GIT_{who}_EMAIL": "t@example.test"})
    with tempfile.TemporaryDirectory(prefix="scan-") as d:
        repo, out = Path(d) / "repo", Path(d) / "range.patch"

        def git(*args):
            return run_git(["git", "-c", "core.autocrlf=false", "-C", repo, *args], env=env).stdout.strip()
        repo.mkdir()
        git("init", "-q")
        first, second = {"a b.py": b"one\n\ntwo\nthree", "gone.py": b"x\n"}, {
            "a b.py": b"zero\none\n\ntwo\r\nthree\nfour\x0c\nlast", "déà.py": b"++ x\n-- y\n@@ -1 +1 @@\n"}
        shas = []
        for files in (first, second, {}):
            for old in repo.glob("*.py"):
                old.unlink()
            for name, data in files.items():
                (repo / name).write_bytes(data)
            git("add", "-A")
            git("commit", "-q", "--allow-empty", "-m", "subject\n\n+++ b/x\n@@ -1 +1,9 @@\n+body")
            shas.append(git("rev-parse", "HEAD"))
        patches = []
        for suppress in ("false", "true"):  # true: an empty context line has no leading space
            git("-c", f"diff.suppressBlankEmpty={suppress}", "log", "-p", "--no-ext-diff", "--no-textconv",
                f"--output={out}", f"{shas[0]}..{shas[2]}")
            patches.append(out.read_bytes())
    assert patches[0] != patches[1]
    for patch in patches:
        rows, added, got = patch.split(b"\n"), scan.added_lines(patch), {}
        assert all(rows[n - 1] == b"+" + text for n, (_, _, text) in added.items()), added
        for path, line, text in added.values():
            got.setdefault(path, {})[line] = text
        assert got == {"a b.py": {1: b"zero", 4: b"two\r", 5: b"three", 6: b"four\x0c", 7: b"last"},
                       "déà.py": {1: b"++ x", 2: b"-- y", 3: b"@@ -1 +1 @@"}}, got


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


def test_a_vulnerability_no_group_scores_blocks():
    report = json.loads(osv(("l", "npm", "p", "1", "V", "1.0")))
    package = report["results"][0]["packages"][0]
    for groups in ([], [{"ids": ["OTHER"], "max_severity": "1.0"}], [{"ids": ["V"]}]):
        package["groups"] = groups
        got = judged({**BLOCK_ALL, "deps": {"block_at": "critical"}}, deps=(1, json.dumps(report).encode()))
        assert got[0] == "FAIL" and not got[1] and got[2]["deps"].new[0].severity is None, (groups, got)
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
