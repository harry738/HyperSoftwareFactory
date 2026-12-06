"""Mutation testing at the gate (RM-090, first slice): config.json `mutation` runs a command once checks.sh passes,
checks.md records its score, and the gate fails below `min_score`. Off when missing; an invalid block fails closed.
A stand-in command prints the score, so no mutation tool is needed.

Run from anywhere: python factory/test_mutation_gate.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc


def test_mutation_problem():
    ok = proc.mutation_problem
    assert ok(None) is None, "a missing block is valid: off"
    assert ok({"command": ["mutmut", "run"], "min_score": 80}) is None and ok({"command": ["x"], "min_score": 0.5}) is None
    shape = "mutation: give it as an object with exactly the keys command and min_score"
    for bad in ([], "x", {}, {"command": ["x"]}, {"command": ["x"], "min_score": 1, "extra": 1}):
        assert ok(bad) == shape, bad
    for bad in ("mutmut run", [], ["x", ""], ["x", 3]):
        assert ok({"command": bad, "min_score": 1}) == "mutation: command: give it as a list of non-empty strings", bad
    for bad in (True, "80", -1, 101, None):
        assert ok({"command": ["x"], "min_score": bad}) == "mutation: min_score: give it as a number from 0 to 100", bad


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env, check=True)


def gate_with(mutation, checks="exit 0\n", runner=None):
    """Run the gate on a one-commit branch with `mutation` as config.json's block. (exit code, checks.md or output)."""
    with tempfile.TemporaryDirectory(prefix="mutation-") as d:
        tmp = Path(d)
        home, bare, clone = tmp / "home", tmp / "origin.git", tmp / "clone"
        conf, jobs = home / "projects" / "demo", home / "work" / "demo" / "jobs"
        (jobs / "j1" / "round-1").mkdir(parents=True)
        conf.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True, capture_output=True)
        (clone / "README.md").write_text("hello\n")
        git(clone, "add", "README.md")
        git(clone, "commit", "-q", "-m", "init")
        git(clone, "push", "-q", "origin", "HEAD:main")
        git(clone, "checkout", "-q", "-b", "job")
        (clone / "app.py").write_text("x = 1\n")
        git(clone, "add", "app.py")
        git(clone, "commit", "-q", "-m", "change")
        config = {"base_branch": "main", "protected_paths": ["AGENTS.md"]}
        if mutation is not None:
            config["mutation"] = mutation
        (conf / "config.json").write_text(json.dumps(config))
        if runner:
            (home / "config.json").write_text(json.dumps({"runner": runner}))
        (conf / "checks.sh").write_text(checks, newline="\n")
        (jobs / "j1" / "job.json").write_text(json.dumps({"id": "j1", "worktree": str(clone), "round": 1, "branch": "job"}))
        env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
        env.pop("FACTORY_RUNNER", None)
        res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
        md = jobs / "j1" / "round-1" / "checks.md"
        return res.returncode, md.read_text() if md.exists() else res.stdout + res.stderr


def prints(text, code=0):
    return [sys.executable, "-c", f"import sys; print({text!r}); sys.exit({code})"]


def test_the_score_is_recorded_and_a_low_score_fails_the_gate():
    code, md = gate_with({"command": prints("killed 17 of 20\nMUTATION_SCORE: 85"), "min_score": 80})
    assert code == 0 and md.startswith("GATE: PASS") and "\nMUTATION: 85.0 (minimum 80, command exit 0)\n" in md, md
    code, md = gate_with({"command": prints("MUTATION_SCORE: 85"), "min_score": 90})
    assert code == 1 and md.startswith("GATE: FAIL") and "MUTATION: 85.0 (minimum 90" in md, md


def test_no_score_or_a_failed_command_fails_the_gate():
    for command in (prints("all mutants survived"), prints("MUTATION_SCORE: 99", 3), ["no-such-mutation-tool-x"]):
        code, md = gate_with({"command": command, "min_score": 0})
        assert code == 1 and md.startswith("GATE: FAIL") and "MUTATION: no score" in md, (command, md)


def test_the_last_score_wins_across_both_streams():
    both = [sys.executable, "-c", "import sys; sys.stderr.write('MUTATION_SCORE: 100\\n'); sys.stderr.flush(); "
            "print('MUTATION_SCORE: 10', flush=True)"]
    code, md = gate_with({"command": both, "min_score": 80})
    assert code == 1 and "MUTATION: 10.0 (minimum 80" in md, md


def test_failed_checks_skip_the_mutation_command():
    code, md = gate_with({"command": prints("MUTATION_SCORE: 100"), "min_score": 0}, checks="exit 1\n")
    assert code == 1 and "MUTATION: not run" in md, md


def test_off_by_default_and_an_invalid_block_fails_closed():
    code, md = gate_with(None)
    assert code == 0 and md.startswith("GATE: PASS") and "MUTATION" not in md, md
    code, out = gate_with({"command": "mutmut run", "min_score": 80})
    assert code == 2 and "mutation: command: give it as a list of non-empty strings" in out, out


def test_docker_mode_fails_closed():
    code, out = gate_with({"command": prints("MUTATION_SCORE: 100"), "min_score": 0}, runner="docker")
    assert code == 2 and "local mode only" in out, out


def test_a_command_that_leaves_the_tree_dirty_fails_the_gate():
    edit = [sys.executable, "-c", "open('app.py', 'w').write('x = 2\\n'); print('MUTATION_SCORE: 100')"]
    code, md = gate_with({"command": edit, "min_score": 0})
    assert code == 1 and md.startswith("GATE: FAIL") and "MUTATION: no score" in md, md
    assert "not clean" in md and "changed files: app.py" in md, md


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
