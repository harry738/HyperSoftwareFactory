"""CI judges a local failure outside the change (#472): the gate passes a checks.sh failure only when it and its retry
each fail in a test file named, with checks.sh's exit code, on test.sh's last line, no such file nor scripts/test.sh
is in the branch's changed files, and every required and every GitHub Actions CI check on the PR, and each Actions run
as a whole, concluded success for the exact head commit. Anything else fails as before.

Run from anywhere: python factory/test_gate_ci_override.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"

# a stand-in gh, from state.json beside it: `pr view` prints the next of "heads", `pr checks --required` "checks",
# `pr checks` "every" (checks plus a skipped non-Actions check), `run view <id>` "runs"[id] (default: completed with
# success on "commit"); it exits "exit", and 3 when not run in the repo. With "polls", the n-th CI read (a
# `--required` call and the `pr checks` after it) gets polls[n]'s "checks" (and "every": those plus the review) and
# "exit" instead, the last one repeating
GH = r'''import json, sys
from pathlib import Path
here = Path(__file__).parent
state = json.loads((here / "state.json").read_text())
if Path.cwd().resolve() != Path(state["cwd"]).resolve():
    sys.exit(3)
a = sys.argv[1:]
if a[:2] == ["pr", "view"]:
    n = int((here / "views").read_text()) if (here / "views").exists() else 0
    (here / "views").write_text(str(n + 1))
    print(json.dumps({"headRefOid": state["heads"][min(n, len(state["heads"]) - 1)]}))
elif a[:2] == ["pr", "checks"]:
    if state.get("polls"):
        n = int((here / "reads").read_text()) if (here / "reads").exists() else 0
        if "--required" in a:
            (here / "reads").write_text(str(n + 1))
        else:
            n -= 1
        state.update(state["polls"][min(n, len(state["polls"]) - 1)])
        state["every"] = [*state["checks"], state["review"]]
    print(json.dumps(state["checks"] if "--required" in a else state["every"]))
    sys.exit(state["exit"])
elif a[:2] == ["run", "view"]:
    print(json.dumps(state["runs"].get(a[2], {"status": "completed", "conclusion": "success",
                                              "headSha": state["commit"]})))
else:
    sys.exit(f"unexpected gh {a}")
'''
# checks.sh as scripts/test.sh fails: the file's own output, then test.sh's line naming it, last, on stderr.
# Attempt 1 fails in tests/test_b.py, the retry in tests/test_c.py (the flake: a different one each time).
FLAKE = ('n=$(cat "$CI_TEST_RUNS" 2>/dev/null || echo 0); echo $((n + 1)) > "$CI_TEST_RUNS"\n'
         'f=tests/test_b.py; [ "$n" = 0 ] || f=tests/test_c.py\n'
         "echo '== tests/test_a.py'; echo ok; echo \"== $f\"; echo 'AssertionError: boom' >&2\n")
FLAKY_FAIL = FLAKE + 'echo "test.sh: FAILED $f (exit 1)" >&2; exit 1\n'
SKIPPED_REVIEW = {"name": "CodeRabbit", "bucket": "skipping", "state": "SKIPPED", "link": "https://coderabbit.ai/x"}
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


def gate(checks, ci=GREEN, every=None, heads=None, touch=(), holdouts=None, pr=7, gh_exit=0, flaky_policy=None,
         runs=None, polls=None, wait=0):
    """Run the gate on a branch that adds app.txt and the `touch` files, with checks.sh `checks` and a stand-in gh
    reporting `ci` as required and `every` (default: `ci` plus a skipped review app) for PR `pr`, whose head reads
    as `heads` in turn ("COMMIT", the default: the branch's commit), or, read by read, `polls` (see GH); the gate waits
    up to `wait` minutes for pending CI. Returns (exit code, checks.md, commit)."""
    with tempfile.TemporaryDirectory(prefix="ci-override-") as d:
        tmp = Path(d)
        home, bare = tmp / "home", tmp / "origin.git"
        conf, jobs = home / "projects" / "demo", home / "work" / "demo" / "jobs"
        clone = home / "work" / "demo" / "repo"  # the project's repo, where gh must run
        (jobs / "j1" / "round-1").mkdir(parents=True)
        conf.mkdir(parents=True)
        git(tmp, "init", "-q", "--bare", "-b", "main", str(bare))
        git(tmp, "clone", "-q", str(bare), str(clone))
        (clone / "tests").mkdir()
        (clone / "scripts").mkdir()
        for name in ("README.md", "scripts/test.sh", "tests/test_a.py", "tests/test_b.py", "tests/test_c.py"):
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
        config = {"base_branch": "main", "repo": bare.as_posix(), "protected_paths": ["AGENTS.md"], "ci_override_wait_minutes": wait}
        if flaky_policy:
            config["flaky_policy"] = flaky_policy
        if holdouts is not None:
            config["holdouts"] = True
            (jobs / "j1" / "holdouts.sh").write_text(holdouts, newline="\n")
        (conf / "config.json").write_text(json.dumps(config))
        (conf / "checks.sh").write_text(checks, newline="\n")
        (jobs / "j1" / "job.json").write_text(json.dumps(
            {"id": "j1", "worktree": str(clone), "round": 1, "branch": "job", "pr": pr}))
        (tmp / "gh.py").write_text(GH)
        heads = [commit if h == "COMMIT" else h for h in heads or ["COMMIT"]]
        (tmp / "state.json").write_text(json.dumps({"heads": heads, "checks": ci, "exit": gh_exit,
                                                    "every": every if every is not None else [*ci, SKIPPED_REVIEW],
                                                    "cwd": str(clone), "commit": commit, "polls": polls,
                                                    "review": SKIPPED_REVIEW, "runs": {
                                                        k: v and {**v, "headSha": commit if v["headSha"] == "COMMIT"
                                                                  else v["headSha"]} for k, v in (runs or {}).items()}}))
        env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8",
               "CI_TEST_RUNS": (tmp / "runs").as_posix(), "FACTORY_CI_POLL_SECONDS": "0.05",
               "FACTORY_GH": f"'{Path(sys.executable).as_posix()}' '{(tmp / 'gh.py').as_posix()}'"}
        res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True,
                             cwd=tmp, timeout=120)  # not the repo: gh must still run there
        md = jobs / "j1" / "round-1" / "checks.md"
        return res.returncode, (md.read_text() if md.exists() else res.stdout + res.stderr), commit


def header(md):
    return dict(line.split(": ", 1) for line in md.split("\n\n", 1)[0].splitlines())


def test_an_untouched_failing_test_passes_when_required_ci_is_green_on_the_head():
    code, md, commit = gate(FLAKY_FAIL)
    assert code == 0 and md.startswith("GATE: PASS"), md
    got = json.loads(header(md)["LOCAL_FAIL_OVERRIDDEN_BY_CI"])
    assert got == {"commit": commit, "files": ["tests/test_b.py", "tests/test_c.py"], "runs": ["111", "222"],
                   "checks": ["test (ubuntu-latest)", "test (windows-latest)"]}, got
    assert "overridden by required CI green" in md, md


def test_refused_when_the_branch_touches_the_failing_test_or_the_runner():
    code, md, _ = gate(FLAKY_FAIL, touch=("tests/test_b.py",))
    assert code == 1 and md.startswith("GATE: FAIL") and "LOCAL_FAIL_OVERRIDDEN_BY_CI" not in md, md
    assert "CI override refused: the branch changes tests/test_b.py" in md, md
    code, md, _ = gate(FLAKY_FAIL, touch=("scripts/test.sh",))
    assert code == 1 and "CI override refused: the branch changes scripts/test.sh" in md, md
    code, md, _ = gate(FLAKY_FAIL, touch=("tests/test_a.py",))  # a passing test the branch touched does not matter
    assert code == 0 and md.startswith("GATE: PASS"), md


def test_a_touched_failing_test_cannot_blame_another_file_by_printing_its_name():
    # the touched test prints test.sh-shaped lines for an untouched file; test.sh's own line comes last and wins
    forged = FLAKE + ("echo '== tests/test_a.py' >&2; echo 'test.sh: FAILED tests/test_a.py (exit 1)' >&2\n"
                      'echo "test.sh: FAILED $f (exit 1)" >&2; exit 1\n')
    code, md, _ = gate(forged, touch=("tests/test_b.py",))
    assert code == 1 and "CI override refused: the branch changes tests/test_b.py" in md, md


def test_refused_when_ci_is_pending_red_cancelled_skipped_missing_or_for_another_commit():
    for ci, why in [([{**GREEN[0]}, {**GREEN[1], "bucket": "pending", "state": "IN_PROGRESS"}], "not green"),
                    ([GREEN[0], {**GREEN[1], "bucket": "fail", "state": "FAILURE"}], "not green"),
                    ([GREEN[0], {**GREEN[1], "bucket": "cancel", "state": "CANCELLED"}], "not green"),
                    ([GREEN[0], {**GREEN[1], "bucket": "skipping", "state": "SKIPPED"}], "not green"),
                    ([], "no required CI checks")]:
        code, md, _ = gate(FLAKY_FAIL, ci=ci)
        assert code == 1 and md.startswith("GATE: FAIL") and "CI override refused: " in md and why in md, md
    # a docs-only PR: the required summary checks pass, but the Actions test legs were skipped
    leg = {"name": "test (ubuntu-latest, others)", "bucket": "skipping", "state": "SKIPPED",
           "link": "https://github.com/o/r/actions/runs/111/job/3"}
    code, md, _ = gate(FLAKY_FAIL, every=[*GREEN, leg])
    assert code == 1 and "CI not green on" in md and "test (ubuntu-latest, others)" in md, md
    code, md, _ = gate(FLAKY_FAIL, gh_exit=4)  # gh failed: nothing to judge
    assert code == 1 and "CI override refused: no required CI checks" in md, md
    code, md, _ = gate(FLAKY_FAIL, heads=["f" * 40])
    assert code == 1 and "CI override refused: PR #7's head is not" in md, md
    code, md, _ = gate(FLAKY_FAIL, pr=None)
    assert code == 1 and "CI override refused: the job has no PR" in md, md


PENDING = [GREEN[0], {**GREEN[1], "bucket": "pending", "state": "IN_PROGRESS"}]


def test_pending_ci_on_the_head_is_waited_for_then_judged():
    # gh exits 8 while a check is pending; the gate reads again until it is green
    code, md, commit = gate(FLAKY_FAIL, polls=[{"checks": PENDING, "exit": 8}] * 2 + [{"checks": GREEN, "exit": 0}],
                            wait=1)
    assert code == 0 and md.startswith("GATE: PASS"), md
    assert json.loads(header(md)["LOCAL_FAIL_OVERRIDDEN_BY_CI"])["commit"] == commit, md
    red = [GREEN[0], {**GREEN[1], "bucket": "fail", "state": "FAILURE"}]
    code, md, _ = gate(FLAKY_FAIL, polls=[{"checks": PENDING, "exit": 8}, {"checks": red, "exit": 1}], wait=1)
    assert code == 1 and "CI override refused: CI not green on" in md and "after waiting" not in md, md
    # the head moves during the wait: the next read (two head reads per CI read) stops it at once
    code, md, _ = gate(FLAKY_FAIL, polls=[{"checks": PENDING, "exit": 8}, {"checks": GREEN, "exit": 0}],
                       heads=["COMMIT", "COMMIT", "f" * 40], wait=1)
    assert code == 1 and "CI override refused: PR #7's head is not" in md, md
    # a run still in progress with every listed check green is waited for too, and the bound ends the wait
    code, md, _ = gate(FLAKY_FAIL, polls=[{"checks": PENDING, "exit": 8}], wait=0.01)
    assert code == 1 and "CI override refused: CI not green on" in md and "after waiting 0.01 min" in md, md
    code, md, _ = gate(FLAKY_FAIL, runs={"222": {"status": "in_progress", "conclusion": "", "headSha": "COMMIT"}},
                       wait=0.01)
    assert code == 1 and "CI run 222 not completed with success" in md and "after waiting 0.01 min" in md, md
    # NaN, Infinity (json.dumps writes both) and a bound past the cap wait for nothing, not forever
    for bad in (float("nan"), float("inf"), 1e308, 241):
        code, md, _ = gate(FLAKY_FAIL, polls=[{"checks": PENDING, "exit": 8}], wait=bad)
        assert code == 1 and "CI override refused: CI not green on" in md and "after waiting" not in md, (bad, md)
    # a run that completed with failure is not waited for
    code, md, _ = gate(FLAKY_FAIL, runs={"222": {"status": "completed", "conclusion": "failure", "headSha": "COMMIT"}},
                       wait=1)
    assert code == 1 and "CI run 222 not completed" in md and "after waiting" not in md, md


def test_refused_when_the_head_moves_while_the_checks_are_read():
    code, md, _ = gate(FLAKY_FAIL, heads=["COMMIT", "f" * 40])
    assert code == 1 and "CI override refused: PR #7's head moved off" in md, md


def test_refused_when_no_failing_test_file_can_be_named():
    for checks in ["echo 'lint: 3 problems'; exit 1\n",  # no test.sh line at all
                   "echo 'test.sh: FAILED tests/test_b.py (exit 1)' >&2; echo 'lint failed' >&2; exit 1\n",  # not last
                   "echo 'test.sh: FAILED tests/test_zz.py (exit 1)' >&2; exit 1\n"]:  # no such file at the commit
        code, md, _ = gate(checks)
        assert code == 1 and "CI override refused: a failing test file could not be named" in md, md


def test_both_runs_failing_in_the_same_untouched_file_is_still_ci_s_to_judge():
    code, md, _ = gate("echo 'test.sh: FAILED tests/test_b.py (exit 1)' >&2; exit 1\n")
    assert code == 0 and md.startswith("GATE: PASS"), md
    assert json.loads(header(md)["LOCAL_FAIL_OVERRIDDEN_BY_CI"])["files"] == ["tests/test_b.py"], md


def test_refused_when_a_later_step_failed_after_test_sh():
    # checks.sh without set -e: a stdout-only step after test.sh failed comes after its line in the one pipe
    code, md, _ = gate(FLAKE + 'echo "test.sh: FAILED $f (exit 1)" >&2\necho "app.py:1: E999 lint"; exit 1\n')
    assert code == 1 and "CI override refused: a failing test file could not be named" in md, md
    # a silent step: the exit code test.sh named is not checks.sh's
    code, md, _ = gate(FLAKE + 'echo "test.sh: FAILED $f (exit 1)" >&2\nexit 2\n')
    assert code == 1 and "CI override refused: a failing test file could not be named" in md, md


def test_refused_while_a_run_has_a_required_job_not_yet_created():
    # the windows summary has not been created: every check listed is green, but its run is still in progress
    every = [GREEN[0], {**GREEN[1], "name": "test (windows-latest, others)"}]
    code, md, _ = gate(FLAKY_FAIL, ci=[GREEN[0]], every=every,
                       runs={"222": {"status": "in_progress", "conclusion": "", "headSha": "COMMIT"}})
    assert code == 1 and "CI override refused: CI run 222 not completed with success" in md, md
    for run in [{"status": "completed", "conclusion": "failure", "headSha": "COMMIT"},
                {"status": "completed", "conclusion": "success", "headSha": "f" * 40}, None]:
        code, md, _ = gate(FLAKY_FAIL, runs={"111": run})
        assert code == 1 and "CI override refused: CI run 111 not completed with success" in md, md


def test_a_fail_then_pass_is_still_flaky_policys():
    once = 'n=$(cat "$CI_TEST_RUNS" 2>/dev/null || echo 0); echo 1 > "$CI_TEST_RUNS"; [ "$n" = 1 ] && exit 0\n'
    code, md, _ = gate(once + "echo 'test.sh: FAILED tests/test_b.py (exit 1)' >&2; exit 1\n")
    assert code == 1 and md.startswith("GATE: FAIL\nFLAKY: yes") and "CI override" not in md, md
    code, md, _ = gate(once + "echo 'test.sh: FAILED tests/test_b.py (exit 1)' >&2; exit 1\n", flaky_policy="pass")
    assert code == 0 and md.startswith("GATE: PASS\nFLAKY: yes") and "CI override" not in md, md


def test_a_failing_holdout_is_never_overridden():
    code, md, _ = gate(FLAKY_FAIL, holdouts="exit 3\n")
    assert code == 1 and md.startswith("GATE: FAIL") and "HOLDOUTS: FAIL (exit 3)" in md, md
    assert "LOCAL_FAIL_OVERRIDDEN_BY_CI" not in header(md), md
    code, md, _ = gate(FLAKY_FAIL, holdouts="exit 0\n")
    assert code == 0 and "HOLDOUTS: PASS" in md, md


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
