"""Agent stages, checks.sh and setup.sh start only through proc.run_command, and `runner` in
$FACTORY_HOME/config.json picks how: "local" runs them on this machine, and "docker" sends agent stages to the launcher.

Run from anywhere: python factory/test_runner.py
Reuses the stand-ins for gh and claude from test_run.py, without editing it. Needs git and bash.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import test_run as t

BIN = t.BIN
RECORDS = t.TMP / "run-commands"
HOOK = t.TMP / "hook"
# Loaded by every Python process started with HOOK on PYTHONPATH, before its script runs: the engine scripts
# then import this wrapped proc instead of their own copy, so each call is recorded and still goes through.
SITECUSTOMIZE = r'''
import importlib.util, json, os, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
real = proc.run_command
def run_command(role, job_id, *args, **kwargs):
    folder = Path(%r)
    folder.mkdir(exist_ok=True)
    (folder / ("%%020d-%%d.json" %% (time.time_ns(), os.getpid()))).write_text(json.dumps({"role": role, "job": job_id}))
    return real(role, job_id, *args, **kwargs)
proc.run_command = run_command
sys.modules["proc"] = proc
''' % ((BIN / "proc.py").as_posix(), RECORDS.as_posix())


def records():
    return [json.loads(f.read_text()) for f in sorted(RECORDS.glob("*.json"))]


def python(code, home, *args):
    """Run code that imports factory/bin/proc.py, with FACTORY_HOME set to home."""
    return subprocess.run([sys.executable, "-c", code, *args], capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": str(BIN), "FACTORY_HOME": str(home)})


def test_all_three_roles_go_through_run_command_in_one_job():
    t.test_onboard_registers_clones_and_reports()
    HOOK.mkdir()
    (HOOK / "sitecustomize.py").write_text(SITECUSTOMIZE)
    res = t.factory("run", "demo", PYTHONPATH=str(HOOK))
    assert res.returncode == 0, res.stdout + res.stderr
    j = t.job(1)
    assert j["stage"] == "needs-human" and j["pr"] == 10, j  # where test_run.py's first run ends
    made = records()
    roles = {r["role"] for r in made}
    assert {"agent", "checks", "setup"} <= roles, made
    assert all(r["job"] == j["id"] for r in made), made
    assert sum(r["role"] == "agent" for r in made) == len(t.calls()) == 5, (made, len(t.calls()))
    assert (t.HOME / "setup-ran.txt").read_text().split() == ["ran"], "setup.sh should run once"


def test_run_gate_and_job_start_work_only_through_run_command():
    run, gate, job = ((BIN / name).read_text(encoding="utf-8") for name in ("run", "gate", "job"))
    assert "Popen" not in run
    for name, source in (("gate", gate), ("job", job)):
        assert "subprocess.run([bash()" not in source and "subprocess.run([proc.bash()" not in source, name
    assert 'proc.run_command("agent"' in run and 'proc.run_command("checks"' in gate
    assert 'proc.run_command("setup"' in job


def test_gate_and_job_wait_only_through_proc_communicate():
    job = (BIN / "job").read_text(encoding="utf-8")
    assert "p.communicate(" not in job
    assert job.count("proc.communicate(p") == job.count("proc.run_command(")
    # The gate waits through its finish(), which polls so the stop file and the timeout can cancel the run, and
    # kills the run's tree, as proc.communicate does, if waiting fails any other way.
    gate = (BIN / "gate").read_text(encoding="utf-8")
    body = gate.split("def finish(p, name):", 1)[1].split("\ndef ", 1)[0]
    assert gate.count("p.communicate(") == body.count("p.communicate(") == 2
    assert "except BaseException:" in body and "proc.kill_tree(p.pid)" in body
    assert gate.count("= finish(p, ") == gate.count("proc.run_command(")


def test_communicate_stops_the_child_and_its_children_when_waiting_fails():
    sys.path.insert(0, str(BIN))
    import proc
    beat = Path(tempfile.mkdtemp()) / "beat"
    grandchild = f"import time\nfor _ in range(600):\n    open({str(beat)!r}, 'a').write('.')\n    time.sleep(0.1)\n"
    child = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {grandchild!r}]); time.sleep(60)"
    p = subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=not proc.WINDOWS)  # kill_tree's POSIX condition
    deadline = time.monotonic() + 20
    while not beat.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert beat.exists(), "the grandchild did not start"
    try:
        proc.communicate(p, timeout=1)
        raise AssertionError("communicate returned instead of raising")
    except subprocess.TimeoutExpired:
        pass
    assert p.wait(timeout=10) is not None
    time.sleep(1)
    size = beat.stat().st_size
    time.sleep(1)
    assert beat.stat().st_size == size, "the grandchild is still running"


def test_an_unknown_role_starts_nothing():
    made = t.TMP / "made-by-unknown-role.txt"
    code = ("import sys, proc; proc.run_command('build', 'job-1', "
            "[sys.executable, '-c', 'open(sys.argv[1], \"w\")', sys.argv[1]], '.')")
    res = python(code, t.TMP / "no-such-home", made.as_posix())
    assert res.returncode != 0 and "'build'" in res.stderr and "agent, checks, setup" in res.stderr, res.stderr
    time.sleep(1)
    assert not made.exists(), "a refused role must start nothing"


def test_runner_is_local_by_default_and_refuses_anything_else():
    home = Path(tempfile.mkdtemp(prefix="factory-runner-test-"))
    conf, code = home / "config.json", "import proc; print(proc.runner())"
    for content in (None, '{"other": 1}', '{"runner": "local"}'):
        if content is not None:
            conf.write_text(content)
        res = python(code, home)
        assert res.returncode == 0 and res.stdout.strip() == "local", (content, res.stdout + res.stderr)
    conf.write_text('{"runner": "docker"}')
    res = python(code, home)
    assert res.returncode == 0 and res.stdout.strip() == "docker", res.stdout + res.stderr
    conf.write_text('{"runner": "podman"}')
    res = python(code, home)
    assert res.returncode != 0 and not res.stdout, res.stdout
    assert "runner" in res.stderr and "podman" in res.stderr and str(conf) in res.stderr, res.stderr
    for content in ("runner: docker", '["local"]', '{"runner": 5}'):
        conf.write_text(content)
        res = python(code, home)
        assert res.returncode != 0 and not res.stdout and str(conf) in res.stderr, (content, res.stdout + res.stderr)


def test_an_unsupported_runner_refuses_the_run():
    t.label(2)
    jobs = {f: f.read_bytes() for f in t.JOBS.glob("*/job.json")}
    before = len(t.calls())
    (t.HOME / "config.json").write_text('{"runner": "podman"}')
    try:
        res = t.factory("run", "demo")
        out = res.stdout + res.stderr
        assert res.returncode != 0, out
        assert "runner" in out and "podman" in out and str(t.HOME / "config.json") in out, out
        assert not list(t.JOBS.glob("002-*")) and len(t.calls()) == before, "the run must not start"
        assert {f: f.read_bytes() for f in t.JOBS.glob("*/job.json")} == jobs, "no job changes"
    finally:
        (t.HOME / "config.json").write_text(t.LOCAL)
        t.gh_state(lambda s: s["issues"][1].update(labels=[]))


def test_a_run_without_a_runner_is_refused_and_says_how_to_set_it():
    """No central config.json, or one without `runner` (a misspelled key too), used to run agents on this machine
    with no isolation and say nothing."""
    t.label(2)
    before, conf = len(t.calls()), t.HOME / "config.json"
    try:
        for content in (None, "{}", '{"Runner": "docker"}'):
            conf.unlink(missing_ok=True)
            if content is not None:
                conf.write_text(content)
            res = t.factory("run", "demo")
            out = res.stdout + res.stderr
            assert res.returncode != 0 and '"runner"' in out and str(conf) in out, (content, out)
            assert not list(t.JOBS.glob("002-*")) and len(t.calls()) == before, "the run must not start"
        rows = {r["id"]: r for r in json.loads(t.factory("check", "demo", "--json").stdout)}
        assert not rows["runner"]["ok"] and str(conf) in rows["runner"]["fix"], rows["runner"]
        for value in ('"dokcer"', "null"):  # a run refuses these too, so readiness must not pass them (#657 review)
            conf.write_text('{"runner": %s}' % value)
            res = t.factory("run", "demo")
            assert res.returncode != 0 and value in res.stdout + res.stderr, (value, res.stdout + res.stderr)
            rows = {r["id"]: r for r in json.loads(t.factory("check", "demo", "--json").stdout)}
            assert not rows["runner"]["ok"] and value in rows["runner"]["fix"], (value, rows["runner"])
    finally:
        conf.write_text(t.LOCAL)
        t.gh_state(lambda s: s["issues"][1].update(labels=[]))


def test_an_unsupported_runner_refuses_a_direct_checks_run():
    checks = (t.CONF / "checks.sh").read_text()
    ran = t.TMP / "checks-ran.txt"
    (t.CONF / "checks.sh").write_text(f'#!/usr/bin/env bash\ntouch "{ran.as_posix()}"\n')
    (t.HOME / "config.json").write_text('{"runner": "podman"}')
    try:
        res = subprocess.run([sys.executable, str(BIN / "gate"), "--checks"], cwd=t.job(1)["worktree"],
                             env=t.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
        assert res.returncode != 0 and "runner" in res.stdout + res.stderr, res.stdout + res.stderr
        assert not ran.exists(), "checks.sh must not run"
    finally:
        (t.HOME / "config.json").write_text(t.LOCAL)
        (t.CONF / "checks.sh").write_text(checks)


# Docker mode without Docker: the launcher's client is replaced, and the isolation check in the job container fails.
FAILING_CHECK = r'''
import importlib.util, subprocess, sys
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
real = proc.run_command
def run_command(role, job_id, cmd, cwd, env=None, stage=None, **kwargs):
    if role == "agent" and proc.runner() == "docker":
        assert stage == "builder" and cmd[1].endswith("deploy/verify.py") and cmd[2] == "job", (stage, cmd)
        return subprocess.Popen([sys.executable, "-c", "print('FAIL  no Docker socket'); raise SystemExit(1)"], **kwargs)
    return real(role, job_id, cmd, cwd, env, stage=stage, **kwargs)
proc.run_command = run_command
sys.modules["proc"] = proc
''' % (BIN / "proc.py").as_posix()


def test_a_failing_isolation_check_stops_the_run_before_any_stage():
    hook = t.TMP / "hook-failing-check"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(FAILING_CHECK)
    t.label(3)
    before = len(t.calls())
    (t.HOME / "config.json").write_text('{"runner": "docker"}')
    try:
        res = t.factory("run", "demo", PYTHONPATH=str(hook))
        out = res.stdout + res.stderr
        assert res.returncode != 0, out
        assert "FAIL  no Docker socket" in out and "isolation: a check failed" in out, out
        assert len(t.calls()) == before, "no stage may run"
        made = [j for j in t.JOBS.glob("*/job.json") if json.loads(j.read_text())["issue"] == 3]
        assert len(made) == 1 and json.loads(made[0].read_text())["stage"] == "intake", made
        assert not (made[0].parent / "intake.md").exists()
    finally:
        (t.HOME / "config.json").write_text(t.LOCAL)
        t.gh_state(lambda s: s["issues"][2].update(labels=[]))


# Docker mode without Docker: verify passes and records every agent command `run` launches.
NOTE_STAGES = r'''
import importlib.util, subprocess, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
real = proc.run_command
def run_command(role, job_id, cmd, cwd, env=None, stage=None, **kwargs):
    if role == "agent" and proc.runner() == "docker":
        if len(cmd) > 2 and cmd[1].endswith("deploy/verify.py") and cmd[2] == "job":
            return subprocess.Popen([sys.executable, "-c", "print('ok    all'); print('note  test note')"], **kwargs)
        with open(%r, "a") as f:
            f.write(repr(cmd) + "\n")
        return subprocess.Popen([sys.executable, "-c",
            "import json; print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':'done','total_cost_usd':0.01,'session_id':'s1'}))"], **kwargs)
    return real(role, job_id, cmd, cwd, env, stage=stage, **kwargs)
proc.run_command = run_command
sys.modules["proc"] = proc
''' % ((BIN / "proc.py").as_posix(), (t.TMP / "noted-stages.txt").as_posix())


def test_docker_mode_pins_the_model_route_in_settings():
    import ast
    sys.path.insert(0, str(BIN))
    import proc
    hook = t.TMP / "hook-note-stages"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(NOTE_STAGES)
    (t.TMP / "noted-stages.txt").unlink(missing_ok=True)
    t.label(3)
    (t.HOME / "config.json").write_text('{"runner": "docker"}')
    try:
        res = t.factory("run", "demo", "3", PYTHONPATH=str(hook))
        out = res.stdout + res.stderr
        assert "isolation: note: test note" in out, out
        stages = [ast.literal_eval(line) for line in (t.TMP / "noted-stages.txt").read_text().splitlines()]
        assert stages and all(c[c.index("--setting-sources") + 1] == "project" for c in stages), stages
        for c in stages:
            pinned = json.loads(c[c.index("--settings") + 1])["env"]
            assert "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB" not in pinned, pinned
            assert "BASH_MAX_TIMEOUT_MS" in pinned, pinned
            assert all(pinned.get(k) == v for k, v in proc.LOGIN_ROUTE.items()), pinned
            assert pinned["ANTHROPIC_BASE_URL"] == proc.MODEL_PROXY and pinned["NODE_TLS_REJECT_UNAUTHORIZED"] == "1"
    finally:
        (t.HOME / "config.json").write_text(t.LOCAL)
        t.gh_state(lambda s: s["issues"][2].update(labels=[]))


# Docker mode without Docker: each run_command call is recorded with the command it sent to the launcher's client.
RECORD_LAUNCH = r'''
import importlib.util, json, os, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("proc", %r)
proc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proc)
real = proc.run_command
def run_command(role, job_id, *args, **kwargs):
    p = real(role, job_id, *args, **kwargs)
    folder = Path(%r)
    folder.mkdir(exist_ok=True)
    (folder / ("%%020d-%%d.json" %% (time.time_ns(), os.getpid()))).write_text(json.dumps(
        {"role": role, "args": [str(a) for a in p.args]}))
    return p
proc.run_command = run_command
sys.modules["proc"] = proc
''' % ((BIN / "proc.py").as_posix(), (t.TMP / "launches").as_posix())


def test_the_gate_cache_off_values_reach_the_checks_container():
    hook = t.TMP / "hook-launches"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(RECORD_LAUNCH)
    before = json.loads((t.CONF / "config.json").read_text())
    t.config(gate_env={"MY_CACHE": "off"})
    (t.HOME / "config.json").write_text('{"runner": "docker"}')
    setup = (t.CONF / "setup.sh").read_text()

    def gate():
        for f in (t.TMP / "launches").glob("*.json"):
            f.unlink()
        res = subprocess.run([sys.executable, str(BIN / "gate"), t.job(1)["id"]], capture_output=True, text=True,
                             env=t.env(FACTORY_PROJECT="demo", PYTHONPATH=str(hook),
                                       FACTORY_LAUNCHER=str(t.TMP / "no-such.sock")))
        made = [json.loads(f.read_text()) for f in sorted((t.TMP / "launches").glob("*.json"))]
        assert made, res.stdout + res.stderr
        return made

    try:
        # The gate's setup.sh runs first, on its clean checkout, with no values; with no launcher it fails, and the
        # gate does not run checks.sh.
        made = gate()
        assert [(r["role"], r["args"][2:5]) for r in made] == [("setup", ["launch", "setup-gate", t.job(1)["id"]])], made
        assert json.loads(made[0]["args"][5]) == ["env", "bash", "/job/setup.sh"], made
        (t.CONF / "setup.sh").unlink()
        for r in gate():  # the first run and the gate's retry, both through the launcher's client
            assert r["role"] == "checks" and r["args"][2:5] == ["launch", "checks", t.job(1)["id"]], r
            assert json.loads(r["args"][5]) == ["env", "FACTORY_GATE=1", "TURBO_FORCE=true", "NX_SKIP_NX_CACHE=true",
                                                "MY_CACHE=off", "bash", "/job/checks.sh"], r
    finally:
        (t.CONF / "setup.sh").write_text(setup)
        (t.HOME / "config.json").write_text(t.LOCAL)
        (t.CONF / "config.json").write_text(json.dumps(before))


if __name__ == "__main__":
    began = time.monotonic()
    t.set_up()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print(f"total  {time.monotonic() - began:.0f}s")
    print("all passed")
