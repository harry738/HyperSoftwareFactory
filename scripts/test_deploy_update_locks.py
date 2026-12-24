"""RM-005: deploy/update.py also holds the run locks of a loop on the host, and only one update runs at a time.

Reuses scripts/test_deploy_update.py's Case, docker stand-in and helpers: no network, no docker daemon, real git on
temporary repos. Every update.py started here gets a FACTORY_HOME this file made under the case folder, or none; the
stand-in's control holder keeps its own home, as control does.

Run from anywhere: python scripts/test_deploy_update_locks.py
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_deploy_update as base  # noqa: E402
from test_deploy_update import Case, UPDATE, git, hold_lock, lockable  # noqa: E402

WINDOWS = os.name == "nt"


def host(case, projects=("alpha", "beta")):
    """A host factory home for the case, with a config.json for each project."""
    home = case.dir / "host"
    for p in projects:
        (home / "projects" / p).mkdir(parents=True, exist_ok=True)
        (home / "projects" / p / "config.json").write_text("{}")
    return home


def host_lock(home, project):
    return home / "work" / project / "run.lock"


def gitdir_file(case, name):
    return case.clone / git(case.clone, "rev-parse", "--git-path", name)


def start(case, home, *args):
    env = case.env()
    if home is not None:
        env["FACTORY_HOME"] = str(home)
    return subprocess.Popen([sys.executable, str(UPDATE), *args], cwd=case.clone, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def run(case, home, *args):
    p = start(case, home, *args)
    out, err = p.communicate(timeout=120)
    return subprocess.CompletedProcess(p.args, p.returncode, out, err)


def free_after(case, home, projects=("alpha", "beta")):
    assert all(lockable(host_lock(home, p)) for p in projects)
    assert lockable(gitdir_file(case, "hsf-update.lock")), "the single-instance lock was kept"


def test_a_held_host_run_lock_is_waited_for_then_nothing_moves():
    case = Case()
    home = host(case)
    head = case.short()
    case.configure(after=f"hsf 0.2.0+{case.advance()}")
    runner = hold_lock(host_lock(home, "alpha"))
    try:
        started = time.monotonic()
        res = run(case, home, "--wait", "2")
        assert res.returncode == 1, (res.stdout, res.stderr)
        assert res.stderr.strip() == ("update: a run on the host is still in progress for alpha after 2s; "
                                      "nothing was built or restarted"), res.stderr
        assert time.monotonic() - started >= 2
        assert case.verbs() == ["version"], case.verbs()
        assert case.short() == head
        assert runner.poll() is None, "the lock-holding run was touched"
        assert lockable(host_lock(home, "beta")), "beta's host lock was kept after giving up"
        assert not lockable(host_lock(home, "alpha"))
    finally:
        runner.stdin.close()
        runner.wait(timeout=10)
    free_after(case, home)


def test_a_host_run_lock_released_during_the_wait_lets_the_update_through():
    case = Case()
    old = f"hsf 0.2.0+{case.short()}"
    new = case.advance()
    case.configure(after=f"hsf 0.2.0+{new}")
    home = host(case)
    runner = hold_lock(host_lock(home, "beta"))
    p = start(case, home, "--wait", "60")
    try:
        time.sleep(3)
        assert p.poll() is None and case.verbs() == ["version"], case.verbs()
    finally:
        runner.stdin.close()
        runner.wait(timeout=10)
    out, err = p.communicate(timeout=120)
    assert p.returncode == 0, (out, err)
    assert out.splitlines()[0] == f"updated {old} -> hsf 0.2.0+{new}", out
    assert case.verbs() == ["version", "holder", "build", "up", "version"], case.verbs()
    assert case.short() == new
    free_after(case, home)


def test_a_second_update_refuses_at_once_naming_the_first():
    case = Case()
    head = case.short()
    case.configure(after=f"hsf 0.2.0+{case.advance()}")
    home = host(case)
    runner = hold_lock(host_lock(home, "alpha"))
    pid_file = gitdir_file(case, "hsf-update.pid")
    first = start(case, home, "--wait", "120")
    try:
        deadline = time.monotonic() + 30
        while not (pid_file.exists() and pid_file.read_text().strip()):
            assert time.monotonic() < deadline and first.poll() is None, "the first update wrote no PID"
            time.sleep(0.1)
        pid = pid_file.read_text().strip()
        if not WINDOWS:  # a Windows venv launcher can put another process between Popen and python
            assert pid == str(first.pid), (pid, first.pid)
        # The first update asks control for its version after it writes the PID, then waits on alpha's lock: let that
        # one call land before counting, or it is blamed on the second update.
        while case.verbs() != ["version"]:
            assert time.monotonic() < deadline and first.poll() is None, ("the first update made no version call",
                                                                          case.verbs())
            time.sleep(0.1)
        before = case.calls()
        started = time.monotonic()
        res = run(case, home, "--wait", "120")
        assert time.monotonic() - started < 30, "the second update waited"
        assert res.returncode == 1, (res.stdout, res.stderr)
        lines = res.stderr.strip().splitlines()
        assert len(lines) == 1 and "another update is already running" in lines[0] and f"(pid {pid})" in lines[0], lines
        assert case.calls() == before, "the second update called docker"
        assert case.short() == head
        assert first.poll() is None, "the first update did not keep waiting"
    finally:
        runner.stdin.close()
        runner.wait(timeout=10)
    out, err = first.communicate(timeout=120)
    assert first.returncode == 0 and out.startswith("updated "), (out, err)
    free_after(case, home)


def test_no_host_home_or_a_missing_one_updates_as_today():
    for home in (None, "missing"):
        case = Case()
        old = f"hsf 0.2.0+{case.short()}"
        new = case.advance()
        case.configure(after=f"hsf 0.2.0+{new}")
        res = run(case, None if home is None else case.dir / home)
        assert res.returncode == 0, (res.stdout, res.stderr)
        assert case.verbs() == ["version", "holder", "build", "up", "version"], case.verbs()
        assert res.stdout.splitlines()[0] == f"updated {old} -> hsf 0.2.0+{new}", res.stdout
        assert res.stderr == "", res.stderr
        assert not (case.dir / "missing").exists()


def test_every_lock_is_free_after_a_failed_build_and_after_a_host_refusal():
    case = Case()
    old = f"hsf 0.2.0+{case.short()}"
    case.advance()
    case.configure(build_rc=1)
    home = host(case)
    res = run(case, home)
    assert res.returncode == 1 and f"build failed; control still runs {old}" in res.stderr, (res.stdout, res.stderr)
    free_after(case, home)

    case = Case()
    case.advance()
    home = host(case)
    runner = hold_lock(host_lock(home, "beta"))
    try:
        res = run(case, home, "--wait", "1")
        assert res.returncode == 1 and "on the host is still in progress for beta" in res.stderr, res.stderr
    finally:
        runner.stdin.close()
        runner.wait(timeout=10)
    free_after(case, home)


def test_a_stale_lock_and_pid_file_do_not_block():
    case = Case()
    new = case.advance()
    case.configure(after=f"hsf 0.2.0+{new}")
    gitdir_file(case, "hsf-update.lock").write_text("left by a crash\n")
    gitdir_file(case, "hsf-update.pid").write_text("999999\n")
    res = run(case, host(case))
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert case.short() == new


def test_the_lock_files_leave_the_clone_clean():
    case = Case()
    case.configure(after=f"hsf 0.2.0+{case.advance()}")
    res = run(case, host(case))
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert gitdir_file(case, "hsf-update.lock").exists() and gitdir_file(case, "hsf-update.pid").exists()
    assert git(case.clone, "status", "--porcelain") == ""


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
    finally:
        shutil.rmtree(base.TMP, ignore_errors=True)
    print("all passed")
