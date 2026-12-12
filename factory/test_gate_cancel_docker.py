"""RM-004 in docker mode: a cancelled or timed-out gate kills its checks container through the launcher.

The gate's checks.sh runs in a job container: proc.run_command starts the launcher client (proc.launch), the gate's
finish kills that client's process tree, and the launcher, seeing the caller hang up, runs `docker kill` and
`docker rm -f` on the container. This runs that chain end to end with a real launcher on a temporary Unix socket and a
stand-in for the docker command (the FACTORY_DOCKER pattern of factory/test_launcher.py). No real Docker, network or
model calls. Docker mode's control always runs on Linux, so where there is no AF_UNIX, or on Windows, it skips.

Run from anywhere: python factory/test_gate_cancel_docker.py
"""

import importlib.machinery
import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if os.name == "nt" or not hasattr(socket, "AF_UNIX"):
    print("skip  factory/test_gate_cancel_docker.py: docker mode's launcher needs a Unix socket (Linux)")
    sys.exit(0)

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
from testgit import run_git  # noqa: E402  (setup_home below needs it at import)
TMP = Path(tempfile.mkdtemp(prefix="gate-cancel-docker-"))
HOME, PROJECT, JOB = TMP / "home", "demo", "001-x"
WORK = HOME / "work" / PROJECT
RECORD, PIDS, SOCK = TMP / "docker.jsonl", TMP / "pids", TMP / "launcher.sock"
FAKE_DOCKER = TMP / "fake_docker.py"
# The stand-in appends each call's argv to RECORD. `run` of a checks container writes its pid under PIDS and stays up
# until `kill <name>` kills it; any other `run` (the gate's setup.sh) prints a line and exits 0. ps, network and rm
# print nothing.
FAKE_DOCKER.write_text(r'''
import json, os, signal, sys, time
from pathlib import Path
argv = sys.argv[1:]
with open(os.environ["FAKE_DOCKER_RECORD"], "a") as f:
    f.write(json.dumps(argv) + "\n")
pids = Path(os.environ["FAKE_DOCKER_PIDS"])
if argv[:1] == ["run"]:
    name = argv[argv.index("--name") + 1]
    if "-checks-" not in name:
        print("setup ran", flush=True)
        sys.exit(0)
    pids.mkdir(exist_ok=True)
    (pids / name).write_text(str(os.getpid()))
    print("checks started", flush=True)
    while True:
        time.sleep(1)
elif argv[:1] == ["kill"]:
    pid = pids / argv[1]
    if pid.exists():
        try:
            os.kill(int(pid.read_text()), signal.SIGKILL)
        except ProcessLookupError:
            pass
''')
CONFIG = {"base_branch": "main", "protected_paths": ["AGENTS.md"], "stage_timeout_minutes": 60}


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res


def setup_home():
    """A docker-mode factory home: runner "docker", a project with checks.sh and setup.sh, and the engine's clone
    holding origin/main and the job's branch, as `job` imports it."""
    conf, jobs, bare, repo = HOME / "projects" / PROJECT, WORK / "jobs", TMP / "origin.git", WORK / "repo"
    conf.mkdir(parents=True)
    (jobs / JOB / "round-1").mkdir(parents=True)
    (HOME / "config.json").write_text(json.dumps({"runner": "docker"}))
    (conf / "config.json").write_text(json.dumps(CONFIG))
    (conf / "checks.sh").write_text("echo checks\n")
    (conf / "setup.sh").write_text("echo setup\n")
    run_git(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
    run_git(["git", "clone", "-q", str(bare), str(repo)])
    (repo / "README.md").write_text("hello\n")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "checkout", "-q", "-b", f"factory/{JOB}")
    (repo / "app.txt").write_text("feature\n")
    git(repo, "add", "app.txt")
    git(repo, "commit", "-q", "-m", "change")
    (jobs / JOB / "job.json").write_text(json.dumps(
        {"id": JOB, "worktree": str(WORK / "worktrees" / JOB), "round": 1, "branch": f"factory/{JOB}"}))


setup_home()
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT=PROJECT, FACTORY_LAUNCHER=str(SOCK),
                  FACTORY_DOCKER=f"{Path(sys.executable).as_posix()} {FAKE_DOCKER.as_posix()}",
                  FAKE_DOCKER_RECORD=str(RECORD), FAKE_DOCKER_PIDS=str(PIDS), PYTHONIOENCODING="utf-8")
import proc  # noqa: E402  (BIN is on the path)


def calls():
    return [json.loads(line) for line in RECORD.read_text().splitlines()] if RECORD.exists() else []


def checks_containers():
    return [c[c.index("--name") + 1] for c in calls() if c[:1] == ["run"] and "-checks-" in c[c.index("--name") + 1]]


def wait_for(what, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := what():
            return found
        time.sleep(0.1)
    return what()


def alive(pid):
    """True while the process runs; a zombie waiting for its parent's wait counts as gone."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        return state not in ("Z", "X")
    except (OSError, IndexError):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True


def killed(name):
    """The stand-in was told `kill <name>` and `rm -f <name>`."""
    seen = calls()
    return ["kill", name] in seen and ["rm", "-f", name] in seen


def load_gate():
    loader = importlib.machinery.SourceFileLoader("gate", str(BIN / "gate"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("gate", loader))
    loader.exec_module(module)
    return module


def test_a_stopped_gate_kills_its_checks_container_and_leaves_nothing():
    stop = WORK / "stop"
    gate = subprocess.Popen([sys.executable, str(BIN / "gate"), JOB], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    try:
        names = wait_for(checks_containers)
        assert names, f"no checks container started; docker calls: {calls()}"
        name = names[0]
        assert name.startswith(f"factory-{PROJECT}-{JOB}-checks-"), name
        assert wait_for(lambda: (PIDS / name).exists()), "the checks container never came up"
        pid = int((PIDS / name).read_text())
        stop.write_text("")
        out, err = gate.communicate(timeout=30)
    finally:
        if gate.poll() is None:
            gate.kill()
        stop.unlink(missing_ok=True)
    # 1: exit 2, no verdict
    assert gate.returncode == 2, (gate.returncode, out, err)
    assert "stop file" in err and "no verdict" in err, err
    assert not (WORK / "jobs" / JOB / "round-1" / "checks.md").exists(), "a cancelled gate wrote a verdict"
    # 2: the launcher killed and removed the container, and its process is gone within 10 seconds
    assert wait_for(lambda: killed(name), 10), f"no kill/rm -f for {name}; docker calls: {calls()}"
    running = lambda: [n for n in checks_containers() if alive(int((PIDS / n).read_text()))]  # noqa: E731
    assert wait_for(lambda: not running(), 10), f"stand-in containers still running: {running()}"
    assert not alive(pid)
    # 3: the gate's clean checkout and its setup's cache are gone
    assert not (WORK / "runs" / JOB / "gate").exists(), "runs/<job>/gate is still there"
    assert not (WORK / "caches" / "gate" / JOB).exists(), "caches/gate/<job> is still there"
    assert any("-setup-gate-" in c[c.index("--name") + 1] for c in calls() if c[:1] == ["run"]), \
        "the gate's setup.sh did not run, so its cache was never made"


def test_a_timed_out_docker_gate_kills_its_checks_container():
    gate = load_gate()
    assert gate.DOCKER, "the central config's runner is docker"
    gate.TIMEOUT = 2
    before = set(checks_containers())
    (WORK / "runs" / JOB / "gate" / "work").mkdir(parents=True, exist_ok=True)  # the launcher mounts it for checks
    def too_long(*_):
        raise AssertionError("run_checks still running after 60 s with a 2 s TIMEOUT: the timeout path is broken")
    signal.signal(signal.SIGALRM, too_long)
    signal.alarm(60)  # the stand-in container never exits: if the timeout breaks, fail here instead of hanging CI
    try:
        code, log, seconds, _ = gate.run_checks(TMP, values=gate.NO_CACHE, job_id=JOB, script=gate.CHECKS)
    finally:
        signal.alarm(0)
    assert code == gate.TIMED_OUT == 124, (code, log)
    assert "ran past" in log and seconds < 30, (log, seconds)
    names = [n for n in checks_containers() if n not in before]
    assert len(names) == 1 and names[0].startswith(f"factory-{PROJECT}-{JOB}-checks-"), names
    assert wait_for(lambda: killed(names[0]), 10), f"no kill/rm -f for {names[0]}; docker calls: {calls()}"
    pid = int((PIDS / names[0]).read_text())
    assert wait_for(lambda: not alive(pid), 10), f"the timed-out checks container (pid {pid}) is still running"
    proc.remove_tree(WORK / "runs" / JOB / "gate")


if __name__ == "__main__":
    log = (TMP / "launcher.log").open("w")
    launcher = subprocess.Popen([sys.executable, str(BIN / "launcher"), str(SOCK)], stdout=log,
                                stderr=subprocess.STDOUT, start_new_session=True)
    try:
        assert wait_for(SOCK.exists), f"the launcher did not start: {(TMP / 'launcher.log').read_text()}"
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
    finally:
        proc.kill_tree(launcher.pid)
        launcher.wait()
        log.close()
    print("all passed")
