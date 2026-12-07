"""Unseen holdout checks (RM-070): with config.json `holdouts` on, the gate runs the job folder's holdouts.sh after
checks.sh passes, a failing or missing one fails the gate, and no stage's inputs ever carry it.

Run from anywhere: python factory/test_holdouts.py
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


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env, check=True)


def gate_on(tmp, holdouts, script, checks="exit 0\n"):
    """Run the gate on a one-commit branch with config.json `holdouts` and the job's holdouts.sh `script` (None: no
    file). Returns (exit code, checks.md, round-1 folder)."""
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
    (clone / "app.txt").write_text("feature\n")
    git(clone, "add", "app.txt")
    git(clone, "commit", "-q", "-m", "change")
    config = {"base_branch": "main", "protected_paths": ["AGENTS.md"]}
    if holdouts is not None:
        config["holdouts"] = holdouts
    (conf / "config.json").write_text(json.dumps(config))
    (conf / "checks.sh").write_text(checks, newline="\n")
    if script is not None:
        (jobs / "j1" / "holdouts.sh").write_text(script, newline="\n")
    (jobs / "j1" / "job.json").write_text(json.dumps({"id": "j1", "worktree": str(clone), "round": 1, "branch": "job"}))
    env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8"}
    res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
    md = jobs / "j1" / "round-1" / "checks.md"
    return res.returncode, md.read_text() if md.exists() else res.stdout + res.stderr, jobs / "j1" / "round-1"


def test_holdouts_on_is_any_value_but_missing_null_or_false():
    assert not proc.holdouts_on({}) and not proc.holdouts_on({"holdouts": None})
    assert not proc.holdouts_on({"holdouts": False})
    assert proc.holdouts_on({"holdouts": True}) and proc.holdouts_on({"holdouts": "yes"}), "a typo tightens"
    assert proc.holdouts_on({"holdouts": 0}) and proc.holdouts_on({"holdouts": 0.0}), "0 is not false"


def test_the_gate_runs_the_holdouts_after_checks_and_a_failing_one_fails_it():
    with tempfile.TemporaryDirectory(prefix="holdouts-") as d:
        code, md, rnd = gate_on(Path(d), True, "grep -q feature app.txt && echo AC-1 held\n")
        assert code == 0 and md.startswith("GATE: PASS") and "- Holdouts: passed" in md, md
        assert "AC-1 held" in (rnd.parent / "holdouts" / "round-1-holdouts.log").read_text()
    with tempfile.TemporaryDirectory(prefix="holdouts-") as d:
        code, md, rnd = gate_on(Path(d), True, "echo AC-2 broken; exit 3\n")
        assert code == 1 and md.startswith("GATE: FAIL") and "Holdouts: failed with exit 3" in md, md
        assert "AC-2 broken" in (rnd.parent / "holdouts" / "round-1-holdouts.log").read_text()
        # the round folder goes to later stages: no holdout output in it, and checks.md names no log
        assert not list(rnd.glob("*holdouts*")) and "holdouts.log" not in md, md
        inputs, _ = proc.stage_folders(rnd.parent, "builder")
        leaked = [p for p in inputs.rglob("*") if p.is_file() and "AC-2" in p.read_text(errors="ignore")]
        assert not leaked and (inputs / "round-1" / "checks.md").exists(), leaked
    with tempfile.TemporaryDirectory(prefix="holdouts-") as d:  # checks.sh failed: the holdouts do not run
        code, md, rnd = gate_on(Path(d), True, "echo ran > ran.txt\n", checks="exit 1\n")
        assert code == 1 and "Holdouts: not run" in md and not (rnd.parent / "holdouts").exists(), md


def test_a_missing_holdouts_file_fails_the_gate_closed_and_holdouts_off_ignores_it():
    with tempfile.TemporaryDirectory(prefix="holdouts-") as d:
        code, md, _ = gate_on(Path(d), True, None)
        assert code == 1 and md.startswith("GATE: FAIL") and "Holdouts: failed" in md, md
    with tempfile.TemporaryDirectory(prefix="holdouts-") as d:
        code, md, rnd = gate_on(Path(d), None, "exit 1\n")
        assert code == 0 and md.startswith("GATE: PASS") and "Holdouts" not in md, md


def test_no_stage_input_carries_the_holdouts():
    with tempfile.TemporaryDirectory(prefix="holdouts-") as d:
        job = Path(d) / "work" / "demo" / "jobs" / "j1"
        job.mkdir(parents=True)
        for name in ("spec.md", "holdouts.sh"):
            (job / name).write_text("x\n")
        for role in ("builder", "reviewer-code"):
            inputs, _ = proc.stage_folders(job, role)
            assert (inputs / "spec.md").exists() and not (inputs / "holdouts.sh").exists(), role


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
