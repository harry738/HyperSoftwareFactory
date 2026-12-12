"""RM-111 slice 5b (#396): in docker mode the gate runs each property's check at the head in a checks container on its
clean checkout, and each revert run in its own fresh checkout at runs/<job>/gate/work, with the revert applied by host
git before the container call and the checkout deleted after it, with no host git run in it again. Advisory: the
verdict and exit code never change.

Run from anywhere: python factory/test_gate_properties_docker.py
No model calls, no network, no Docker: a temporary FACTORY_HOME and git repos, and a sitecustomize stand-in that
replaces proc.run_command with a recorder (as factory/test_runner.py does) and logs host git calls and
proc.remove_tree in one ordered event file.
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

TMP = Path(tempfile.mkdtemp(prefix="factory-gate-properties-docker-"))
SPEC = "## Acceptance criteria\n1. AC-1: one\n2. AC-2: two\n"
CHECK = "tests/check.sh"  # sees x = 2 in src/app.py, so it fails with src/app.py reverted
PROVEN = {"id": "AC-1", "ac": "AC-1", "check": f"bash {CHECK}", "covers": ["src/app.py", CHECK], "tests": [CHECK]}

# Every event goes to one file in order: a container call (role, script name, cwd, what src/app.py held and whether
# an earlier container's marker was there), a host git call (argv, cwd) and a remove_tree (path). The stand-in
# container leaves a marker in its checkout, as a builder's code could leave .git/config behind.
HOOK = r'''
import importlib.util, json, subprocess, sys
from pathlib import Path
EVENTS = Path(%r)
def log(**e):
    with EVENTS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(e) + "\n")
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
def run_command(role, job_id, cmd, cwd, env=None, stage=None, values=None, **kwargs):
    app = Path(cwd) / "src" / "app.py"
    log(kind="container", role=role, name=Path(cmd[-1]).name, cwd=str(Path(cwd).resolve()),
        app=app.read_text() if app.exists() else None, marker=(Path(cwd) / "container-was-here").exists())
    (Path(cwd) / "container-was-here").write_text("x")
    return subprocess.Popen([proc.bash(), Path(cmd[-1]).as_posix()], cwd=cwd, env=env, **kwargs)
proc.run_command = run_command
real_remove = proc.remove_tree
def remove_tree(path):
    log(kind="remove", path=str(Path(path).resolve()))
    real_remove(path)
proc.remove_tree = remove_tree
sys.modules["proc"] = proc
real_run = subprocess.run
def run(args, *a, **kw):
    if isinstance(args, (list, tuple)) and args and args[0] == "git":
        log(kind="git", argv=[str(x) for x in args], cwd=str(Path(kw.get("cwd") or ".").resolve()))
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


def gate_case(name, props, checks="exit 0\n", mutation=None, side_base=False):
    """The docker-mode gate on branch `job` (x = 2, plus tests/check.sh) of the engine's clone, with `props` added at
    the merge-base (x = 1). Returns (exit code, checks.md, job dir, events, gate checkout path)."""
    tmp = TMP / name
    home = tmp / "home"
    conf, work = home / "projects" / "demo", home / "work" / "demo"
    d, repo, bare, hook = work / "jobs" / "j1", work / "repo", tmp / "origin.git", tmp / "hook"
    (d / "round-1").mkdir(parents=True)
    conf.mkdir(parents=True)
    hook.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(repo)], check=True, stdout=subprocess.PIPE)
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "fetch", "-q", "origin")
    base = git(repo, "rev-parse", "HEAD")
    if side_base:  # props recorded at a commit on neither the job branch nor origin/main
        git(repo, "checkout", "-q", "-b", "side")
        (repo / "src" / "app.py").write_text("x = 0\n", newline="\n")
        git(repo, "commit", "-q", "-am", "side")
        base = git(repo, "rev-parse", "HEAD")
        git(repo, "checkout", "-q", "main")
    git(repo, "checkout", "-q", "-b", "job")
    (repo / "src" / "app.py").write_text("x = 2\n", newline="\n")
    (repo / "tests").mkdir()
    (repo / CHECK).write_text("grep -q 'x = 2' src/app.py\n", newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    (home / "config.json").write_text(json.dumps({"runner": "docker"}))
    (conf / "config.json").write_text(json.dumps({"base_branch": "main", "protected_paths": ["AGENTS.md"],
                                                  **({"mutation": mutation} if mutation else {})}))
    (conf / "checks.sh").write_text(checks, newline="\n")
    (d / "spec.md").write_text(SPEC, encoding="utf-8")
    (d / "job.json").write_text(json.dumps({"id": "j1", "worktree": str(repo), "round": 1, "branch": "job"}))
    for p in props:
        ledger.add(d, repo, base, p["id"], p["check"], p["covers"], p["tests"], ac=p["ac"])
    events = tmp / "events.jsonl"
    (hook / "sitecustomize.py").write_text(HOOK % (events.as_posix(), (BIN / "proc.py").as_posix()))
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8",
           "PYTHONPATH": str(hook)}
    env.pop("FACTORY_RUNNER", None)
    res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
    md = d / "round-1" / "checks.md"
    log = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines()] if events.exists() else []
    return (res.returncode, md.read_text() if md.exists() else res.stdout + res.stderr, d, log,
            str((work / "runs" / "j1" / "gate" / "work").resolve()))


def results(d):
    return [(r["id"], r["mode"], r["result"]) for r in ledger.rows(d) if r["type"] == "result"]


def inside(cwd, checkout):
    return cwd == checkout or cwd.startswith(checkout + os.sep)


def test_a_docker_head_run_records_a_head_result():
    failing = {**PROVEN, "check": "exit 3"}  # a head fail: no revert run, one head row
    code, md, d, log, checkout = gate_case("head", [failing])
    assert code == 0 and md.startswith("GATE: PASS"), md
    calls = [e for e in log if e["kind"] == "container"]
    assert [(c["role"], c["name"]) for c in calls] == [("checks", "checks.sh"), ("checks", "property.sh")], calls
    assert calls[1]["cwd"] == checkout and calls[1]["app"] == "x = 2\n", calls  # the gate's own checkout, at head
    assert results(d) == [("AC-1", "head", "fail")], results(d)
    assert "Property AC-1: failed with exit 3 at the head" in md and "slice 5b" not in md, md
    assert "\nPROPERTIES: 1 failing (AC-1), 1 missing (AC-2)\n" in md, md


def test_each_revert_run_gets_a_fresh_reverted_checkout_removed_after_with_no_host_git_after_the_call():
    code, md, d, log, checkout = gate_case("revert", [PROVEN, {**PROVEN, "id": "AC-2", "ac": "AC-2"}])
    assert code == 0 and md.startswith("GATE: PASS"), md
    assert results(d) == [("AC-1", "revert", "fail"), ("AC-1", "head", "pass"),
                          ("AC-2", "revert", "fail"), ("AC-2", "head", "pass")], results(d)
    assert "\nPROPERTIES: 2 fresh\n" in md, md
    calls = [i for i, e in enumerate(log) if e["kind"] == "container"]
    names = [log[i]["name"] for i in calls]
    assert names == ["checks.sh", "property.sh", "property.sh", "property.sh", "property.sh"], names
    heads, reverts = calls[1:3], calls[3:]
    assert all(log[i]["app"] == "x = 2\n" for i in heads), [log[i] for i in heads]
    gate_dir = str(Path(checkout).parent)
    first_removal = next(i for i, e in enumerate(log) if e["kind"] == "remove" and i > heads[-1])  # the finally
    assert heads[-1] < first_removal < reverts[0], "head runs on the gate's checkout, reverts after it is removed"
    for i in reverts:
        call = log[i]
        # fresh: built at the mounted path, the revert already applied, no earlier container's marker in it
        assert call["cwd"] == checkout and call["app"] == "x = 1\n" and not call["marker"], call
        before = [e for e in log[first_removal:i] if e["kind"] == "git" and inside(e["cwd"], checkout)]
        assert any(e["argv"][1:3] == ["init", "-q"] for e in before), before
        after = log[i + 1:]
        removal = next(j for j, e in enumerate(after) if e["kind"] == "remove")
        assert after[removal]["path"] == gate_dir, after[removal]
        assert not [e for e in after[:removal] if e["kind"] == "git" and inside(e["cwd"], checkout)], after[:removal]
        # until the next checkout is built from scratch, no host git runs in the path either
        rest = after[removal + 1:]
        nxt = next((j for j, e in enumerate(rest) if e["kind"] == "remove"), len(rest))
        assert not [e for e in rest[:nxt] if e["kind"] == "git" and inside(e["cwd"], checkout)], rest[:nxt]
    assert not Path(gate_dir).exists(), "the last revert checkout was removed"


def test_the_verdict_and_exit_code_are_those_without_properties():
    for checks, want in (("exit 0\n", (0, "GATE: PASS")), ("exit 1\n", (1, "GATE: FAIL"))):
        code, md, _, _, _ = gate_case(f"none-{want[0]}", [], checks=checks)
        assert (code, md.splitlines()[0]) == want and "PROPERTIES" not in md, md
        blind = {**PROVEN, "check": "test -f src/app.py"}  # passes reverted too: stays unproven
        code, md, d, log, _ = gate_case(f"props-{want[0]}", [blind, {**PROVEN, "id": "AC-2", "ac": "AC-2",
                                                                     "check": "exit 3"}], checks=checks)
        assert (code, md.splitlines()[0]) == want, md
        if want[0]:  # checks.sh failed: no property runs, no result rows
            assert results(d) == [] and "Properties: not run: the gate already failed" in md, md
            assert [e["name"] for e in log if e["kind"] == "container"] == ["checks.sh", "checks.sh"], log
        else:
            assert results(d) == [("AC-1", "head", "pass"), ("AC-2", "head", "fail")], results(d)
            assert "the revert run passed too" in md, md


def test_no_head_run_after_a_mutation_run_that_did_not_finish_cleanly():
    for exit_code in (124, 1):  # a timeout or a crash can leave a mutant in the gate's checkout
        mutation = {"command": ["bash", "-c", f"echo 'x = 9' > src/app.py; exit {exit_code}"], "min_score": 0}
        code, md, d, log, _ = gate_case(f"mutant-{exit_code}", [PROVEN], mutation=mutation)
        assert code == 1 and md.startswith("GATE: FAIL"), md
        assert [e["name"] for e in log if e["kind"] == "container"] == ["checks.sh", "mutation.sh"], log
        assert results(d) == [], results(d)
        assert "Properties: not run: the mutation run may have left the checkout changed" in md, md


def test_no_revert_result_when_the_merge_base_is_not_in_the_fresh_checkout():
    code, md, d, log, _ = gate_case("side-base", [PROVEN], side_base=True)
    assert code == 0 and md.startswith("GATE: PASS"), md
    assert results(d) == [("AC-1", "head", "pass")], results(d)  # no false revert fail from a checkout that lacks it
    assert "is not in the fresh checkout" in md, md


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
