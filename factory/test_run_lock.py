"""One run at a time per project: `factory run` and each run of `factory loop` hold work/<project>/run.lock,
and a second run for the same project is refused while one is in progress. Then the loop under control's
container settings, where Docker answers.

Run from anywhere: python factory/test_run_lock.py
Needs no network, token or gh: gh and claude are stand-ins that fail. The Docker part runs only where a Linux
Docker engine answers (`docker info`) and the python:3.14-slim-bookworm image is present or can be pulled;
elsewhere it prints a skip line.
"""

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-run-lock-test-"))
HOME = TMP / "home"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

REFUSED = "a run for demo is already in progress"
(HOME / "projects" / "demo").mkdir(parents=True)
(HOME / "projects" / "demo" / "config.json").write_text(json.dumps({"repo": "example/demo"}))
(HOME / "config.json").write_text('{"runner": "local"}')
(HOME / "work" / "demo").mkdir(parents=True)
FAIL = shlex.join([Path(sys.executable).as_posix(), "-c", "raise SystemExit(3)"])
ENV = {**{k: v for k, v in os.environ.items()
          if k not in ("GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")},
       "FACTORY_HOME": str(HOME), "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL, "PYTHONUTF8": "1"}


def factory(*args, timeout=120):
    return subprocess.run([sys.executable, str(BIN / "factory"), *args], env=ENV, capture_output=True, text=True,
                          timeout=timeout, stdin=subprocess.DEVNULL)


def held():
    """The run lock, taken the way `factory run` takes it."""
    f = (HOME / "work" / "demo" / "run.lock").open("w")
    assert proc.try_lock(f), "the run lock was already held"
    return f


def test_a_second_run_is_refused_while_one_is_in_progress():
    with held():
        for args in (["run", "demo"], ["run", "demo", "7"]):
            res = factory(*args)
            assert res.returncode == 1 and REFUSED in res.stderr, (args, res.stdout + res.stderr)
            assert not res.stdout, res.stdout  # refused before run started
    res = factory("run", "demo")  # free again: the run starts (and fails on the stand-in gh)
    assert REFUSED not in res.stderr, res.stdout + res.stderr
    res = factory("run", "nope")
    assert res.returncode != 0 and "no project 'nope'" in res.stderr, res.stdout + res.stderr
    assert not (HOME / "work" / "nope").exists(), "a refused project got a work folder"


def test_a_lock_dies_with_its_holder():
    """A run that is killed leaves no stale lock: the next run is not refused."""
    holder = subprocess.Popen([sys.executable, "-c", (
        "import sys, time; sys.path.insert(0, sys.argv[1]); import proc\n"
        "f = open(sys.argv[2], 'w'); assert proc.try_lock(f); print('held', flush=True); time.sleep(600)"),
        str(BIN), str(HOME / "work" / "demo" / "run.lock")], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        res = factory("run", "demo")
        assert res.returncode == 1 and REFUSED in res.stderr, res.stdout + res.stderr
    finally:
        holder.kill()
        holder.wait()
    res = factory("run", "demo")
    assert REFUSED not in res.stderr, res.stdout + res.stderr


def test_killing_only_factory_leaves_the_lock_with_the_run():
    """Off Windows the run child holds the lock too: a second run is refused while the first run's child is alive,
    even after its `factory` process was killed alone."""
    if proc.WINDOWS:
        print("skip  killing only factory: msvcrt locks are not inherited on Windows", flush=True)
        return
    copy, started = TMP / "bin", TMP / "started"
    shutil.copytree(BIN, copy, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "run").write_text(f"import pathlib, time\npathlib.Path({str(started)!r}).touch()\ntime.sleep(600)\n")
    first = subprocess.Popen([sys.executable, str(copy / "factory"), "run", "demo"], env=ENV,
                             stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not started.exists():
            assert first.poll() is None and time.monotonic() < deadline, "the stand-in run did not start"
            time.sleep(0.1)
        first.kill()
        first.wait()
        res = factory("run", "demo")
        assert res.returncode == 1 and REFUSED in res.stderr, res.stdout + res.stderr
    finally:
        try:
            os.killpg(first.pid, signal.SIGKILL)  # the orphaned run child
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 30
    while REFUSED in (res := factory("run", "demo")).stderr:
        assert time.monotonic() < deadline, "the lock outlived the run child"
        time.sleep(0.2)


def test_the_loop_takes_the_lock_for_each_run_and_stops_on_its_stop_file():
    stop, log = HOME / "work" / "demo" / "stop", TMP / "loop.log"
    with held(), open(log, "w") as out:
        loop = subprocess.Popen([sys.executable, str(BIN / "factory"), "loop", "demo", "--every", "1"],
                                env=ENV, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 60
            while "loop: run 2 ended" not in log.read_text():
                assert loop.poll() is None and time.monotonic() < deadline, "no second run:\n" + log.read_text()
                time.sleep(0.2)
            stop.touch()
            code = loop.wait(timeout=10)
        finally:
            if loop.poll() is None:
                loop.kill()
                loop.wait()
            stop.unlink(missing_ok=True)
    text = log.read_text()
    assert code == 0 and "loop: stop file found, stopping" in text, text
    assert text.count(REFUSED) >= 2 and "loop: run 1 ended" in text and ", exit 1" in text, text


def docker_answers():
    try:
        info = subprocess.run(["docker", "info", "--format", "{{.OSType}}"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return info.returncode == 0 and info.stdout.strip() == "linux"


def test_the_loop_runs_and_stops_under_controls_container_settings():
    """deploy/compose.yaml's control settings: user 10001, read-only root, no capabilities, no-new-privileges and
    an init; the home on a volume (here a tmpfs) and no network. flock, where the tests above ran msvcrt on Windows."""
    if not docker_answers():
        print("skip  the loop in a container: no Linux Docker engine answers", flush=True)
        return
    image = "python:3.14-slim-bookworm"
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode != 0 and \
            subprocess.run(["docker", "pull", "-q", image], capture_output=True).returncode != 0:
        print(f"skip  the loop in a container: no {image} image and it cannot be pulled", flush=True)
        return
    script = r"""
set -eu
mkdir -p "$FACTORY_HOME/projects/demo" "$FACTORY_HOME/work/demo"
echo '{"repo": "example/demo"}' > "$FACTORY_HOME/projects/demo/config.json"
factory() { python /opt/factory/factory/bin/factory "$@"; }
python -c "import sys, time; sys.path.insert(0, '/opt/factory/factory/bin'); import proc
f = open(sys.argv[1], 'w'); assert proc.try_lock(f); open('/tmp/held', 'w').close(); time.sleep(600)"   "$FACTORY_HOME/work/demo/run.lock" &
h=$!
until [ -f /tmp/held ]; do sleep 0.1; done
if factory run demo 2> /tmp/r.err; then echo "second run not refused"; exit 1; fi
cat /tmp/r.err
kill $h; wait $h || true
factory loop demo --every 1 > /tmp/a.log 2>&1 &
a=$!
i=0
until grep -q 'run 2 ended' /tmp/a.log; do
  i=$((i+1)); [ $i -lt 600 ] || { echo "no second run"; cat /tmp/a.log; exit 1; }; sleep 0.1
done
touch "$FACTORY_HOME/work/demo/stop"
wait $a
echo "== loop"
cat /tmp/a.log
"""
    name = f"factory-run-lock-test-{os.getpid()}"
    try:
        res = subprocess.run([
            "docker", "run", "--rm", "--name", name, "--user", "10001:10001", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--init", "--network", "none",
            "--tmpfs", "/tmp:exec,mode=1777", "--tmpfs", "/home/factory:uid=10001,gid=10001,mode=0700",
            "--mount", f"type=bind,src={ROOT / 'factory'},dst=/opt/factory/factory,readonly",
            "-e", "FACTORY_HOME=/home/factory/factory-home", "-e", "HOME=/home/factory",
            "-e", "FACTORY_GH=false", "-e", "FACTORY_CLAUDE=false", "-e", "PYTHONDONTWRITEBYTECODE=1",
            image, "sh", "-c", script], capture_output=True, text=True, timeout=300)
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    out = res.stdout + res.stderr
    assert res.returncode == 0, out
    refusal, loop = out.split("== loop")
    assert REFUSED in refusal, out
    assert "loop: run 2 ended" in loop and "loop: stop file found, stopping" in loop and REFUSED not in loop, out


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
