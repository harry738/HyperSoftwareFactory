"""RM-111, design 5.3 phase 2: with config.json `property_ledger` on, a property that is stale, unproven, failing,
missing, unreadable or not run fails the gate, and checks.md says `PROPERTIES: FAIL <ids and states>`. With the key off
the property runs stay advisory. A fresh ledger never turns a FAIL into a PASS.

The table of ledger states goes to the gate's verdict function, properties_verdict, in this process; a few runs of the
whole gate prove what feeds it and what it writes, in local and docker mode.

Run from anywhere: python factory/test_property_verdict.py
No model calls, no network, no Docker: a temporary FACTORY_HOME and git repos, and in docker mode a sitecustomize
stand-in for proc.run_command.
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import ledger  # noqa: E402
from testgit import clean_env, run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-property-verdict-"))
SPEC = "## Acceptance criteria\n1. AC-1: one\n2. AC-2: two\n"
ONE = "## Acceptance criteria\n1. AC-1: one\n"
CHECK = "tests/check.sh"  # sees x = 2 in src/app.py, so it fails with src/app.py reverted
PROVEN = {"id": "AC-1", "ac": "AC-1", "check": f"bash {CHECK}", "covers": ["src/app.py", CHECK], "tests": [CHECK]}
BOTH = [PROVEN, {**PROVEN, "id": "AC-2", "ac": "AC-2"}]
OFF = ({}, {"property_ledger": None}, {"property_ledger": False})
ON = {"property_ledger": True}
SHA = "0" * 64  # a checks.sh hash for rows no gate wrote
ONE_CASE = threading.Lock()  # gate.JOBS is one value, and the tests run side by side
FRESH = (("revert", "fail"), ("head", "pass"))

# The stand-in container marks its checkout. BREACH gets a line when a property container is given a checkout another
# container has seen, or when host git runs in one. With the file no-checkout beside this hook, only the gate's own
# checkout, the first `git init`, can be made.
HOOK = r'''
import importlib.util, subprocess, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
HERE, MARK = Path(__file__).parent, "container-was-here"
def breach(what):
    with (HERE / "breach").open("a") as f:
        f.write(what + "\n")
def run_command(role, job_id, cmd, cwd, env=None, stage=None, values=None, **kwargs):
    if Path(cmd[-1]).name == "property.sh" and (Path(cwd) / MARK).exists():
        breach("a property run on a used checkout")
    (Path(cwd) / MARK).write_text("x")
    return subprocess.Popen([proc.bash(), Path(cmd[-1]).as_posix()], cwd=cwd, env=env, **kwargs)
proc.run_command = run_command
sys.modules["proc"] = proc
real_run, inits = subprocess.run, []
def run(args, *a, **kw):
    if isinstance(args, (list, tuple)) and args and args[0] == "git":
        if (Path(kw.get("cwd") or ".") / MARK).exists():
            breach(f"host git after a container: {args}")
        if args[1] == "init":
            inits.append(1)
            if len(inits) > 1 and (HERE / "no-checkout").exists():
                return subprocess.CompletedProcess(args, 1, b"", b"no space left")
    return real_run(args, *a, **kw)
subprocess.run = run
'''


def git(cwd, *args):
    env = clean_env(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
                    GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def commit(repo, app):
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "app.py").write_text(app, newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")


def template():
    """The repo every case starts from: branch `job` (x = 2 plus tests/check.sh), and x = 1 at the merge-base."""
    repo, bare = TMP / "template", TMP / "origin.git"
    run_git(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
    run_git(["git", "clone", "-q", str(bare), str(repo)])
    commit(repo, "x = 1\n")
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "fetch", "-q", "origin")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "job")
    (repo / "tests").mkdir()
    (repo / CHECK).write_text("grep -q 'x = 2' src/app.py\n", newline="\n")
    commit(repo, "x = 2\n")
    return repo, base


def load_gate():
    """factory/bin/gate as a module, for properties_verdict; each case puts its own job folder in gate.JOBS."""
    conf = TMP / "module-home" / "projects" / "demo"
    conf.mkdir(parents=True)
    (conf / "config.json").write_text(json.dumps({"base_branch": "main"}))
    os.environ.update(FACTORY_HOME=str(TMP / "module-home"), FACTORY_PROJECT="demo")
    loader = importlib.machinery.SourceFileLoader("gate", str(BIN / "gate"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("gate", loader))
    loader.exec_module(module)
    return module


class Case:
    """One job on a copy of the template repo with `props` in its ledger. The gate can run on it more than once, each
    time with another project config."""

    def __init__(self, name, props, spec=SPEC, docker=False, **job):
        tmp = TMP / name
        self.home = tmp / "home"
        self.conf, self.work = self.home / "projects" / "demo", self.home / "work" / "demo"
        self.d, self.repo = self.work / "jobs" / "j1", self.work / "repo"
        (self.d / "round-1").mkdir(parents=True)
        self.conf.mkdir(parents=True)
        shutil.copytree(TEMPLATE, self.repo)
        if spec is not None:
            (self.d / "spec.md").write_text(spec, encoding="utf-8")
        self.job = {"id": "j1", "worktree": str(self.repo), "round": 1, "branch": "job", **job}
        (self.d / "job.json").write_text(json.dumps(self.job))
        for p in props:
            ledger.add(self.d, self.repo, BASE, p["id"], p["check"], p["covers"], p["tests"], ac=p["ac"])
        self.hook = None
        if docker:
            (self.home / "config.json").write_text(json.dumps({"runner": "docker"}))
            self.hook = tmp / "hook"
            self.hook.mkdir()
            (self.hook / "sitecustomize.py").write_text(HOOK % (BIN / "proc.py").as_posix())

    def record(self, id, *results):
        """Result rows at the head, as the gate's runs write them: (mode, result) each."""
        for mode, result in results:
            ledger.result(self.d, id, "HEAD", result, repo=self.repo, mode=mode, checks_sha256=SHA)

    def verdict(self, config=ON, others_ok=True, unrun=()):
        """(PROPERTIES line or None, whether the properties fail the gate), with no run of the gate"""
        with ONE_CASE:
            gate.JOBS = self.d.parent
            return gate.properties_verdict(self.job, self.repo, "HEAD", SHA, gate.proc.property_ledger_on(config),
                                           others_ok, list(unrun))

    def append(self, line):
        with open(self.d / ledger.FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    checks = "exit 0\n"

    def gate(self, config, *args, checks=None):
        """(exit code, the gate record or "" when none was written, stdout and stderr)"""
        (self.conf / "config.json").write_text(json.dumps({"base_branch": "main", "protected_paths": ["AGENTS.md"],
                                                           "repo": (TMP / "origin.git").as_posix(),
                                                           **config}))
        (self.conf / "checks.sh").write_text(checks or self.checks, newline="\n")
        md = self.d / "round-1" / ("merge-checks.md" if args else "checks.md")
        md.unlink(missing_ok=True)
        env = {**os.environ, "FACTORY_HOME": str(self.home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
        env.pop("FACTORY_RUNNER", None)
        if self.hook:
            env["PYTHONPATH"] = str(self.hook)
        res = subprocess.run([sys.executable, str(BIN / "gate"), "j1", *args], env=env, capture_output=True, text=True)
        if self.hook and (self.hook / "breach").exists():
            raise AssertionError((self.hook / "breach").read_text())
        return res.returncode, md.read_text() if md.exists() else "", res.stdout + res.stderr


def header(md):
    return dict(line.split(": ", 1) for line in md.split("\n\n", 1)[0].splitlines())


def assert_advisory(case, line, config=OFF[0]):
    code, md, out = case.gate(config)
    assert code == 0 and md.startswith("GATE: PASS"), (config, md, out)
    assert header(md)["PROPERTIES"] == line, (config, md)
    assert "properties: FAIL" not in out and "Properties fail the gate" not in md, (config, md, out)


def assert_verdict(case, advisory, enforced):
    """Off: the phase 1 line (None: no line) and never a failure. On: `FAIL <enforced>`."""
    for config in OFF:
        line, fails = case.verdict(config)
        assert not fails and (line is None if advisory is None else line.startswith(f"PROPERTIES: {advisory}")), line
    line, fails = case.verdict()
    assert fails and line.startswith(f"PROPERTIES: FAIL {enforced}"), line
    return line


def assert_fails(case, *names, config=ON, args=(), checks=None):
    code, md, out = case.gate(config, *args, checks=checks)
    assert code == 1 and md.startswith("GATE: FAIL"), (config, md, out)
    line = header(md)["PROPERTIES"]
    assert line.startswith("FAIL ") and all(n in line for n in names), (names, line)
    assert "properties: FAIL" in out, out
    assert f"- Properties fail the gate: {line[len('FAIL '):]}\n" in md, md
    return line


def test_each_bad_state_fails_the_verdict_only_with_the_key_on():
    rows = {"AC-1": FRESH, "failing": [("head", "fail")], "blind": [("head", "pass")], "absent": [("invalid", "fail")],
            "never-ran": []}
    case = Case("states", [{**PROVEN, "id": id} for id in rows], spec=ONE)
    for id, results in rows.items():
        case.record(id, *results)
    bad = "absent unproven, blind unproven, never-ran unproven, failing failing"
    line = assert_verdict(case, "1 fresh, 3 unproven (absent blind never-ran), 1 failing (failing)", bad)
    assert line == f"PROPERTIES: FAIL {bad}"
    for value in ("off", 0, ""):  # odd values turn the key on
        assert case.verdict({"property_ledger": value}) == (line, True), value


def test_a_stale_property_fails_the_verdict():
    case = Case("stale", [PROVEN], spec=ONE)
    case.record("AC-1", *FRESH)
    commit(case.repo, "x = 3\n")  # the covered code moved past the last pass
    assert_verdict(case, "1 stale (AC-1)", "AC-1 stale")


def test_an_ac_with_no_row_fails_the_verdict_with_or_without_a_ledger():
    case = Case("missing", [PROVEN])
    case.record("AC-1", *FRESH)
    assert_verdict(case, "1 fresh, 1 missing (AC-2)", "AC-2 missing")
    none = Case("no-ledger", [])
    for config in OFF:
        assert none.verdict(config) == (None, False), config
    assert not (none.d / ledger.LOCK).exists()  # key off, no ledger: nothing is even read
    assert none.verdict() == ("PROPERTIES: FAIL AC-1 missing, AC-2 missing", True)


def test_a_spec_with_no_ac_ids_fails_the_verdict():
    """With nothing to miss, `missing` alone would pass an emptied or reworded spec with no property run at all."""
    for n, spec in enumerate(("", "## Acceptance criteria\n1. one\n", "## Acceptance criteria\n### AC-1: one\n")):
        case = Case(f"no-ac-{n}", [], spec=spec)
        assert case.verdict(OFF[0]) == (None, False)
        assert case.verdict() == ("PROPERTIES: FAIL unreadable (ValueError: no AC ids in spec.md)", True), spec


def test_a_criterion_the_ledger_cannot_see_fails_the_verdict():
    """Its AC ids come from spec_entries, which keeps one text per id and reads one Acceptance section."""
    twice, no_id = "AC-1 is given twice", "a criterion has no AC id: "
    lost, again = "AC-2 is not a numbered criterion under Acceptance", "more than one Acceptance section"
    hidden = {"1. AC-1: another": twice, "2. The app refuses a negative amount.": no_id + "2. The app refuses a negative amount.",
              "  2. The app refuses a negative amount.": no_id + "2. The app refuses a negative amount.",
              " - refuses": no_id + "- refuses", "### AC-2: two": lost, "| 2 | AC-2 | two |": lost, "   AC-2: two": lost,
              "\n## Error criteria\n1. AC-2: two": lost, "\n## Acceptance criteria for errors\n1. AC-1: one": again}
    case = Case("hidden", [PROVEN], spec=ONE)
    case.record("AC-1", *FRESH)
    for text, why in hidden.items():
        (case.d / "spec.md").write_text(ONE + text + "\n", encoding="utf-8")
        assert case.verdict() == (f"PROPERTIES: FAIL unreadable (ValueError: spec.md: {why})", True), text
        assert case.verdict(OFF[0]) == ("PROPERTIES: 1 fresh", False), text  # the key off: as before
    for text in ("   - a step\n\t- a step\n   more on AC-1", "- NARROWED: AC-2: a person decided\n  - a step", "Run each from the root.",
                 "\n## Assumptions\n- AC-1 is one\n- a reason\n- as AC-7 of another issue"):
        (case.d / "spec.md").write_text(ONE + text + "\n", encoding="utf-8")
        assert case.verdict() == ("PROPERTIES: 1 fresh", False), text
    (case.d / "spec.md").write_text(ONE.replace("1. ", "10. ") + "   - a step\n", encoding="utf-8")
    assert case.verdict() == ("PROPERTIES: 1 fresh", False)  # Markdown asks for four spaces here, specs use three


def test_with_the_key_off_an_empty_ledger_or_spec_says_what_it_did_before():
    case = Case("off-empty", [])
    case.append("")
    assert case.verdict(OFF[0]) == (None, False)
    (case.d / "spec.md").write_text("")
    ledger.add(case.d, case.repo, BASE, "AC-1", PROVEN["check"], PROVEN["covers"], PROVEN["tests"], ac="AC-1")
    case.record("AC-1", *FRESH)
    assert case.verdict(OFF[0]) == ("PROPERTIES: 1 fresh", False)


def test_a_rescoped_job_keeps_its_out_of_scope_exemption():
    spec = "## Acceptance criteria\n1. AC-1: one\n2. AC-2: out of scope: another slice\n"
    case = Case("rescoped", [PROVEN], spec=spec, intake={"rescoped": True})
    case.record("AC-1", *FRESH)
    assert case.verdict() == ("PROPERTIES: 1 fresh", False)
    case.job.pop("intake")
    assert case.verdict() == ("PROPERTIES: FAIL AC-2 missing", True)
    case.job["intake"] = {"rescoped": True}
    for two in ("refuse a request that is out of scope", "two\n\nEverything else is out of scope.", "two. Out of scope:",
                "two\n\nOut of scope: the rest", "a request out of scope: refuse it"):  # words, or another line's: no mark
        (case.d / "spec.md").write_text(ONE + f"2. AC-2: {two}\n", encoding="utf-8")
        assert case.verdict() == ("PROPERTIES: FAIL AC-2 missing", True), two
    for two in ("two. Out of scope: another slice", "two:\n   - a step.\n   **Out of scope:** another slice"):
        (case.d / "spec.md").write_text(ONE + f"2. AC-2: {two}\n", encoding="utf-8")
        assert case.verdict() == ("PROPERTIES: 1 fresh", False), two
    exempt = Case("all-exempt", [], spec="## Acceptance criteria\n1. AC-1: out of scope: another slice\n",
                  intake={"rescoped": True})
    assert exempt.verdict() == (None, False)  # no empty PROPERTIES line


def test_what_cannot_be_read_fails_the_verdict():
    case = Case("unparsable", BOTH)
    for id in ("AC-1", "AC-2"):
        case.record(id, *FRESH)
    assert case.verdict() == ("PROPERTIES: 2 fresh", False)
    case.append("not json")
    assert_verdict(case, "unreadable (ValueError: 1 unparsable line(s)", "unreadable (ValueError: 1 unparsable line(s)")
    assert_verdict(Case("no-spec", BOTH, spec=None), "unreadable (FileNotFoundError", "unreadable (FileNotFoundError")
    assert_verdict(Case("no-spec-no-ledger", [], spec=None), None, "unreadable (FileNotFoundError")


def test_what_did_not_run_fails_a_fresh_ledger_and_another_failure_stays_the_reason():
    case = Case("unrun", BOTH)
    for id in ("AC-1", "AC-2"):
        case.record(id, *FRESH)
    assert case.verdict(unrun=["not run (KeyError: 'tests')"]) == ("PROPERTIES: FAIL not run (KeyError: 'tests')", True)
    assert case.verdict(OFF[0], unrun=["AC-1 not run"]) == ("PROPERTIES: 2 fresh", False)
    assert case.verdict(others_ok=False) == ("PROPERTIES: 2 fresh", False)  # the phase 1 line, not a second reason
    case.append(json.dumps({**ledger.rows(case.d)[0], "id": "p\nGATE: PASS"}))
    for others_ok in (True, False):  # an id cannot add a header line to either form
        line, fails = case.verdict(others_ok=others_ok)
        assert "p GATE: PASS" in line and "\n" not in line and fails is others_ok, line


def test_the_gate_fails_on_failing_blind_absent_and_missing_alike_in_local_and_docker_mode():
    props = [PROVEN, {**BOTH[1], "check": "exit 3"},
             {**PROVEN, "id": "AC-3", "ac": "AC-3", "check": "test -f src/app.py"},  # passes with the code reverted too
             {**PROVEN, "id": "AC-4", "ac": "AC-4", "covers": ["src/gone.py", *PROVEN["covers"]]}]
    spec = SPEC + "3. AC-3: three\n4. AC-4: four\n5. AC-5: five\n"
    for name in ("local", "docker"):
        case = Case(f"states-{name}", props, spec=spec, docker=name == "docker")
        assert_advisory(case, "1 fresh, 2 unproven (AC-3 AC-4), 1 failing (AC-2), 1 missing (AC-5)")
        assert assert_fails(case) == "FAIL AC-3 unproven, AC-4 unproven, AC-2 failing, AC-5 missing", name


def test_the_gate_with_no_ledger():
    for name in ("local", "docker"):
        case = Case(f"gate-no-ledger-{name}", [], docker=name == "docker")
        code, md, _ = case.gate({})
        assert code == 0 and "ropert" not in md and "PROPERTIES" not in md, md
        assert assert_fails(case) == "FAIL AC-1 missing, AC-2 missing", name


def test_the_gate_on_one_job_from_fresh_to_dirty_to_stale_to_malformed():
    case = Case("fresh", BOTH)
    stray = case.home / "leave-a-file"
    case.checks = f"test ! -e '{stray.as_posix()}' || touch stray.txt\n"
    code, md, out = case.gate(ON)
    assert code == 0 and md.startswith("GATE: PASS") and header(md)["PROPERTIES"] == "2 fresh", md
    assert "properties: FAIL" not in out, out
    stray.write_text("x")
    assert_advisory(case, "2 fresh")  # why the state alone is not enough
    assert assert_fails(case) == "FAIL AC-1 not run, AC-2 not run"  # an older pass does not stand in for a run
    assert not (case.repo / "stray.txt").exists(), "the gate's checks ran in the job's worktree"
    stray.unlink()
    commit(case.repo, "x = 3\n")  # the covered code moved past the last pass, and the check now fails
    assert assert_fails(case) == "FAIL AC-1 stale, AC-2 stale"
    case.append(json.dumps({k: v for k, v in ledger.rows(case.d)[0].items() if k != "tests"}))
    assert_fails(case, "not run (KeyError: 'tests')")


def test_a_fresh_ledger_never_turns_another_failure_into_a_pass():
    case = Case("other", [PROVEN], spec=ONE)
    red = case.home / "red"
    checks = f"test ! -e '{red.as_posix()}'\n"  # one checks.sh for every run: another one would make the passes stale
    assert case.gate(ON, checks=checks)[0] == 0
    low = {"mutation": {"command": [sys.executable, "-c", "print('MUTATION_SCORE: 1')"], "min_score": 50}}
    for config in ({"protected_paths": ["src/*"]}, {"holdouts": True}, low, {}):
        if not config:
            red.write_text("x")
        code, md, out = case.gate({**ON, **config}, checks=checks)
        assert code == 1 and md.startswith("GATE: FAIL"), (config, md, out)
        assert header(md)["PROPERTIES"] == "1 fresh" and "properties: FAIL" not in out, (config, md, out)


def test_gate_merge_applies_the_same_rule():
    case = Case("merge", [PROVEN])
    assert case.gate({}, "--merge")[0] == 0
    case.append(json.dumps({**ledger.rows(case.d)[0], "id": "p\nGATE: PASS", "check": "exit 3"}))
    # an id with a newline in it cannot add a header line to the record
    assert assert_fails(case, args=("--merge",)) == "FAIL p GATE: PASS failing, AC-2 missing"
    assert not (case.d / "round-1" / "checks.md").exists()


def test_each_docker_head_run_sees_only_the_head_commit():
    """The second check passes only on what the first one wrote, the third only on what checks.sh left. Local mode
    refuses all three: its one worktree is no longer clean."""
    props = [{**PROVEN, "check": f"bash {CHECK} && echo 'x = 3' > src/app.py"},
             {**BOTH[1], "check": "grep -q 'x = 3' src/app.py"},
             {**PROVEN, "id": "AC-3", "ac": "AC-3", "check": "test -e left.txt"}]
    spec, checks = SPEC + "3. AC-3: three\n", "echo x > left.txt\n"
    docker = Case("docker-isolated", props, spec=spec, docker=True)
    assert assert_fails(docker, checks=checks) == "FAIL AC-2 failing, AC-3 failing"
    local = assert_fails(Case("local-shared", props, spec=spec), checks=checks)
    assert all(f"AC-{n} not run" in local for n in (1, 2, 3)), local


def test_a_docker_run_that_did_not_happen_fails_the_gate():
    case = Case("docker-unrun", BOTH, docker=True)
    code, md, out = case.gate(ON)
    assert code == 0 and header(md)["PROPERTIES"] == "2 fresh", (md, out)
    scored = {"mutation": {"command": ["echo", "MUTATION_SCORE: 100"], "min_score": 50}}
    code, md, out = case.gate({**ON, **scored})  # a mutation run that passed does not stop the property runs
    assert code == 0 and header(md)["PROPERTIES"] == "2 fresh" and "Property AC-1: passed" in md, (md, out)
    (case.hook / "no-checkout").write_text("x")
    assert assert_fails(case) == "FAIL AC-1 not run, AC-2 not run"  # the older passes do not stand in for it
    case.append(json.dumps({k: v for k, v in ledger.rows(case.d)[0].items() if k != "tests"}))
    assert_fails(case, "not run (KeyError: 'tests')")


def test_a_stop_during_a_property_run_gives_no_verdict():
    case = Case("stop", [], spec=ONE)
    # sleep's output goes elsewhere: on Windows it can outlive the kill, and the gate waits 30 s for a pipe it holds
    stop = (case.work / "stop").as_posix()
    ledger.add(case.d, case.repo, BASE, "AC-1", f"touch '{stop}'; sleep 60 >/dev/null 2>&1",
               PROVEN["covers"], PROVEN["tests"], ac="AC-1")
    code, md, out = case.gate(ON)
    assert code == 2 and md == "" and "no verdict" in out, (code, md, out)


gate = load_gate()  # first: on Windows it runs this file again in UTF-8 mode and exits
TEMPLATE, BASE = template()

if __name__ == "__main__":
    tests = {name: test for name, test in globals().items() if name.startswith("test_")}
    with ThreadPoolExecutor(3) as pool:  # nearly all of the time is git and gate processes
        for name, done in {name: pool.submit(test) for name, test in tests.items()}.items():
            done.result()
            print(f"ok  {name}", flush=True)
    print("all passed")
