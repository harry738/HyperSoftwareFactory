"""Test helper (RM-006): run a git command and, when it fails, raise with the command, its exit code and git's stderr,
so an intermittent failure (Windows `Permission denied`, exit 128) shows its cause. Standard library only.

    from testgit import run_git   # factory/ is on sys.path when a test runs as python factory/test_x.py
    head = run_git(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()

Also the shared test helpers (RM-111); factory/test_helpers_guard.py stops new local copies:
    env = clean_env(FACTORY_HOME=str(home))   # no inherited git or factory variables
    wait_until(lambda: marker.exists(), timeout=15, what="the child never started")
"""

import os
import re
import subprocess
import time

_RUN = subprocess.run  # bound now: some tests stub subprocess.run but still need real git for their fixtures
_SLEEP = time.sleep  # bound now too: some tests stub time.sleep
TRIES = 10
# What git says when Windows refuses it a file it has just written: another program, most likely a virus scanner, has it open
_HELD = re.compile(r"unable to write file \S*objects\S*: Permission denied"
                   r"|could not write config file .*: Permission denied|unable to write new index file")
_DROP = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "QUOTA_FILE"}


def clean_env(**extra):
    """os.environ without the caller's git repo, quota file or FACTORY_* runner and policy variables, plus extra."""
    env = {k: v for k, v in os.environ.items() if k not in _DROP and not k.startswith("FACTORY_")}
    env.update(extra)
    return env


def wait_until(cond, timeout=20, what=""):
    """Poll cond every 0.05 s; return its first truthy value, or raise AssertionError(what) after timeout seconds.
    what may be a callable, so the message shows the state at the timeout."""
    deadline = time.monotonic() + timeout
    while True:
        if found := cond():
            return found
        if time.monotonic() >= deadline:
            raise AssertionError(what() if callable(what) else what)
        _SLEEP(0.05)


def _clear_half_done(cmd, cwd, env):
    """A merge, cherry-pick or revert refused at its commit leaves its changes behind, and they block the next run."""
    at = 1
    while at < len(cmd) and str(cmd[at]).startswith("-"):  # git's own options, before the command
        at += 2 if cmd[at] in ("-c", "-C", "--git-dir", "--work-tree") else 1
    if at < len(cmd) and cmd[at] in ("merge", "cherry-pick", "revert"):
        run_git([*cmd[:at], "reset", "-q", "--merge"], cwd=cwd, env=env)


def run_git(cmd, cwd=None, env=None, input=None):
    """Run git; raise with its stderr when it fails. A refused write (_HELD) is run again, up to TRIES runs in all."""
    held = ""
    for left in reversed(range(TRIES)):
        res = _RUN([str(c) for c in cmd], cwd=cwd, env=env, input=input, capture_output=True, text=True)
        if not res.returncode:
            return res
        err = res.stderr.strip()
        if not left or not _HELD.search(err):
            break
        held = f"\n(run again after: {err})"
        _SLEEP(0.1)
        _clear_half_done(cmd, cwd, env)
    raise AssertionError(f"{' '.join(map(str, cmd))} exited {res.returncode}: {err}{held}")
