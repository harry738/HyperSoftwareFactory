"""Test helper (RM-006): run a git command and, when it fails, raise with the command, its exit code and git's stderr,
so an intermittent failure (Windows `Permission denied`, exit 128) shows its cause. Standard library only.

    from testgit import run_git   # factory/ is on sys.path when a test runs as python factory/test_x.py
    head = run_git(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
"""

import subprocess

_RUN = subprocess.run  # bound now: some tests stub subprocess.run but still need real git for their fixtures


def run_git(cmd, cwd=None, env=None, input=None):
    res = _RUN([str(c) for c in cmd], cwd=cwd, env=env, input=input, capture_output=True, text=True)
    if res.returncode:
        raise AssertionError(f"{' '.join(map(str, cmd))} exited {res.returncode}: {res.stderr.strip()}")
    return res
