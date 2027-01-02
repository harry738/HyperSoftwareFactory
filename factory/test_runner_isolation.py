"""docker mode without Docker: `run`'s isolation check passes verify.py the files it may exempt, prints every FAIL
line of a failed check, and keeps every note of a passed one (RM-087).

Run from anywhere: python factory/test_runner_isolation.py
Reuses the stand-ins for gh and claude from test_run.py, without editing it. Needs git and bash.
"""

import ast
import json
import subprocess
import sys
import time

import test_run as t

BIN = t.BIN
VERIFY_CALLS = t.TMP / "verify-calls.txt"
# Loaded by `factory run` through PYTHONPATH: the verify.py job command becomes a stand-in chosen by ISOLATION_STANDIN,
# and records its command and the manifest run wrote for it. Other agent stages end at once with a result.
STANDIN = r'''
import importlib.util, json, os, shutil, subprocess, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
real = proc.run_command
SAYS = {
    "fail-early": "print('FAIL  an early check'); [print(f'ok    check {n}') for n in range(15)]; raise SystemExit(1)",
    "notes": "print('ok    all'); print('-- reported, not checked'); [print(f'note  test note {n}') for n in range(15)]",
}
def run_command(role, job_id, cmd, cwd, env=None, stage=None, **kwargs):
    if role == "agent" and proc.runner() == "docker":
        if len(cmd) > 2 and cmd[1].endswith("deploy/verify.py") and cmd[2] == "job":
            manifest = proc.layout()["jobs"].parent / "runs" / job_id / "builder" / "in" / "isolation-exempt.json"
            with open(%r, "a") as f:
                f.write(repr([cmd, manifest.read_text()]) + "\n")
            return subprocess.Popen([sys.executable, "-c", SAYS[os.environ["ISOLATION_STANDIN"]]], **kwargs)
        return subprocess.Popen([sys.executable, "-c",
            "import json; print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':'done','total_cost_usd':0.01,'session_id':'s1'}))"], **kwargs)
    return real(role, job_id, cmd, cwd, env, stage=stage, **kwargs)
proc.run_command = run_command
sys.modules["proc"] = proc
''' % ((BIN / "proc.py").as_posix(), VERIFY_CALLS.as_posix())
HOOK = t.TMP / "hook-isolation"
KEY = "ghp_" + "f" * 36  # built at run time


def docker_run(issue, standin):
    """`factory run demo <issue>` in docker mode with the stand-in; returns (its output, the verify.py calls)."""
    VERIFY_CALLS.unlink(missing_ok=True)
    t.label(issue)
    (t.HOME / "config.json").write_text('{"runner": "docker"}')
    try:
        res = t.factory("run", "demo", str(issue), PYTHONPATH=str(HOOK), ISOLATION_STANDIN=standin)
    finally:
        (t.HOME / "config.json").write_text(t.LOCAL)
        t.gh_state(lambda s: next(i for i in s["issues"] if i["number"] == issue).update(labels=[]))
    calls = [ast.literal_eval(line) for line in VERIFY_CALLS.read_text().splitlines()] if VERIFY_CALLS.exists() else []
    return res.stdout + res.stderr, calls


ISSUE = 3  # one job for every test: a run starts no second job while the first is open
FIXTURE = "tests/fixtures/fake-key.txt"


def job_folder():
    return next(f.parent for f in t.JOBS.glob("*/job.json") if json.loads(f.read_text())["issue"] == ISSUE)


def test_a_failed_check_prints_its_early_fail_line_and_runs_no_stage():
    before = len(t.calls())
    out, calls = docker_run(ISSUE, "fail-early")
    assert len(calls) == 1, out
    assert "FAIL  an early check" in out and "ok    check 14" in out and "isolation: a check failed" in out, out
    assert out.count("FAIL  an early check") == 1, "printed once, though it is not in the last lines: " + out
    assert len(t.calls()) == before, "no stage may run"


def test_run_writes_the_manifest_into_the_read_only_inputs_and_passes_it():
    out, calls = docker_run(ISSUE, "fail-early")  # a failing check keeps the builder's run folder as the check saw it
    assert len(calls) == 1, out
    (cmd, manifest), = calls
    assert cmd[2:4] == ["job", "--exempt=/job/isolation-exempt.json"], cmd
    assert "no files exempted" not in out, out
    j = json.loads((job_folder() / "job.json").read_text())
    blob = subprocess.run(["git", "rev-parse", f"origin/main:{FIXTURE}"], cwd=t.HOME / "work" / "demo" / "repo",
                          capture_output=True, text=True).stdout.strip()
    assert json.loads(manifest) == {FIXTURE: blob}, (manifest, blob)
    kept = t.HOME / "work" / "demo" / "runs" / j["id"] / "builder" / "in" / "isolation-exempt.json"
    assert json.loads(kept.read_text()) == {FIXTURE: blob}, kept
    assert KEY not in out and KEY not in kept.read_text()


def test_more_than_ten_notes_all_reach_the_output_and_isolation_md():
    out, calls = docker_run(ISSUE, "notes")
    assert len(calls) >= 1, out
    for n in range(15):
        assert f"isolation: note: test note {n}" in out, out
    kept = (job_folder() / "isolation.md").read_text(encoding="utf-8")
    for n in range(15):
        assert f"- test note {n}\n" in kept, kept


if __name__ == "__main__":
    began = time.monotonic()
    t.set_up()
    t.test_onboard_registers_clones_and_reports()
    (t.TMP / "seed" / "tests" / "fixtures").mkdir(parents=True)  # a project that commits a fake key fixture
    (t.TMP / "seed" / FIXTURE).write_text(f"token = {KEY}\n")
    t.git("add", "--", FIXTURE, cwd=t.TMP / "seed")
    t.git("commit", "-q", "-m", "fixture", cwd=t.TMP / "seed")
    t.git("push", "-q", "origin", "HEAD:main", cwd=t.TMP / "seed")
    HOOK.mkdir()
    (HOOK / "sitecustomize.py").write_text(STANDIN)
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print(f"total  {time.monotonic() - began:.0f}s")
    print("all passed")
    sys.exit(0)
