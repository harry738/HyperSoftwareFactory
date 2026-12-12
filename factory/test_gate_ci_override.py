"""CI judges a local failure outside the change (#472): the gate passes a checks.sh failure only when every failing
test file is named from the log, none is in the branch's changed files, and every required CI check on the PR
concluded success for the exact head commit. Anything else fails as before.

Run from anywhere: python factory/test_gate_ci_override.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"

# a stand-in gh: `pr view` prints {"headRefOid": head}, `pr checks` prints the checks, from state.json beside it
GH = r'''import json, sys
from pathlib import Path
state = json.loads((Path(__file__).parent / "state.json").read_text())
a = sys.argv[1:]
if a[:2] == ["pr", "view"]:
    print(json.dumps({"headRefOid": state["head"]}))
elif a[:2] == ["pr", "checks"] and "--required" in a:
    print(json.dumps(state["checks"]))
else:
    sys.exit(f"unexpected gh {a}")
'''
FAIL_IN_A = "echo '== tests/test_a.py'; echo ok; echo '== tests/test_b.py'; echo 'AssertionError: boom'; exit 1\n"
GREEN = [{"name": "test (ubuntu-latest)", "bucket": "pass", "state": "SUCCESS",
          "link": "https://github.com/o/r/actions/runs/111/job/1"},
         {"name": "test (windows-latest)", "bucket": "pass", "state": "SUCCESS",
          "link": "https://github.com/o/r/actions/runs/222/job/2"}]


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {' '.join(args)} failed: {res.stderr}"
    return res.stdout.strip()


def gate(checks, ci=GREEN, head=None, touch=(), holdouts=None, pr=7):
    """Run the gate on a branch that adds app.txt and the `touch` files, with checks.sh `checks` and a stand-in gh
    reporting `ci` for PR `pr` whose head is `head` (None: the branch's commit). Returns (exit code, checks.md)."""
    with tempfile.TemporaryDirectory(prefix="ci-override-") as d:
        tmp = Path(d)
        home, bare, clone = tmp / "home", tmp / "origin.git", tmp / "clone"
        conf, jobs = home / "projects" / "demo", home / "work" / "demo" / "jobs"
        (jobs / "j1" / "round-1").mkdir(parents=True)
        conf.mkdir(parents=True)
        git(tmp, "init", "-q", "--bare", "-b", "main", str(bare))
        git(tmp, "clone", "-q", str(bare), str(clone))
        (clone / "tests").mkdir()
        for name in ("README.md", "tests/test_a.py", "tests/test_b.py"):
            (clone / name).write_text("x\n")
        git(clone, "add", ".")
        git(clone, "commit", "-q", "-m", "init")
        git(clone, "push", "-q", "origin", "HEAD:main")
        git(clone, "checkout", "-q", "-b", "job")
        for name in ("app.txt", *touch):
            (clone / name).write_text("changed\n")
        git(clone, "add", ".")
        git(clone, "commit", "-q", "-m", "change")
        commit = git(clone, "rev-parse", "HEAD")
        config = {"base_branch": "main", "protected_paths": ["AGENTS.md"]}
        if holdouts is not None:
            config["holdouts"] = True
            (jobs / "j1" / "holdouts.sh").write_text(holdouts, newline="\n")
        (conf / "config.json").write_text(json.dumps(config))
        (conf / "checks.sh").write_text(checks, newline="\n")
        (jobs / "j1" / "job.json").write_text(json.dumps(
            {"id": "j1", "worktree": str(clone), "round": 1, "branch": "job", "pr": pr}))
        (tmp / "gh.py").write_text(GH)
        (tmp / "state.json").write_text(json.dumps({"head": head or commit, "checks": ci}))
        env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8",
               "FACTORY_GH": f"'{Path(sys.executable).as_posix()}' '{(tmp / 'gh.py').as_posix()}'"}
        res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
        md = jobs / "j1" / "round-1" / "checks.md"
        return res.returncode, (md.read_text() if md.exists() else res.stdout + res.stderr), commit


def header(md):
    return dict(line.split(": ", 1) for line in md.split("\n\n", 1)[0].splitlines())


def test_an_untouched_failing_test_passes_when_required_ci_is_green_on_the_head():
    code, md, commit = gate(FAIL_IN_A)
    assert code == 0 and md.startswith("GATE: PASS"), md
    got = json.loads(header(md)["LOCAL_FAIL_OVERRIDDEN_BY_CI"])
    assert got == {"commit": commit, "files": ["tests/test_b.py"], "runs": ["111", "222"],
                   "checks": ["test (ubuntu-latest)", "test (windows-latest)"]}, got
    assert "overridden by required CI green" in md, md


def test_refused_when_the_branch_touches_the_failing_test():
    code, md, _ = gate(FAIL_IN_A, touch=("tests/test_b.py",))
    assert code == 1 and md.startswith("GATE: FAIL") and "LOCAL_FAIL_OVERRIDDEN_BY_CI" not in md, md
    assert "CI override refused: the branch changes the failing tests/test_b.py" in md, md
    code, md, _ = gate(FAIL_IN_A, touch=("tests/test_a.py",))  # a passing test the branch touched does not matter
    assert code == 0 and md.startswith("GATE: PASS"), md


def test_refused_when_ci_is_pending_red_cancelled_missing_or_for_another_commit():
    for ci, why in [([{**GREEN[0]}, {**GREEN[1], "bucket": "pending", "state": "IN_PROGRESS"}], "not green"),
                    ([GREEN[0], {**GREEN[1], "bucket": "fail", "state": "FAILURE"}], "not green"),
                    ([GREEN[0], {**GREEN[1], "bucket": "cancel", "state": "CANCELLED"}], "not green"),
                    ([GREEN[0], {**GREEN[1], "bucket": "skipping", "state": "SKIPPED"}], "not green"),
                    ([], "no required CI checks")]:
        code, md, _ = gate(FAIL_IN_A, ci=ci)
        assert code == 1 and md.startswith("GATE: FAIL") and f"CI override refused: " in md and why in md, md
    code, md, _ = gate(FAIL_IN_A, head="f" * 40)
    assert code == 1 and "CI override refused: PR #7's head is not" in md, md
    code, md, _ = gate(FAIL_IN_A, pr=None)
    assert code == 1 and "CI override refused: the job has no PR" in md, md


def test_refused_when_no_failing_test_file_can_be_named():
    for checks in ["echo 'lint: 3 problems'; exit 1\n",  # no test.sh header at all
                   "echo '== tests/test_a.py'; echo 'all test files passed (others)'; echo lint failed; exit 1\n"]:
        code, md, _ = gate(checks)
        assert code == 1 and "CI override refused: a failing test file could not be named" in md, md


def test_a_failing_holdout_is_never_overridden():
    code, md, _ = gate(FAIL_IN_A, holdouts="exit 3\n")
    assert code == 1 and md.startswith("GATE: FAIL") and "HOLDOUTS: FAIL (exit 3)" in md, md
    assert "LOCAL_FAIL_OVERRIDDEN_BY_CI" not in header(md), md
    code, md, _ = gate(FAIL_IN_A, holdouts="exit 0\n")
    assert code == 0 and "HOLDOUTS: PASS" in md, md


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
