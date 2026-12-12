"""The mutation command in docker mode (RM-090, slice 3): the gate runs it on its clean checkout as a generated
mutation.sh, launched as a `checks` run with checks.sh's values, before the checkout is deleted.

As in factory/test_runner.py, a sitecustomize stand-in replaces proc.run_command: it records each call (role, values,
the script's text, the launcher request's env) and runs [bash, script] locally in cwd. No model, network or Docker.

Run from anywhere: python factory/test_mutation_docker.py
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="mutation-docker-"))
HOME, JOB = TMP / "home", "001-x"
WORK = HOME / "work" / "demo"
RECORDS, HOOK = TMP / "records", TMP / "hook"
HOOK.mkdir()
(HOOK / "sitecustomize.py").write_text(r'''
import importlib.util, json, os, subprocess, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
def run_command(role, job_id, cmd, cwd, env=None, stage=None, values=None, **kwargs):
    folder = Path(%r)
    folder.mkdir(exist_ok=True)
    script = Path(cmd[-1])
    (folder / ("%%020d-%%d.json" %% (time.time_ns(), os.getpid()))).write_text(json.dumps({
        "role": role, "stage": stage, "job": job_id, "values": values, "name": script.name,
        "script": script.read_text(encoding="utf-8"),
        "request_env": proc.launch_request(stage or role, job_id, ["bash", "/job/" + script.name])["env"]}))
    return subprocess.Popen([proc.bash(), script.as_posix()], cwd=cwd, env=env, **kwargs)
proc.run_command = run_command
sys.modules["proc"] = proc
''' % ((BIN / "proc.py").as_posix(), RECORDS.as_posix()))
ARG = "a b'c\"d"
CONF = HOME / "projects" / "demo"


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout


def set_up():
    """A docker-mode home whose engine clone holds origin/main and the job's branch, as `job` imports it."""
    bare, repo = TMP / "origin.git", WORK / "repo"
    CONF.mkdir(parents=True)
    (WORK / "jobs" / JOB / "round-1").mkdir(parents=True)
    (HOME / "config.json").write_text(json.dumps({"runner": "docker"}))
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(repo)], check=True, stdout=subprocess.PIPE)
    (repo / "app.txt").write_bytes(b"a\nb\nc\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "checkout", "-q", "-b", f"factory/{JOB}")
    (repo / "app.txt").write_bytes(b"a\nB\nc\nd\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "change")
    (WORK / "jobs" / JOB / "job.json").write_text(json.dumps(
        {"id": JOB, "worktree": str(WORK / "worktrees" / JOB), "round": 1, "branch": f"factory/{JOB}"}))


def gate(score, checks="exit 0\n", merge=False):
    """Run the docker-mode gate with a stand-in mutation command that saves its argument and its lines file and
    prints `score`. Returns (result, checks.md, records, saved argument or None, saved lines or None)."""
    for f in [*RECORDS.glob("*.json"), TMP / "arg.txt", TMP / "lines.json"]:
        f.unlink(missing_ok=True)
    command = ["bash", "-c", 'printf %s "$1" > "$2"; cp "$FACTORY_MUTATION_LINES" "$3"; echo "MUTATION_SCORE: $4"',
               "x", ARG, (TMP / "arg.txt").as_posix(), (TMP / "lines.json").as_posix(), str(score)]
    (CONF / "config.json").write_text(json.dumps({"base_branch": "main", "protected_paths": ["AGENTS.md"],
                                                  "mutation": {"command": command, "min_score": 80}}))
    (CONF / "checks.sh").write_text(checks, newline="\n")
    res = subprocess.run([sys.executable, str(BIN / "gate"), JOB, *(["--merge"] if merge else [])],
                         capture_output=True, text=True,
                         env={**os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "demo",
                              "PYTHONPATH": str(HOOK), "PYTHONIOENCODING": "utf-8"})
    name = "merge-checks" if merge else "checks"
    md = WORK / "jobs" / JOB / "round-1" / f"{name}.md"
    made = [json.loads(f.read_text()) for f in sorted(RECORDS.glob("*.json"))]
    read = lambda p: p.read_text(encoding="utf-8") if p.exists() else None  # noqa: E731
    return res, md.read_text() if md.exists() else "", made, read(TMP / "arg.txt"), read(TMP / "lines.json")


def test_a_passing_score_runs_as_a_checks_run_with_checks_values():
    res, md, made, arg, lines = gate(90)
    assert res.returncode == 0, res.stdout + res.stderr
    assert md.startswith("GATE: PASS\n") and "\nMUTATION: 90.0 (minimum 80, command exit 0)\n" in md, md
    assert "MUTATION_LINES: 2 lines in 1 files\n" in md and "MUTATION_LINES_SHA256: " in md, md
    checks = [r for r in made if r["name"] != "mutation.sh"]
    mutation = [r for r in made if r["name"] == "mutation.sh"]
    assert len(mutation) == 1 and checks, made
    run = mutation[0]
    assert run["role"] == "checks" and run["stage"] is None and run["job"] == JOB, run
    assert run["values"] == checks[0]["values"] and run["values"]["FACTORY_GATE"] == "1", made
    assert run["request_env"] == {}, run
    assert "'a b'\"'\"'c\"d'" in run["script"] and run["script"].rstrip().splitlines()[-1].startswith("exec bash -c"), run
    assert "mktemp /tmp/" in run["script"] and "export FACTORY_MUTATION_LINES=" in run["script"], run
    assert arg == ARG, arg
    data = json.loads(lines)
    assert data["lines"] == {"app.txt": [2, 4]} and data["version"] == 1, data
    assert data["commit"] == git(WORK / "repo", "rev-parse", f"factory/{JOB}").strip(), data
    log = WORK / "jobs" / JOB / "round-1" / "checks-mutation.log"
    assert "MUTATION_SCORE: 90" in log.read_text(), log.read_text()
    assert (WORK / "jobs" / JOB / "round-1" / "checks-mutation-lines.json").exists()
    sha = hashlib.sha256((TMP / "lines.json").read_bytes()).hexdigest()  # the command read what was recorded
    assert f"\nMUTATION_LINES_SHA256: {sha}\n" in md, md
    assert not (WORK / "runs" / JOB / "gate").exists(), "the clean checkout goes, pass or fail"


def test_a_low_score_fails_the_gate():
    res, md, made, _, _ = gate(50)
    assert res.returncode == 1 and md.startswith("GATE: FAIL\n"), res.stdout + res.stderr + md
    assert "\nMUTATION: 50.0 (minimum 80, command exit 0)\n" in md, md


def test_merge_gate_runs_it_too():
    res, md, made, _, _ = gate(90, merge=True)
    assert res.returncode == 0 and md.startswith("GATE: PASS\n") and "\nMUTATION: 90.0" in md, res.stderr + md
    assert any(r["name"] == "mutation.sh" for r in made), made
    assert (WORK / "jobs" / JOB / "round-1" / "merge-checks-mutation.log").exists()


def test_no_mutation_run_when_checks_fail():
    res, md, made, arg, _ = gate(90, checks="exit 1\n")
    assert res.returncode == 1 and md.startswith("GATE: FAIL\n"), res.stdout + res.stderr + md
    assert "\nMUTATION: not run (minimum 80)\n" in md, md
    assert made and not any(r["name"] == "mutation.sh" for r in made) and arg is None, made


if __name__ == "__main__":
    set_up()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
