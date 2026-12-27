"""The mutation step (RM-090 slice 4b, design reference/design/rm090-assurance.md section 5.1): the baseline, one fresh
copy and one run per mutant, what each outcome counts as, the time budget, the verdicts and the two records. The
container run is a stand-in function, time is a stand-in clock, and the diff is read from one small real repository.

Run from anywhere: python factory/test_mutation_step.py
"""

import atexit
import functools
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import mutate  # noqa: E402
import mutation_step  # noqa: E402
import round_record  # noqa: E402

# commits do not change, so each git read runs once: starting git is most of this file's time on Windows
mutation_step._git = functools.cache(mutation_step._git)

BASE = {"app.py": "def big(n):\n    return n\n\n\ndef same(n):\n    return n\n", "old.py": "x = a == b\n", "README.md": "hi\n"}
CODE = "def big(n):\n    return n > 10 and n < 20 or n == 50\n\n\ndef same(n):\n    return n\n"  # five mutants
# name: what the branch's one commit does to BASE; None deletes a file, a (mode, text) sets its mode
BRANCHES = {
    "code": {"app.py": CODE, "README.md": "a == b\n", "tests/test_app.py": "assert 1 == 1\n"},
    "many": {"app.py": BASE["app.py"] + "x = n == 1\n" * 30},
    "two": {"app.py": CODE, "src/b.py": "z = a == b\n" * 10},
    "docs": {"README.md": "a == b\n", "tests/test_app.py": "assert 1 == 1\n"},
    "plain": {"app.py": "import os\n" + BASE["app.py"]},
    "deleted": {"old.py": None},
    "moved": {"old.py": None, "new.py": BASE["old.py"]},
    "edited": {"app.py": None, "lib.py": BASE["app.py"] + "y = n == 2\n"},
    "link": {"link.py": ("120000", "a == b")},
    "table": {"app.py": "x = '`|' == a  # \u2028 ``\r\n"},
    "huge": {"app.py": "x = a == b\n" + "#" * 1_100_000 + "\n"},
    "latin": {"app.py": b"x = '\xe9' == a\n"},
    "zero": {"app.py": b"x = '\0' == a\n" + BASE["app.py"].encode()},
    "new": {"src/new.py": "a = b\nx = a == b\ny = a == b"},
    "fixture": {"app.py": CODE, "tests/blob.py": "\n" * 3_000_000},
    "mode": {"app.py": ("100755", BASE["app.py"])},
    "hidden": {"old.py": None, "tests/old.py": BASE["old.py"]},
    "names": {b"caf\xe8.py": "a = 1\nb = 2\nx = a == b\n", b"caf\xe9.py": "y = 2\n"},  # neither is UTF-8
}
SHA = {}


def raw(text):
    return text if isinstance(text, bytes) else text.encode()


def repo():
    """A bare repository with a commit for each of BRANCHES on top of BASE, made once by one `git fast-import`."""
    if not SHA:
        d = Path(tempfile.mkdtemp(prefix="mutation-step-"))
        atexit.register(shutil.rmtree, d, ignore_errors=True)
        assert subprocess.run(["git", "init", "-q", "--bare", str(d)]).returncode == 0
        out = []

        def commit(mark, ref, files, parent=b""):
            out.append(b"commit refs/heads/%s\nmark :%d\ncommitter t <t@example.test> 1700000000 +0000\ndata 1\nx\n%s"
                       % (ref.encode(), mark, parent))
            for path, text in files.items():
                mode, text = text if isinstance(text, tuple) else ("100644", text)
                out.append(b"D %s\n" % raw(path) if text is None else b"M %s inline %s\ndata %d\n%s\n"
                           % (mode.encode(), raw(path), len(raw(text)), raw(text)))

        commit(1, "base", BASE)
        for i, (name, files) in enumerate(BRANCHES.items(), 2):
            commit(i, name, files, b"from :1\n")
        res = subprocess.run(["git", "-C", str(d), "fast-import", "--quiet", "--export-marks=marks"], input=b"".join(out),
                             capture_output=True)
        assert res.returncode == 0, res.stderr
        marks = dict(row.split() for row in (d / "marks").read_text().splitlines())
        SHA.update({name: marks[f":{i}"] for i, name in enumerate(["base", *BRANCHES], 1)}, repo=d)
    return SHA["repo"]


def files_of(branch):
    """The branch's tree as setup.sh would leave it: {path: text}, without links."""
    all_files = {**BASE, **BRANCHES[branch]}
    return {p: t for p, t in all_files.items() if t is not None and not isinstance(t, tuple)}


def git_reads(call):
    """(what call() gives, the bytes each git command printed)."""
    git, sizes = mutation_step._git, []

    def counted(*a, **kw):
        out = git(*a, **kw)
        sizes.append(len(out))
        return out
    mutation_step._git = counted
    try:
        return call(), sizes
    finally:
        mutation_step._git = git


class Result:
    pass


def with_env(call, **env):
    """What call() gives with `env` in the environment of this process, and no git read kept from before."""
    old = dict(os.environ)
    os.environ.update(env)
    mutation_step._git.cache_clear()
    try:
        return call()
    finally:
        os.environ.clear()
        os.environ.update(old)
        mutation_step._git.cache_clear()


def go(branch, run, pristine=None, minutes=60, merge=False, clock=None, commit=None, before=None, **block):
    """Run the step on `branch` with `run(tree, timeout)`. The result has the outcome, both records and what is left."""
    with tempfile.TemporaryDirectory(prefix="mutation-step-") as d:
        gate_dir, rounds = Path(d) / "gate", Path(d) / "round-1"
        rounds.mkdir()
        for path, text in (files_of(branch) if pristine is None else pristine).items():
            at = gate_dir / "pristine" / path
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_bytes(raw(text))
        if before:
            before(gate_dir, rounds)
        r, name = Result(), "merge-mutation" if merge else "mutation"
        r.runs = []

        def counted(tree, timeout):
            r.runs.append(timeout)
            return run(tree, timeout)

        r.git, r.error = repo(), None
        try:
            r.outcome = mutation_step.step(
                counted, r.git, SHA["base"], commit or SHA[branch], gate_dir, rounds,
                {"extensions": [".py"], **block}, minutes, **({"merge": True} if merge else {}),
                **({"clock": clock} if clock else {}))
        except Exception as e:  # noqa: BLE001 - the test reads it
            r.error = e
        md, data = rounds / f"{name}.md", rounds / f"{name}.json"
        r.md = md.read_text(encoding="utf-8") if md.exists() else None
        r.raw = data.read_bytes() if data.exists() else None
        r.json = json.loads(r.raw) if r.raw else None
        r.head = round_record.read_gate(md)
        r.left = sorted(p.name for p in gate_dir.iterdir()) if gate_dir.exists() else []
        r.pristine = {p.relative_to(gate_dir / "pristine").as_posix(): p.read_bytes()
                      for p in gate_dir.glob("pristine/**/*") if p.is_file() and not p.is_symlink()}
        assert "mutant" not in r.left, "gate/mutant is always deleted"
        return r


def hollow(tree, timeout):
    return True, 0


def real(tree, timeout):
    """A suite that checks big(): runs the copy's app.py."""
    space = {}
    exec((tree / "app.py").read_text(), space)  # noqa: S102 - this test's own five-line file
    return True, 0 if [n for n in (5, 10, 15, 20, 50) if space["big"](n)] == [15, 50] else 1


def baseline_then(*codes):
    """A run that passes the baseline and then ends in each of `codes`, the last one for good. (started, code) or a code."""
    left = [0, *codes]

    def run(tree, timeout):
        code = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(code, Exception):
            raise code
        return code if isinstance(code, tuple) else (True, code)
    return run


class Clock:
    """Time that moves only when told: `takes` seconds for each run, in turn, the last one for good."""

    def __init__(self, *takes):
        self.now, self.takes = 1000.0, list(takes)

    def __call__(self):
        return self.now

    def run(self, run):
        def timed(tree, timeout):
            self.now += self.takes.pop(0) if len(self.takes) > 1 else self.takes[0]
            return run(tree, timeout)
        return timed


def test_a_hollow_suite_fails_and_a_real_one_passes():
    r = go("code", hollow)
    assert r.outcome.verdict == "FAIL" and not r.outcome.passed and r.outcome.score == 0.0, r.outcome
    assert (r.head["MUTATION"], r.head["SCORE"], r.head["KILLED"], r.head["SURVIVED"]) == ("FAIL", "0.0", "0", "5"), r.md
    r = go("code", real)
    assert r.outcome == ("PASS", True, "", 1.0), r.outcome
    assert r.head == {"MUTATION": "PASS", "COMMIT": SHA["code"], "BASE": SHA["base"], "SCORE": "1.0", "KILLED": "5",
                      "SURVIVED": "0", "TIMEOUTS": "0", "MIN_SCORE": "0.6", "BASELINE_SECONDS": "0",
                      "MUTANTS_SHA256": hashlib.sha256(r.raw).hexdigest()}, r.md
    assert len(r.runs) == 6, "the baseline and one run for each mutant"


def test_the_json_record_has_every_mutant_and_its_result():
    r = go("code", real)
    want = mutate.select(mutate.mutants("app.py", CODE, [2], SHA["code"]), 20)
    assert r.json == {"version": 1, "commit": SHA["code"], "base": SHA["base"], "operators": list(mutate.OPERATORS),
                      "selected": [{**m._asdict(), "result": "killed"} for m in want], "skipped": 0}, r.json
    r = go("code", real, max_mutants=2)
    assert [m["id"] for m in r.json["selected"]] == [m.id for m in want[:2]] and r.json["skipped"] == 3
    assert "REDUCED_FROM" not in r.head and len(r.runs) == 3, "max_mutants is a choice, not a cut by the budget"


def test_the_selection_is_over_all_the_files():
    r = go("two", baseline_then(1), max_mutants=11)
    every = mutate.mutants("app.py", CODE, [2], SHA["two"]) + mutate.mutants("src/b.py", "z = a == b\n" * 10, range(1, 11), SHA["two"])
    assert [m["id"] for m in r.json["selected"]] == [m.id for m in mutate.select(every, 11)] and r.json["skipped"] == 4
    assert {m["path"] for m in r.json["selected"]} == {"app.py", "src/b.py"}


def test_the_baseline_must_pass():
    for code, words in ((1, "mutation.sh fails on the unmutated tree"), (124, "mutation.sh fails on the unmutated tree"),
                        (125, "docker error"), (127, "docker error"), ((False, 0), "launcher refused"),
                        (OSError("no launcher"), "could not start")):
        def run(tree, timeout):
            if isinstance(code, OSError):
                raise code
            return code if isinstance(code, tuple) else (True, code)
        r = go("code", run)
        assert r.outcome.verdict == "FAIL" and not r.outcome.passed and r.outcome.score is None, (code, r.outcome)
        assert words in r.head["REASON"] and "SCORE" not in r.head and len(r.runs) == 1, (code, r.md)
        assert r.json["selected"] == [] and r.json["skipped"] == 5, r.json


def test_what_each_exit_counts_as():
    for code in (1, 2, 123, 128, 137, 255):
        r = go("code", baseline_then(code))
        assert r.outcome.passed and r.head["KILLED"] == "5" and r.head["TIMEOUTS"] == "0", (code, r.md)
    r = go("code", baseline_then(0, 0, 124, 1))
    assert (r.head["SURVIVED"], r.head["KILLED"], r.head["TIMEOUTS"], r.head["SCORE"]) == ("2", "3", "1", "0.6"), r.md
    assert r.outcome.passed and "all timeouts" not in r.md.lower(), "0.6 is not below 0.6"
    assert not go("code", baseline_then(0, 0, 0, 1)).outcome.passed, "0.4 is"
    r = go("code", baseline_then(124))
    assert r.outcome.passed and r.head["TIMEOUTS"] == "5" and "all timeouts" in r.md.lower(), r.md


def test_a_run_that_did_not_happen_is_never_a_kill():
    for code, words in (((False, 1), "launcher refused a mutant run"), ((None, 1), "launcher refused"),
                        ((1, 1), "launcher refused"), (125, "docker error"), (126, "docker error"), (127, "docker error"),
                        ((True, None), "no exit code"), ((True, True), "no exit code"), (OSError("gone"), "could not start"),
                        (-9, "docker error"), (256, "docker error"), (2**31, "docker error")):  # no container ends so
        r = go("code", baseline_then(1, 1, code), min_score=0)
        assert r.outcome.verdict == "FAIL" and not r.outcome.passed, (code, r.outcome)
        assert words in r.head["REASON"] and "SCORE" not in r.head and "KILLED" not in r.head, (code, r.md)
        assert [m["result"] for m in r.json["selected"]] == ["killed", "killed", None, None, None], (code, r.json)
        assert len(r.runs) == 4, "it stops there"


def test_no_mutants_fails_unless_the_operator_said_report():
    r = go("plain", hollow)
    assert r.outcome.verdict == "NO_MUTANTS" and not r.outcome.passed and r.head["MUTATION"] == "NO_MUTANTS", r.md
    assert r.runs == [] and "SCORE" not in r.head
    r = go("plain", hollow, on_no_mutants="report")
    assert r.outcome.verdict == "NO_MUTANTS" and r.outcome.passed and r.outcome.score is None, r.outcome
    for branch in ("deleted", "moved", "hidden"):  # an eligible file was touched, and no line of it can be mutated
        assert go(branch, hollow).outcome[:2] == ("NO_MUTANTS", False), branch


def test_report_lets_only_no_mutants_through():
    for run, words in ((hollow, "below min_score"), (baseline_then(1, (False, 1)), "launcher refused"), (baseline_then(125), "docker"),
                       (lambda tree, timeout: (True, 1), "unmutated tree")):
        r = go("code", run, on_no_mutants="report")
        assert r.outcome.verdict == "FAIL" and r.outcome.passed is False and words in r.head["REASON"], (words, r.outcome)


def test_a_diff_with_no_eligible_file_is_not_applicable():
    r = go("docs", hollow)
    assert r.outcome[:2] == ("NOT_APPLICABLE", True) and r.head["MUTATION"] == "NOT_APPLICABLE" and r.runs == [], r.md
    assert go("code", hollow, exclude=["app.py"]).outcome.verdict == "NOT_APPLICABLE"
    assert go("docs", hollow, default_excludes=False).outcome.verdict == "FAIL", "tests/test_app.py counts then"


def test_only_changed_lines_of_a_renamed_file_are_mutated():
    r = go("edited", hollow)
    assert [(m["path"], m["line"], m["after"]) for m in r.json["selected"]] == [("lib.py", 7, "y = n != 2")], r.json


def test_the_time_limit_comes_from_the_baseline():
    clock = Clock(50, 1)
    r = go("code", clock.run(real), clock=clock)
    assert r.runs == [3600] + [150] * 5 and r.head["BASELINE_SECONDS"] == "50", r.runs
    clock = Clock(0.2)
    assert go("code", clock.run(real), clock=clock).runs[1:] == [10] * 5, "never under 10 seconds: a slow start is no kill"
    clock = Clock(50, 1)
    assert go("code", clock.run(real), clock=clock, timeout_seconds=100).runs == [100] * 6, "the baseline must fit it too"


def test_the_budget_cuts_the_selection():
    clock = Clock(100, 10)  # 300 s each: twelve fit in an hour, one of them the baseline
    r = go("many", clock.run(baseline_then(1)), clock=clock)
    assert r.outcome.passed and r.head["REDUCED_FROM"] == "20" and r.head["KILLED"] == "11", r.md
    assert len(r.json["selected"]) == 11 and r.json["skipped"] == 19, r.json["skipped"]
    clock = Clock(250, 10)  # 750 s each: three fit after the baseline
    r = go("many", clock.run(baseline_then(1)), clock=clock)
    assert r.outcome.verdict == "FAIL" and "too slow for the budget" in r.head["REASON"] and len(r.runs) == 1, r.md
    assert r.head["REDUCED_FROM"] == "20"
    clock = Clock(250, 10)
    assert go("many", clock.run(baseline_then(1)), clock=clock, max_mutants=3).outcome.passed, "all three asked for fit"


def test_five_that_fit_are_enough():
    clock = Clock(200, 10)  # 600 s each: six fit in an hour, one of them the baseline
    r = go("many", clock.run(baseline_then(1)), clock=clock)
    assert r.outcome.passed and r.head["REDUCED_FROM"] == "20" and r.head["KILLED"] == "5", r.md
    clock = Clock(88, 10)  # 264 s each: thirteen and a half
    r = go("many", clock.run(baseline_then(1)), clock=clock)
    assert r.head["KILLED"] == "12", "a baseline that was quicker than its limit makes no room for one more"
    clock = Clock(240, 10)  # 720 s each: five
    r = go("many", clock.run(baseline_then(1)), clock=clock)
    assert r.outcome.verdict == "FAIL" and "too slow for the budget" in r.head["REASON"] and len(r.runs) == 1, r.md


def test_a_time_limit_that_just_fits_the_budget_cuts_nothing():
    for most, limit in ((5, 600), (4, 720), (1, 1800), (11, 300)):
        for copying in (0.01, 40):
            r = slow_copies(copying, Clock(limit - 10, 5), max_mutants=most, timeout_seconds=limit)
            assert r.outcome.passed and r.head["KILLED"] == str(most) and "REDUCED_FROM" not in r.head, (most, limit, r.md)


def slow_copies(seconds, clock, codes=(1,), **block):
    fresh = mutation_step._fresh

    def slow(gate_dir):
        clock.now += seconds
        return fresh(gate_dir)
    mutation_step._fresh = slow
    try:
        return go("many", clock.run(baseline_then(*codes)), clock=clock, **block)
    finally:
        mutation_step._fresh = fresh


def test_the_time_to_copy_the_tree_counts():
    r = slow_copies(60, Clock(100, 10))  # 300 s and a 60 s copy each: ten fit in an hour, one of them the baseline
    assert r.outcome.passed and r.head["KILLED"] == "9" and r.head["BASELINE_SECONDS"] == "100", r.md
    r = slow_copies(70, Clock(200, 10))  # 600 s each: five fit after the baseline, and with the copies four and a half
    assert r.outcome.passed and r.head["KILLED"] == "5", "a slow copy never cuts it below the fewest"
    for code in (124, 137, 0):  # the last one gets what is left, and running into that is no kill
        r = slow_copies(70, Clock(200, 600), codes=[code])
        assert r.runs[-2:] == [600, 580] and r.outcome.verdict == "FAIL" and "SCORE" not in r.head, (code, r.runs, r.md)
        assert "past its budget" in r.head["REASON"], (code, r.md)


def test_a_step_past_its_budget_fails():
    clock = Clock(100, 700)  # the runs take far longer than the 300 s they were given
    r = go("many", clock.run(baseline_then(1)), clock=clock)
    assert r.outcome.verdict == "FAIL" and "past its budget" in r.head["REASON"] and "SCORE" not in r.head, r.md
    assert len(r.runs) == 6, r.runs


def test_every_run_gets_a_fresh_copy_with_one_change_from_the_commit():
    seen = []

    def run(tree, timeout):
        assert not (tree / "marker").exists() and tree.name == "mutant", "nothing is left of the run before"
        (tree / "marker").write_text("x")
        seen.append((tree / "app.py").read_text(encoding="utf-8"))
        (tree / "app.py").write_text("broken")
        return True, 0 if len(seen) == 1 else 1
    pristine = {**files_of("code"), "app.py": "setup.sh rewrote this\n", "built/x": "made by setup.sh"}
    r = go("code", run, pristine=pristine)
    assert r.outcome.passed and r.pristine["app.py"] == b"setup.sh rewrote this\n" and "marker" not in r.pristine
    assert seen[0] == "setup.sh rewrote this\n", "the baseline is the tree as setup.sh left it"
    want = {mutate.apply(CODE, m) for m in mutate.mutants("app.py", CODE, [2], SHA["code"])}
    assert set(seen[1:]) == want and len(want) == 5, "the mutated file is the commit's, with one swap"


def test_a_link_in_the_tree_is_copied_as_a_link():
    """setup.sh runs branch code, and may leave a link to a file on the host: its content must not reach a run."""
    links = []

    def add(gate_dir, rounds):
        (rounds / "secret").write_text("host file")
        try:
            os.symlink(rounds / "secret", gate_dir / "pristine" / "leak")
            links.append(True)
        except OSError:  # Windows without the right to make links; Linux covers it
            print("    no links on this system")

    def run(tree, timeout):
        assert not links or (tree / "leak").is_symlink(), "copied as a file"
        return real(tree, timeout)
    r = go("code", run, before=add)
    assert r.outcome.passed, (r.error, r.md)


def test_a_stop_leaves_no_verdict():
    class Stopped(Exception):
        pass

    def old(gate_dir, rounds):
        (rounds / "mutation.md").write_text("MUTATION: PASS\n\n")
        (rounds / "mutation.json").write_text("{}")
    r = go("code", baseline_then(1, Stopped()), before=old)
    assert isinstance(r.error, Stopped) and r.md is None and r.raw is None, "nor the record of an earlier run"


def test_a_mutant_that_cannot_be_placed_fails_the_step():
    r = go("code", hollow, pristine={"README.md": "x"}, min_score=0)
    assert r.outcome.verdict == "FAIL" and "'app.py'" in r.head["REASON"] and len(r.runs) == 1, r.md
    assert [m["result"] for m in r.json["selected"]] == ["refused", None, None, None, None], r.json


def test_a_swap_that_is_not_in_the_text_fails_the_step():
    swap = mutate.apply

    def lost(text, mutant):
        raise ValueError("no cmp-eq 0 on line 2")
    mutate.apply = lost
    try:
        r = go("code", hollow, min_score=0)
    finally:
        mutate.apply = swap
    assert r.error is None and r.outcome[:2] == ("FAIL", False) and "no cmp-eq 0" in r.head["REASON"], (r.error, r.md)
    assert [m["result"] for m in r.json["selected"]] == ["refused", None, None, None, None], r.json


def test_names_that_are_not_utf8_are_not_mixed_up():
    """b"caf\\xe8.py" and b"caf\\xe9.py" are two files: read as text, both were `caf\ufffd.py`."""
    held = []

    def add(gate_dir, rounds):
        for name, text in BRANCHES["names"].items():
            with open(os.path.join(os.fsencode(gate_dir), b"pristine", name), "wb") as f:
                f.write(raw(text))
        held.append(True)

    def run(tree, timeout):
        held.append((Path(tree) / os.fsdecode(b"caf\xe8.py")).read_text())
        return True, 0
    if os.name == "nt":  # Windows: it has no such names, so the mutant is refused, and that is a verdict too
        r = go("names", hollow, pristine=BASE)
        assert r.error is None and r.outcome[:2] == ("FAIL", False) and "udce8" in r.head["REASON"], (r.error, r.md)
        return
    r = go("names", run, pristine=BASE, before=add)
    assert r.error is None and r.outcome[:2] == ("FAIL", False) and r.head["SURVIVED"] == "1", (r.error, r.md)
    assert held == [True, "a = 1\nb = 2\nx = a == b\n", "a = 1\nb = 2\nx = a != b\n"], held
    assert r.json["selected"][0]["path"] == os.fsdecode(b"caf\xe8.py") and "caf\\udce8.py" in r.md, r.md
    assert "SCORE: 0.0" in r.md


def test_a_name_this_system_cannot_have_is_refused():
    with tempfile.TemporaryDirectory(prefix="mutation-step-") as d:
        for path in ("a\0b.py", "caf\ud800.py"):
            try:
                mutation_step.place(d, path, b"x")
            except mutation_step.Failed as e:
                assert ascii(path) in str(e), e
            else:
                raise AssertionError(f"{ascii(path)} was written")


def test_a_read_only_file_is_mutated_and_stays_read_only():
    seen = []

    def lock(gate_dir, rounds):
        os.chmod(gate_dir / "pristine" / "app.py", 0o444)

    def run(tree, timeout):
        seen.append(os.stat(tree / "app.py").st_mode & 0o222)
        return real(tree, timeout)
    r = go("code", run, before=lock)
    assert r.error is None and r.outcome == ("PASS", True, "", 1.0) and seen == [0] * 6, (r.error, r.md, seen)


def test_a_mutant_that_cannot_be_written_fails_the_step():
    write = Path.write_bytes

    def full(self, data):
        if self.name == "app.py" and self.parent.name == "mutant":
            raise OSError(28, "No space left on device")
        return write(self, data)
    Path.write_bytes = full
    try:
        with tempfile.TemporaryDirectory(prefix="mutation-step-") as d:
            (Path(d) / "gate" / "pristine").mkdir(parents=True)
            (Path(d) / "gate" / "pristine" / "app.py").write_text(CODE)
            out = mutation_step.step(hollow, repo(), SHA["base"], SHA["code"], Path(d) / "gate", d, {"extensions": [".py"]}, 60)
            record = json.loads((Path(d) / "mutation.json").read_text())
    finally:
        Path.write_bytes = write
    assert out.verdict == "FAIL" and "'app.py'" in out.reason and out.score is None, out
    assert [m["result"] for m in record["selected"]] == ["refused", None, None, None, None], record


def test_a_folder_without_write_permission_does_not_stop_the_next_copy():
    """Go's module cache is one; setup.sh leaves it in the tree, or a run makes it."""
    def lock(folder):
        (folder / "cache" / "mod").mkdir(parents=True)
        (folder / "cache" / "mod" / "x.go").write_text("x")
        os.chmod(folder / "cache" / "mod" / "x.go", 0o444)
        os.chmod(folder / "cache" / "mod", 0o555)
        os.chmod(folder / "cache", 0o555)

    def locks(tree, timeout):
        lock(tree)
        code = real(tree, timeout)
        os.chmod(tree, 0o500)
        return code
    for r in (go("code", real, before=lambda gate_dir, rounds: lock(gate_dir / "pristine")), go("code", locks)):
        assert r.error is None and r.outcome.passed and len(r.runs) == 6, (r.error, r.md)


def deep(folder, levels=900):
    """Folders nested deeper than Python's recursion limit lets copytree go."""
    try:
        for _ in range(levels):
            folder = folder / "d"
            folder.mkdir()
    except OSError:  # Windows without long paths
        print("    no such deep folders on this system")
        return False
    return True


def test_folders_nested_very_deep():
    made = []

    def run(tree, timeout):
        made or made.append(deep(tree))
        return real(tree, timeout)
    r = go("code", run)
    assert r.error is None and r.outcome.passed and len(r.runs) == 6, (r.error, r.md)
    if not made[0]:
        return
    with tempfile.TemporaryDirectory(prefix="mutation-step-") as d:
        gate_dir = Path(d) / "gate"
        (gate_dir / "pristine").mkdir(parents=True)
        deep(gate_dir / "pristine")
        try:
            out = mutation_step.step(real, repo(), SHA["base"], SHA["code"], gate_dir, d, {"extensions": [".py"]}, 60)
            assert out.verdict == "FAIL" and "could not copy the tree" in out.reason, out
            assert not (gate_dir / "mutant").exists() and (Path(d) / "mutation.md").exists()
        finally:
            mutation_step._remove(gate_dir / "pristine")


def test_place_writes_only_a_regular_file_inside_the_copy():
    with tempfile.TemporaryDirectory(prefix="mutation-step-") as d:
        tree, out = Path(d) / "mutant", Path(d) / "out.py"
        (tree / "src").mkdir(parents=True)
        (tree / "src" / "a.py").write_text("a")
        out.write_text("keep")
        mutation_step.place(tree, "src/a.py", b"b")
        assert (tree / "src" / "a.py").read_bytes() == b"b"
        bad = ["../out.py", "src/../../out.py", "src", "none.py", str(out)]
        try:
            os.symlink(out, tree / "link.py")
            os.symlink(Path(d), tree / "up", target_is_directory=True)
            os.symlink(tree / "src" / "a.py", tree / "inside.py")
            bad += ["link.py", "up/out.py", "inside.py"]
        except OSError:  # Windows without the right to make links; Linux covers it
            print("    no links on this system")
        for path in bad:
            try:
                mutation_step.place(tree, path, b"x")
            except mutation_step.Failed as e:
                assert ascii(path) in str(e), e
            else:
                raise AssertionError(f"{path} was written")
        assert out.read_text() == "keep" and (tree / "src" / "a.py").read_bytes() == b"b"


def test_a_link_in_the_branch_is_refused():
    r = go("link", hollow, min_score=0)
    assert r.outcome.verdict == "FAIL" and "'link.py'" in r.head["REASON"], r.md


def test_what_git_cannot_read_fails():
    r = go("code", hollow, commit="f" * 40)
    assert r.outcome.verdict == "FAIL" and "could not read touched lines" in r.head["REASON"] and r.runs == [], r.md
    for bad in ("HEAD", "--output=x", "", None, SHA["code"][:39], SHA["code"] + "\n"):
        with tempfile.TemporaryDirectory() as d:
            for shas in ((bad, SHA["code"]), (SHA["base"], bad)):
                try:
                    mutation_step.step(hollow, repo(), *shas, Path(d), Path(d), {"extensions": [".py"]}, 60)
                except ValueError as e:
                    assert "commit" in str(e), e
                else:
                    raise AssertionError(f"{shas} was taken")


def test_a_blob_git_does_not_have_fails():
    try:
        mutation_step._check_sizes(repo(), [("sub.py", "0" * 40, "1" * 40)])  # as a submodule's commit is
    except mutation_step.Failed as e:
        assert "'sub.py'" in str(e), e
    else:
        raise AssertionError("taken as a file")


def test_git_attributes_do_not_hide_a_file():
    attributes = repo() / "info" / "attributes"
    attributes.parent.mkdir(exist_ok=True)
    attributes.write_text("* -diff\n")
    mutation_step._git.cache_clear()
    try:
        assert go("code", real).head.get("KILLED") == "5"
    finally:
        attributes.unlink()


def test_gits_own_environment_switches_change_nothing():
    want = go("two", hollow).json
    assert len(want["selected"]) == 15 and {m["path"] for m in want["selected"]} == {"app.py", "src/b.py"}
    for env in ({"GIT_LITERAL_PATHSPECS": "1"}, {"GIT_NOGLOB_PATHSPECS": "1"}, {"GIT_GLOB_PATHSPECS": "1"},
                {"GIT_ICASE_PATHSPECS": "1"}, {"GIT_DIFF_OPTS": "--unified=9"}, {"GIT_DIR": "none"}):
        r = with_env(lambda: go("two", hollow), **env)
        assert r.outcome.verdict == "FAIL" and r.json == want, (env, r.md)
    git = with_env(lambda: mutation_step._git(repo(), "config", "x.y"), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="x.y",
                   GIT_CONFIG_VALUE_0="z")
    assert git == b"z\n", "but safe.directory may come from there"


def test_a_file_too_large_to_mutate_fails():
    r = go("huge", hollow, min_score=0)
    assert r.outcome.verdict == "FAIL" and "'app.py'" in r.head["REASON"] and "exclude" in r.head["REASON"], r.md


def test_a_file_that_is_not_mutated_is_never_read():
    r, sizes = git_reads(lambda: go("fixture", real))
    assert r.outcome.passed and r.head["KILLED"] == "5" and max(sizes) < 10_000, (r.md, sizes)
    r, sizes = git_reads(lambda: go("huge", hollow))
    assert r.outcome.verdict == "FAIL" and max(sizes) < 10_000, "its size is asked for first"


def test_git_output_is_read_only_so_far():
    whole = mutation_step.MOST
    mutation_step.MOST = 1000
    mutation_step._git.cache_clear()
    try:
        r = go("two", hollow)
        assert r.outcome.score == 0.0 and len(r.runs) == 16, r.md
        mutation_step.MOST = 100
        mutation_step._git.cache_clear()
        r = go("two", hollow)
        assert "could not read touched lines" in r.head["REASON"] and "100 bytes" in r.head["REASON"] and r.runs == [], r.md
    finally:
        mutation_step.MOST = whole
        mutation_step._git.cache_clear()


def test_every_line_of_a_new_file_is_touched():
    r = go("new", hollow, pristine={**files_of("new")})
    assert sorted((m["line"], m["after"]) for m in r.json["selected"]) == [(2, "x = a != b"), (3, "y = a != b")], r.json
    whole, mutation_step.LARGEST = mutation_step.LARGEST, 10
    try:
        assert go("mode", hollow).outcome.verdict == "NO_MUTANTS", "a new mode changes no line, so the file is not read"
    finally:
        mutation_step.LARGEST = whole
    r = go("zero", hollow)
    assert [m["line"] for m in r.json["selected"]] == [1], "nor does a NUL byte hide the lines"


def test_reading_the_diff_counts_against_the_budget():
    clock, find, calls = Clock(1), mutate.mutants, []

    def slow(*a):
        clock.now += 4000
        calls.append(a[0])
        return find(*a)
    mutate.mutants = slow
    try:
        r = go("two", clock.run(baseline_then(1)), clock=clock)
    finally:
        mutate.mutants = find
    assert r.outcome.verdict == "FAIL" and "past its budget" in r.head["REASON"] and "SCORE" not in r.head, r.md
    assert calls == ["app.py"] and r.runs == [], "the second file is not read"


def test_too_much_to_mutate_in_all_fails():
    whole = mutation_step.LARGEST_IN_ALL
    mutation_step.LARGEST_IN_ALL = len(CODE) + 50  # app.py fits, and src/b.py does not fit with it
    try:
        assert go("code", real).outcome.passed
        r = go("two", hollow, min_score=0)
    finally:
        mutation_step.LARGEST_IN_ALL = whole
    assert r.outcome.verdict == "FAIL" and "together" in r.head["REASON"] and r.runs == [], r.md


def test_bytes_that_are_not_utf8_come_back_as_they_were():
    seen = []
    r = go("latin", lambda tree, timeout: (True, len(seen.append((tree / "app.py").read_bytes()) or seen) - 1))
    assert r.outcome.passed and seen == [b"x = '\xe9' == a\n", b"x = '\xe9' != a\n"], (r.outcome, seen)
    assert go("latin", hollow).outcome.verdict == "FAIL", "the survivor's line goes in both records"


def test_a_survivor_cannot_break_the_table():
    r = go("table", hollow)
    rows = r.md.splitlines()
    row, = [x for x in rows if "cmp-eq" in x]
    assert row.replace("\\|", "").count("|") == 7, row
    assert "\u2028" not in r.md and "\r" not in r.md and "!=" in row, row
    assert r.head["MUTATION"] == "FAIL" and r.head["SURVIVED"] == "1"
    assert mutation_step._cell("a `` b") == "``` a `` b ```" and mutation_step._cell("a") == "` a `"


def test_the_merge_gate_has_its_own_records():
    r = go("code", real, merge=True)
    assert r.outcome.passed and r.head["MUTATION"] == "PASS" and r.json["commit"] == SHA["code"]


def test_settings():
    ok = {"extensions": [".py", ".ts"]}
    assert mutation_step.settings(ok, 60) == {"min_score": 0.6, "max_mutants": 20, "extensions": [".py", ".ts"],
                                              "exclude": [], "default_excludes": True, "on_no_mutants": "fail",
                                              "timeout_seconds": None}
    for good in ({"min_score": 0}, {"min_score": 1}, {"max_mutants": 100}, {"timeout_seconds": 171},
                 {"exclude": ["vendor/"]}, {"exclude": ["*_pb2.py", "gen/*", "src/*/gen/", "????.py", "*.d.ts"]},
                 {"on_no_mutants": "report"}, {"default_excludes": False}):
        assert mutation_step.settings({**ok, **good}, 60) == {**mutation_step.settings(ok, 60), **good}
    for bad in (None, False, True, [], "on", {}, {"extensions": []}, {"extensions": ".py"}, {"extensions": ["py"]},
                {"extensions": ["."]}, {"extensions": [".p*"]}, {"extensions": [None]},
                *({**ok, **b} for b in (
                    {"typo": 1}, {"min_score": 60}, {"min_score": -0.1}, {"min_score": True}, {"min_score": "0.6"},
                    {"min_score": float("nan")}, {"min_score": None}, {"max_mutants": 0}, {"max_mutants": 101},
                    {"max_mutants": 5.0}, {"max_mutants": True}, {"exclude": "vendor/"}, {"exclude": ["/"]},
                    {"exclude": [1]}, {"exclude": None}, {"default_excludes": None}, {"default_excludes": 0},
                    {"min_score": 10**400}, {"max_mutants": 10**400}, {"timeout_seconds": 10**400}, {"min_score": -10**400},
                    {"exclude": ["*"]}, {"exclude": ["**"]}, {"exclude": ["?*"]}, {"exclude": ["*/"]}, {"exclude": ["*.py"]},
                    {"exclude": ["*.ts"]}, {"exclude": ["[a-z]*", "[!a-z]*"]}, {"extensions": [".py", ".test.ts"]},
                    {"on_no_mutants": "pass"}, {"on_no_mutants": None}, {"timeout_seconds": 0}, {"timeout_seconds": 1.5},
                    {"timeout_seconds": True}, {"timeout_seconds": 172}))):
        try:
            mutation_step.settings(bad, 60)
        except ValueError as e:
            assert str(e).startswith("mutation: "), e
        else:
            raise AssertionError(f"{bad} was taken")
    for minutes in (0, -1, None, True, "60", float("nan"), float("inf"), 0.001, 10**400):
        try:
            mutation_step.settings(ok, minutes)
        except ValueError as e:
            assert "stage_timeout_minutes" in str(e), e
        else:
            raise AssertionError(f"{minutes} minutes was taken")
    assert isinstance(go("code", hollow, typo=1).error, ValueError), "the step refuses it too"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
