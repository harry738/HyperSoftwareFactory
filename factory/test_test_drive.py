"""`factory test-drive`: one job end to end in a throwaway home, and the operator's own home left alone.

Run from anywhere: python factory/test_test_drive.py
Needs git and bash. No GitHub access and no model calls.
"""

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

FACTORY = BIN / "factory"
TMP = Path(tempfile.mkdtemp(prefix="factory-test-drive-test-"))


def real_home(path):
    """A factory home with one project in it, as an operator's would be."""
    (path / "projects" / "alpha").mkdir(parents=True)
    (path / "projects" / "alpha" / "config.json").write_text('{"repo": "your-org/project-alpha"}\n')
    (path / "config.json").write_text("{}\n")
    return path


def snapshot(path):
    return sorted((p.relative_to(path).as_posix(), p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
                  for p in path.rglob("*"))


def drive(**env_changes):
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_HOME"}
    env.update(env_changes)
    return subprocess.run([sys.executable, str(FACTORY), "test-drive"], env=env, capture_output=True, text=True, timeout=600)


def test_refuses_a_real_factory_home():
    home = real_home(TMP / "refused")
    before = snapshot(home)
    res = drive(FACTORY_HOME=str(home))
    assert res.returncode != 0 and "unset FACTORY_HOME" in res.stderr, res.stdout + res.stderr
    assert "throwaway home" not in res.stdout, "it made a home before refusing"
    assert snapshot(home) == before


def test_refuses_each_factory_home_marker_alone():
    for marker in ("projects", "config.json", "work"):
        home = TMP / f"marker-{marker}"
        home.mkdir()
        (home / marker).mkdir() if marker != "config.json" else (home / marker).write_text("{}\n")
        before = snapshot(home)
        res = drive(FACTORY_HOME=str(home))
        assert res.returncode != 0 and "unset FACTORY_HOME" in res.stderr, (marker, res.stdout + res.stderr)
        assert snapshot(home) == before, marker


def test_an_empty_factory_home_is_allowed_and_left_empty():
    home = TMP / "empty-home"
    home.mkdir()
    res = drive(FACTORY_HOME=str(home))
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    assert list(home.iterdir()) == []


def test_seeding_ignores_global_hooks_and_signing():
    hooks, cfg = TMP / "hooks", TMP / "signing.gitconfig"
    hooks.mkdir()
    for hook in ("pre-commit", "commit-msg", "pre-push"):
        (hooks / hook).write_text("#!/bin/sh\nexit 1\n", newline="\n")
    cfg.write_text(f"[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = no-such-gpg\n[core]\n\thooksPath = {hooks.as_posix()}\n")
    res = drive(GIT_CONFIG_GLOBAL=str(cfg))  # the run itself may stop later; only the seeding is checked
    assert "seeding the demo repo failed" not in res.stderr, res.stdout + res.stderr
    made = Path(re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1))
    log = subprocess.run(["git", "-C", str(made / "origin.git"), "log", "--format=%s", "main"], capture_output=True, text=True)
    assert log.stdout.strip() == "seed", log.stdout + log.stderr


def test_a_seeding_failure_names_the_home_without_a_traceback():
    cfg = TMP / "broken.gitconfig"
    cfg.write_text("[this is not valid\n")
    res = drive(GIT_CONFIG_GLOBAL=str(cfg))
    made = re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1)
    assert res.returncode != 0 and "seeding the demo repo failed" in res.stderr and f"the home is in {made}" in res.stderr, res.stderr
    assert "Traceback" not in res.stderr, res.stderr


def test_runs_one_job_and_leaves_the_default_home_alone():
    user, scratch = TMP / "user", TMP / "scratch"
    scratch.mkdir()
    home = real_home(user / "factory-home")  # FACTORY_HOME unset: ~/factory-home is the operator's home
    before = snapshot(home)
    res = drive(HOME=str(user), USERPROFILE=str(user), TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch),
                FAKE_FAIL="builder")  # a stray stand-in switch must not leak in
    assert res.returncode == 0, res.stdout + res.stderr
    made = Path(re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1))
    assert made.parent == scratch and made.is_dir(), made  # a new temporary folder, kept afterwards
    job = json.loads(next((made / "home" / "work" / "demo" / "jobs").glob("001-*/job.json")).read_text())
    assert job["stage"] == "needs-human" and job["pr"] == 10, job  # approved, waiting for a person to merge
    pr = json.loads((made / "gh-state.json").read_text())["prs"][0]
    assert pr["body"] == "Closes #1" and pr["isDraft"] is False, pr
    assert "test-drive: done." in res.stdout, res.stdout
    assert snapshot(home) == before, "test-drive touched the real factory home"
    assert sorted(p.name for p in user.iterdir()) == ["factory-home"], "test-drive wrote into the user's home folder"


def test_does_not_stop_unrelated_server_on_demo_port():
    # Job 001's template review port is 5100 + 10 * 1 + 1 = 5111; test-drive starts no server and must leave it alone.
    code = (
        "import socket, sys, time\n"
        "s = socket.socket()\n"
        "try:\n"
        "    s.bind(('127.0.0.1', 5111))\n"
        "    s.listen(5)\n"
        "except OSError:\n"
        "    print('busy', flush=True)\n"
        "    sys.exit(0)\n"
        "print('ready', flush=True)\n"
        "while True:\n"
        "    time.sleep(60)\n"
    )
    listener = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        state = listener.stdout.readline().strip()
        assert state in ("ready", "busy"), (state, listener.stderr.read())
        before_pids = proc.listening(5111) if state == "busy" else {listener.pid}
        res = drive()
        assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
        if state == "ready":
            assert listener.poll() is None, "test-drive stopped an unrelated server listening on port 5111"
            with socket.create_connection(("127.0.0.1", 5111), timeout=2):
                pass
        else:
            assert before_pids <= proc.listening(5111), "test-drive stopped an unrelated listener on port 5111"
    finally:
        if listener.poll() is None:
            listener.terminate()
            listener.wait(timeout=10)


def test_works_when_temp_dir_has_spaces():
    scratch = TMP / "with space"
    scratch.mkdir()
    res = drive(TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch))
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    made = Path(re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1))
    assert made.parent == scratch and made.is_dir(), made
    job = json.loads(next((made / "home" / "work" / "demo" / "jobs").glob("001-*/job.json")).read_text())
    assert job["stage"] == "needs-human" and job["pr"] == 10, job


def test_ignores_git_repository_overrides():
    other = TMP / "external-repo"
    other.mkdir()
    git = ["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "-c", "commit.gpgsign=false",
           "-c", f"core.hooksPath={os.devnull}"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=other, check=True, capture_output=True, text=True)
    (other / "readme.txt").write_text("untouched\n")
    subprocess.run([*git, "add", "-A"], cwd=other, check=True, capture_output=True, text=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], cwd=other, check=True, capture_output=True, text=True)
    before = snapshot(other)
    res = drive(GIT_INDEX_FILE=str(other / ".git" / "index"), GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other))
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    assert snapshot(other) == before, "test-drive modified an external git repository via GIT_* overrides"
    status = subprocess.run(["git", "-C", str(other), "status", "--porcelain"], check=True, capture_output=True, text=True)
    assert status.stdout == "", status.stdout


if __name__ == "__main__":
    start = time.monotonic()
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            t = time.monotonic()
            fn()
            print(f"ok {name} ({time.monotonic() - t:.0f}s)")
    print(f"all passed ({time.monotonic() - start:.0f}s)")
