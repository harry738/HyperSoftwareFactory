"""Issue #431 (RM-005): `factory supervise`, control's command, starts one `factory loop` per project in
FACTORY_LOOP_PROJECTS, honours the stop file, skips bad names, restarts an unclean loop with a bounded backoff and
gives up after 5 unclean exits in a row; with no projects it idles until SIGTERM.

Run from anywhere: python factory/test_supervise.py
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

# Each call of the stub run counts itself in <tmp>/runs; STOP_ON makes call N create work/demo/stop.
RUN = (
    "import os\n"
    "from pathlib import Path\n"
    "tmp = Path(__file__).resolve().parent.parent\n"
    "home = Path(os.environ['FACTORY_HOME'])\n"
    "counter = tmp / 'runs'\n"
    "n = int(counter.read_text()) + 1 if counter.exists() else 1\n"
    "counter.write_text(str(n), encoding='utf-8')\n"
    "{body}\n"
)


def sandbox(body="pass"):
    tmp = Path(tempfile.mkdtemp(prefix="factory-supervise-"))
    home = tmp / "home"
    (home / "projects" / "demo").mkdir(parents=True)
    (home / "projects" / "demo" / "config.json").write_text(json.dumps({"repo": "example/demo"}), encoding="utf-8")
    (home / "work" / "demo").mkdir(parents=True)
    copy_bin = tmp / "bin"
    shutil.copytree(BIN, copy_bin, ignore=shutil.ignore_patterns("__pycache__"))
    (copy_bin / "run").write_text(RUN.format(body=body), encoding="utf-8", newline="\n")
    env = {
        **{k: v for k, v in os.environ.items()
           if k not in ("GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "FACTORY_LOOP_RUN",
                        "FACTORY_LOOP_PROJECTS", "FACTORY_LOOP_EVERY")},
        "FACTORY_HOME": str(home),
        "PYTHONUTF8": "1",
    }
    return tmp, copy_bin, home, env


def start(tmp, copy_bin, env, projects, every="1"):
    out = (tmp / "out.txt").open("w", encoding="utf-8")
    child = subprocess.Popen([sys.executable, str(copy_bin / "factory"), "supervise"],
                             env={**env, "FACTORY_LOOP_PROJECTS": projects, "FACTORY_LOOP_EVERY": every},
                             stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    out.close()
    return child


def output(tmp):
    return (tmp / "out.txt").read_text(encoding="utf-8")


def runs(tmp):
    return int((tmp / "runs").read_text()) if (tmp / "runs").exists() else 0


def wait_for(cond, timeout):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if cond():
            return True
        time.sleep(0.2)
    return cond()


def stop(child):
    """Terminate the supervisor; off Windows that is SIGTERM, which it must answer with exit 0."""
    if child.poll() is None:
        child.terminate()
    code = child.wait(timeout=30)
    if not proc.WINDOWS:  # Windows: terminate() is TerminateProcess, no signal reaches the handler
        assert code == 0, code
    return code


def test_no_projects_idles_until_terminated():
    tmp, copy_bin, _, env = sandbox()
    child = None
    try:
        child = start(tmp, copy_bin, env, "")
        time.sleep(2)
        assert child.poll() is None, output(tmp)
        assert runs(tmp) == 0
        assert "supervise: no projects in FACTORY_LOOP_PROJECTS; idling" in output(tmp), output(tmp)
        stop(child)
    finally:
        if child and child.poll() is None:
            child.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def test_stop_file_ends_the_loop_and_it_is_not_restarted():
    tmp, copy_bin, home, env = sandbox("if n >= 2:\n    (home / 'work' / 'demo' / 'stop').touch()")
    child = None
    try:
        child = start(tmp, copy_bin, env, "demo")
        assert wait_for(lambda: "not restarted" in output(tmp), 60), output(tmp)
        log = (home / "work" / "demo" / "loop.log").read_text(encoding="utf-8")
        assert "stop file found" in log, log
        time.sleep(3)
        assert runs(tmp) == 2, runs(tmp)
        assert output(tmp).count("demo: loop started") == 1, output(tmp)
        assert child.poll() is None, "the supervisor stays up after its last loop ends"
        stop(child)
    finally:
        if child and child.poll() is None:
            child.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def test_stop_file_at_start_means_no_run():
    tmp, copy_bin, home, env = sandbox()
    child = None
    try:
        (home / "work" / "demo" / "stop").touch()
        child = start(tmp, copy_bin, env, "demo")
        assert wait_for(lambda: "demo: work/demo/stop exists; not started" in output(tmp), 20), output(tmp)
        time.sleep(2)
        assert runs(tmp) == 0
        assert "loop started" not in output(tmp), output(tmp)
        stop(child)
    finally:
        if child and child.poll() is None:
            child.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def test_bad_names_are_skipped_and_demo_still_runs():
    tmp, copy_bin, home, env = sandbox("(home / 'work' / 'demo' / 'stop').touch()")
    child = None
    try:
        child = start(tmp, copy_bin, env, "nosuch, a/b,demo")
        assert wait_for(lambda: "demo: loop exited 0" in output(tmp), 60), output(tmp)
        out = output(tmp)
        assert "supervise: nosuch: no project in" in out and "skipped" in out, out
        assert "supervise: 'a/b': not a project name; skipped" in out, out
        assert runs(tmp) == 1, runs(tmp)
        assert not (home / "work" / "a").exists() and not (home / "work" / "nosuch").exists()
        stop(child)
    finally:
        if child and child.poll() is None:
            child.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def test_unclean_loop_is_restarted_then_given_up_after_five():
    # The first run removes the project, so that loop and every restarted one die in their own project check.
    tmp, copy_bin, home, env = sandbox("(home / 'projects' / 'demo' / 'config.json').unlink()")
    child = None
    try:
        child = start(tmp, copy_bin, env, "demo")
        assert wait_for(lambda: "giving up" in output(tmp), 90), output(tmp)
        time.sleep(2)
        out = output(tmp)
        assert "supervise: demo: loop exited 1\n" in out, out
        assert "supervise: demo: giving up after 5 unclean exits" in out, out
        assert out.count("demo: loop started") == 5, out
        waits = [line.rsplit(" ", 1)[1] for line in out.splitlines() if "restarting in" in line]
        assert waits == ["1s", "2s", "4s", "8s"], out
        assert runs(tmp) == 1, runs(tmp)
        assert child.poll() is None, "giving up on one project does not stop the supervisor"
        stop(child)
    finally:
        if child and child.poll() is None:
            child.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def test_sigterm_stops_a_running_loop_and_exits_0():
    if proc.WINDOWS:  # Windows: terminate() is TerminateProcess, no signal reaches the handler
        return
    # The stub run is a child of the loop, so its parent pid is the loop's.
    tmp, copy_bin, _, env = sandbox("(tmp / 'loop.pid').write_text(str(os.getppid()), encoding='utf-8')")
    child = None
    try:
        child = start(tmp, copy_bin, env, "demo", every="600")
        assert wait_for(lambda: runs(tmp) == 1 and (tmp / "loop.pid").exists(), 60), output(tmp)
        pid = int((tmp / "loop.pid").read_text())
        os.kill(pid, 0)  # the loop is alive, waiting before run 2
        child.terminate()
        assert child.wait(timeout=30) == 0, output(tmp)
        assert "supervise: stopping; 1 loop(s) terminated" in output(tmp), output(tmp)
        try:
            os.kill(pid, 0)
            raise AssertionError(f"loop {pid} still running after the supervisor exited")
        except ProcessLookupError:
            pass
    finally:
        if child and child.poll() is None:
            child.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def test_bad_every_is_refused():
    tmp, copy_bin, _, env = sandbox()
    try:
        for every in ("0", "-5", "ten", "1.5"):
            res = subprocess.run([sys.executable, str(copy_bin / "factory"), "supervise"],
                                 env={**env, "FACTORY_LOOP_PROJECTS": "demo", "FACTORY_LOOP_EVERY": every},
                                 capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
            assert res.returncode != 0 and "factory: FACTORY_LOOP_EVERY" in res.stderr, (every, res.stderr)
        assert runs(tmp) == 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_next_wait_doubles_and_caps_at_900():
    loader = importlib.machinery.SourceFileLoader("factory_cli_supervise", str(BIN / "factory"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    assert [mod.next_wait(f, 1) for f in range(1, 6)] == [1, 2, 4, 8, 16]
    assert [mod.next_wait(f, 600) for f in range(1, 4)] == [600, 900, 900]
    assert mod.next_wait(1, 2000) == 900
    assert mod.next_wait(20, 100) == 900


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
