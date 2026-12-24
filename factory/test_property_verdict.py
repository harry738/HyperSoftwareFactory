"""RM-111, design 5.3 phase 2: with config.json `property_ledger` on, a property that is stale, unproven, failing,
missing, unreadable or not run fails the gate, and checks.md says `PROPERTIES: FAIL <ids and states>`. With the key off
the property runs stay advisory. A fresh ledger never turns a FAIL into a PASS.

Run from anywhere: python factory/test_property_verdict.py
No model calls, no network, no Docker: a temporary FACTORY_HOME and git repos, and in docker mode a sitecustomize
stand-in for proc.run_command.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import ledger  # noqa: E402
from testgit import run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-property-verdict-"))
SPEC = "## Acceptance criteria\n1. AC-1: one\n2. AC-2: two\n"
ONE = "## Acceptance criteria\n1. AC-1: one\n"
CHECK = "tests/check.sh"  # sees x = 2 in src/app.py, so it fails with src/app.py reverted
PROVEN = {"id": "AC-1", "ac": "AC-1", "check": f"bash {CHECK}", "covers": ["src/app.py", CHECK], "tests": [CHECK]}
BOTH = [PROVEN, {**PROVEN, "id": "AC-2", "ac": "AC-2"}]
OFF = ({}, {"property_ledger": None}, {"property_ledger": False})
ON = {"property_ledger": True}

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
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


class Case:
    """One job on branch `job` (x = 2 plus tests/check.sh; x = 1 at the merge-base) with `props` in its ledger. The
    gate can run on it more than once, each time with another project config."""

    def __init__(self, name, props, spec=SPEC, docker=False, **job):
        tmp = TMP / name
        self.home = tmp / "home"
        self.conf, self.work = self.home / "projects" / "demo", self.home / "work" / "demo"
        self.d, self.repo, bare = self.work / "jobs" / "j1", self.work / "repo", tmp / "origin.git"
        (self.d / "round-1").mkdir(parents=True)
        self.conf.mkdir(parents=True)
        run_git(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
        run_git(["git", "clone", "-q", str(bare), str(self.repo)])
        self.commit("x = 1\n")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        git(self.repo, "fetch", "-q", "origin")
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "job")
        (self.repo / "tests").mkdir()
        (self.repo / CHECK).write_text("grep -q 'x = 2' src/app.py\n", newline="\n")
        self.commit("x = 2\n")
        if spec is not None:
            (self.d / "spec.md").write_text(spec, encoding="utf-8")
        (self.d / "job.json").write_text(json.dumps({"id": "j1", "worktree": str(self.repo), "round": 1,
                                                     "branch": "job", **job}))
        for p in props:
            ledger.add(self.d, self.repo, base, p["id"], p["check"], p["covers"], p["tests"], ac=p["ac"])
        self.hook = None
        if docker:
            (self.home / "config.json").write_text(json.dumps({"runner": "docker"}))
            self.hook = tmp / "hook"
            self.hook.mkdir()
            (self.hook / "sitecustomize.py").write_text(HOOK % (BIN / "proc.py").as_posix())

    def commit(self, app):
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "app.py").write_text(app, newline="\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "change")

    def append(self, line):
        with open(self.d / ledger.FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def gate(self, config, *args, checks="exit 0\n"):
        """(exit code, the gate record or "" when none was written, stdout and stderr)"""
        (self.conf / "config.json").write_text(json.dumps({"base_branch": "main", "protected_paths": ["AGENTS.md"],
                                                           **config}))
        (self.conf / "checks.sh").write_text(checks, newline="\n")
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


def assert_advisory(case, line, configs=OFF[:1]):
    for config in configs:
        code, md, out = case.gate(config)
        assert code == 0 and md.startswith("GATE: PASS"), (config, md, out)
        assert header(md)["PROPERTIES"].startswith(line), (config, md)
        assert "properties: FAIL" not in out and "Properties fail the gate" not in md, (config, md, out)


def assert_fails(case, *names, config=ON, args=(), checks="exit 0\n"):
    code, md, out = case.gate(config, *args, checks=checks)
    assert code == 1 and md.startswith("GATE: FAIL"), (config, md, out)
    line = header(md)["PROPERTIES"]
    assert line.startswith("FAIL ") and all(n in line for n in names), (names, line)
    assert "properties: FAIL" in out, out
    assert f"- Properties fail the gate: {line[len('FAIL '):]}\n" in md, md
    return line


def test_a_failing_property_fails_the_gate_for_any_value_that_is_not_off():
    case = Case("failing", [{**PROVEN, "check": "exit 3"}, BOTH[1]])
    assert_advisory(case, "1 fresh, 1 failing (AC-1)", OFF)
    for value in (True, "off", 0, ""):
        assert assert_fails(case, config={"property_ledger": value}) == "FAIL AC-1 failing", value


def test_an_unproven_property_fails_the_gate():
    blind = Case("blind", [{**PROVEN, "check": "test -f src/app.py"}, BOTH[1]])  # passes with the code reverted too
    assert_advisory(blind, "1 fresh, 1 unproven (AC-1)")
    assert assert_fails(blind) == "FAIL AC-1 unproven"
    absent = Case("absent", [{**PROVEN, "covers": ["src/gone.py", *PROVEN["covers"]]}, BOTH[1]])
    assert assert_fails(absent) == "FAIL AC-1 unproven"


def test_a_stale_property_fails_the_gate():
    case = Case("stale", BOTH)
    assert case.gate(ON)[0] == 0
    case.commit("x = 3\n")  # the covered code moved past the last pass, and the check now fails
    assert_advisory(case, "2 stale (AC-1 AC-2)")
    assert assert_fails(case) == "FAIL AC-1 stale, AC-2 stale"


def test_an_ac_with_no_row_fails_the_gate_with_or_without_a_ledger():
    case = Case("missing", [PROVEN])
    assert_advisory(case, "1 fresh, 1 missing (AC-2)")
    assert assert_fails(case) == "FAIL AC-2 missing"
    none = Case("no-ledger", [])
    for config in OFF:
        code, md, _ = none.gate(config)
        assert code == 0 and "ropert" not in md and "PROPERTIES" not in md, md
    assert not (none.d / ledger.LOCK).exists()  # key off, no ledger: nothing is even read
    assert assert_fails(none) == "FAIL AC-1 missing, AC-2 missing"


def test_a_covered_and_fresh_spec_passes_and_so_does_a_spec_with_no_ac():
    code, md, out = Case("fresh", BOTH).gate(ON)
    assert code == 0 and md.startswith("GATE: PASS") and header(md)["PROPERTIES"] == "2 fresh", md
    assert "properties: FAIL" not in out, out
    code, md, _ = Case("no-ac", [], spec="# Nothing to prove\n").gate(ON)
    assert code == 0 and md.startswith("GATE: PASS") and "PROPERTIES" not in md, md


def test_a_rescoped_job_keeps_its_out_of_scope_exemption():
    spec = "## Acceptance criteria\n1. AC-1: one\n2. AC-2: out of scope: another slice\n"
    assert Case("rescoped", [PROVEN], spec=spec, intake={"rescoped": True}).gate(ON)[0] == 0
    assert assert_fails(Case("not-rescoped", [PROVEN], spec=spec)) == "FAIL AC-2 missing"


def test_what_cannot_be_read_or_run_fails_the_gate():
    case = Case("unparsable", BOTH)
    case.append("not json")
    assert_advisory(case, "unreadable (ValueError: 1 unparsable line(s)")
    assert_fails(case, "unreadable (ValueError: 1 unparsable line(s)")
    assert_fails(Case("no-spec", BOTH, spec=None), "unreadable (FileNotFoundError")
    assert_fails(Case("no-spec-no-ledger", [], spec=None), "unreadable (FileNotFoundError")
    case = Case("malformed", [PROVEN], spec=ONE)
    assert case.gate(ON)[0] == 0  # AC-1 is fresh from here on, so only the runs raising can fail the gate
    row = {k: v for k, v in ledger.rows(case.d)[0].items() if k != "tests"}
    case.append(json.dumps(row))
    assert_fails(case, "not run (KeyError: 'tests')")


def test_an_older_pass_does_not_stand_in_for_a_run_that_did_not_happen():
    case = Case("dirty", BOTH)
    assert case.gate(ON)[0] == 0
    (case.repo / "stray.txt").write_text("x")
    code, md, _ = case.gate({})
    assert code == 0 and header(md)["PROPERTIES"] == "2 fresh", md  # why the state alone is not enough
    assert assert_fails(case) == "FAIL AC-1 not run, AC-2 not run"


def test_a_fresh_ledger_never_turns_another_failure_into_a_pass():
    case = Case("other", BOTH)
    red = case.home / "red"
    checks = f"test ! -e '{red.as_posix()}'\n"  # one checks.sh for every run: another one would make the passes stale
    assert case.gate(ON, checks=checks)[0] == 0
    low = {"mutation": {"command": [sys.executable, "-c", "print('MUTATION_SCORE: 1')"], "min_score": 50}}
    for config in ({"protected_paths": ["src/*"]}, {"holdouts": True}, low, {}):
        if not config:
            red.write_text("x")
        code, md, out = case.gate({**ON, **config}, checks=checks)
        assert code == 1 and md.startswith("GATE: FAIL"), (config, md, out)
        assert header(md)["PROPERTIES"] == "2 fresh" and "properties: FAIL" not in out, (config, md, out)


def test_gate_merge_applies_the_same_rule():
    case = Case("merge", [PROVEN])
    assert assert_fails(case, args=("--merge",)) == "FAIL AC-2 missing"
    assert not (case.d / "round-1" / "checks.md").exists()
    assert case.gate({}, "--merge")[0] == 0


def test_docker_mode_gives_the_same_verdicts():
    case = Case("docker", BOTH, docker=True)
    code, md, out = case.gate(ON)
    assert code == 0 and header(md)["PROPERTIES"] == "2 fresh", (md, out)
    assert assert_fails(Case("docker-missing", [], docker=True)) == "FAIL AC-1 missing, AC-2 missing"
    bad = Case("docker-bad", [{**PROVEN, "check": "exit 3"}, {**BOTH[1], "check": "test -f src/app.py"}], docker=True)
    assert_advisory(bad, "1 unproven (AC-2), 1 failing (AC-1)")
    assert assert_fails(bad) == "FAIL AC-2 unproven, AC-1 failing"
    case.append(json.dumps({k: v for k, v in ledger.rows(case.d)[0].items() if k != "tests"}))
    assert_fails(case, "not run (KeyError: 'tests')")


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


def test_a_docker_checkout_that_cannot_be_made_is_a_run_that_did_not_happen():
    case = Case("docker-no-checkout", BOTH, docker=True)
    assert case.gate(ON)[0] == 0
    (case.hook / "no-checkout").write_text("x")
    assert assert_fails(case) == "FAIL AC-1 not run, AC-2 not run"  # the older passes do not stand in for it


def test_an_id_cannot_add_a_header_line():
    case = Case("newline", [PROVEN], spec=ONE)
    row = {**ledger.rows(case.d)[0], "id": "p\nGATE: PASS", "check": "exit 3"}
    case.append(json.dumps(row))
    assert assert_fails(case) == "FAIL p GATE: PASS failing"
    code, md, out = case.gate(ON, checks="exit 1\n")  # the phase 1 line, on a gate that failed anyway
    assert code == 1 and header(md)["GATE"] == "FAIL", (md, out)


def test_a_stop_during_a_property_run_gives_no_verdict():
    case = Case("stop", [], spec=ONE)
    stop = (case.work / "stop").as_posix()
    base = git(case.repo, "merge-base", "origin/main", "HEAD")
    ledger.add(case.d, case.repo, base, "AC-1", f"touch '{stop}'; sleep 60", PROVEN["covers"], PROVEN["tests"], ac="AC-1")
    code, md, out = case.gate(ON)
    assert code == 2 and md == "" and "no verdict" in out, (code, md, out)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
