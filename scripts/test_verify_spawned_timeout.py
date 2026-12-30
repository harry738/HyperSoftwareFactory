"""deploy/verify.py's spawned() on a claude that runs too long (RM-111): the timeout stops claude and everything it
started, not only claude. A stand-in claude first on PATH starts a grandchild that writes its pid and sleeps.
POSIX only: spawned() runs in a Linux job container, and on Windows Popen finds only a claude.exe.

Run from anywhere: python scripts/test_verify_spawned_timeout.py
"""

import importlib.util
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a killed orphan stays a zombie where PID 1 reaps nothing (some containers): it no longer runs
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except FileNotFoundError:  # it ended just now, or this system has no /proc
        return not Path("/proc/self/stat").exists()


def test_a_timeout_leaves_no_grandchild():
    if os.name == "nt":
        print("skip  POSIX only")
        return
    tmp = Path(tempfile.mkdtemp(prefix="verify-spawned-"))
    pid_file = tmp / "grandchild.pid"
    claude = tmp / "claude"
    # the grandchild lets go of claude's output, so a bare kill of claude returns at once and leaves it running
    claude.write_text("#!/bin/sh\nsh -c 'echo $$ > \"$FAKE_PID_FILE\"; exec sleep 60' >/dev/null 2>&1 &\nexec sleep 60\n")
    claude.chmod(0o755)
    old = dict(os.environ)
    os.environ.update(PATH=f"{tmp}{os.pathsep}{os.environ['PATH']}", FAKE_PID_FILE=str(pid_file))
    spec = importlib.util.spec_from_file_location("verify", ROOT / "deploy" / "verify.py")
    verify = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verify)
    try:
        result = verify.spawned(timeout=1)
        assert result["said"] == "claude timed out after 1s", result
        pid = int(pid_file.read_text())
        end = time.monotonic() + 10
        while alive(pid) and time.monotonic() < end:
            time.sleep(0.2)
        assert not alive(pid), f"claude's child {pid} still runs after the timeout"
    finally:
        os.environ.clear()
        os.environ.update(old)
        if pid_file.exists() and alive(int(pid_file.read_text())):
            os.kill(int(pid_file.read_text()), 9)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
