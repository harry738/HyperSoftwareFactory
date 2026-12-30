"""Gate checks.sh snapshot integrity (RM-108, #327): the gate snapshots checks.sh once, hashes those exact bytes,
and runs that snapshot on both attempts so edits during lock wait, setup, or between attempts cannot run different
bytes under the recorded CHECKS_SHA256.

Run from anywhere: python factory/test_i327_gate_hash.py
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc
from testgit import run_git  # noqa: E402


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res


def setup_project(tmp, checks_bytes):
    home, bare, clone = tmp / "home", tmp / "origin.git", tmp / "clone"
    conf, jobs = home / "projects" / "demo", home / "work" / "demo" / "jobs"
    (jobs / "j1" / "round-1").mkdir(parents=True)
    conf.mkdir(parents=True)
    run_git(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
    run_git(["git", "clone", "-q", str(bare), str(clone)])
    (clone / "README.md").write_text("hello\n", encoding="utf-8")
    git(clone, "add", "README.md")
    git(clone, "commit", "-q", "-m", "init")
    git(clone, "push", "-q", "origin", "HEAD:main")
    git(clone, "checkout", "-q", "-b", "job")
    (clone / "app.txt").write_text("feature\n", encoding="utf-8")
    git(clone, "add", "app.txt")
    git(clone, "commit", "-q", "-m", "change")
    (conf / "config.json").write_text(json.dumps({"base_branch": "main", "repo": bare.as_posix(), "protected_paths": ["AGENTS.md"]}),
                                      encoding="utf-8")
    if checks_bytes is not None:
        (conf / "checks.sh").write_bytes(checks_bytes)
    (jobs / "j1" / "job.json").write_text(
        json.dumps({"id": "j1", "worktree": str(clone), "round": 1, "branch": "job"}), encoding="utf-8")
    return home, conf, jobs, clone


def gate_env(home, extra=None):
    return {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8",
            **(extra or {})}


def test_checks_edit_between_attempts_still_runs_hashed_snapshot():
    with tempfile.TemporaryDirectory(prefix="i327-retry-") as d:
        tmp = Path(d)
        v1 = (b'#!/usr/bin/env bash\n'
              b'echo "ran-v1"\n'
              b'printf \'#!/usr/bin/env bash\\necho "ran-v2"\\nexit 0\\n\' > "$TARGET_CHECKS"\n'
              b'exit 1\n')
        home, conf, jobs, _ = setup_project(tmp, v1)
        want = hashlib.sha256(v1).hexdigest()
        res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"],
                             env=gate_env(home, {"TARGET_CHECKS": (conf / "checks.sh").as_posix()}),
                             capture_output=True, text=True)
        rnd = jobs / "j1" / "round-1"
        md = (rnd / "checks.md").read_text(encoding="utf-8")
        log1 = (rnd / "checks.log").read_text(encoding="utf-8")
        log2 = (rnd / "checks-retry.log").read_text(encoding="utf-8")
        assert res.returncode == 1, res.stdout + res.stderr
        assert f"\nCHECKS_SHA256: {want}\n" in md, md
        assert "FLAKY: yes" not in md, md
        assert "ran-v1" in log1 and "ran-v2" not in log1, log1
        assert "ran-v1" in log2 and "ran-v2" not in log2, log2
        assert b"ran-v2" in (conf / "checks.sh").read_bytes(), "checks.sh on disk was edited after snapshot"


def test_checks_edit_during_lock_wait_still_runs_hashed_snapshot_and_cleans_up():
    with tempfile.TemporaryDirectory(prefix="i327-lock-") as d:
        tmp = Path(d)
        v1 = b'#!/usr/bin/env bash\necho "lock-v1"\nexit 0\n'
        v2 = b'#!/usr/bin/env bash\necho "lock-v2"\nexit 1\n'
        home, conf, jobs, clone = setup_project(tmp, v1)
        want = hashlib.sha256(v1).hexdigest()
        snap_root = tmp / "gate-tmp"
        snap_root.mkdir()
        git_dir = Path(git(clone, "rev-parse", "--absolute-git-dir").stdout.strip())
        lock_file = (git_dir / "factory-checks.lock").open("w")
        proc.lock(lock_file)
        env = gate_env(home, {"TMPDIR": str(snap_root), "TEMP": str(snap_root), "TMP": str(snap_root)})
        p = subprocess.Popen([sys.executable, str(BIN / "gate"), "j1"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 15
            found = None
            while time.monotonic() < deadline and p.poll() is None:
                hits = list(snap_root.glob("factory-checks-*/checks.sh"))
                if hits and hits[0].read_bytes() == v1:
                    found = hits[0]
                    break
                time.sleep(0.05)
            assert found is not None, f"snapshot did not appear in {snap_root} (poll={p.poll()})"
            (conf / "checks.sh").write_bytes(v2)
        finally:
            lock_file.close()
        out, err = p.communicate(timeout=30)
        assert p.returncode == 0, out + err
        rnd = jobs / "j1" / "round-1"
        md = (rnd / "checks.md").read_text(encoding="utf-8")
        log = (rnd / "checks.log").read_text(encoding="utf-8")
        assert md.startswith("GATE: PASS\n") and f"\nCHECKS_SHA256: {want}\n" in md, md
        assert "lock-v1" in log and "lock-v2" not in log, log
        assert not list(snap_root.glob("factory-checks-*")), "snapshot temp dir was not cleaned up"


def test_missing_or_tampered_checks_fails_closed_without_verdict():
    with tempfile.TemporaryDirectory(prefix="i327-missing-") as d:
        tmp = Path(d)
        home, _, jobs, _ = setup_project(tmp, None)
        res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=gate_env(home),
                             capture_output=True, text=True)
        assert res.returncode == 2, res.stdout + res.stderr
        assert not (jobs / "j1" / "round-1" / "checks.md").exists()

    with tempfile.TemporaryDirectory(prefix="i327-tamper-") as d:
        tmp = Path(d)
        tamper = b'#!/usr/bin/env bash\nchmod u+w "$0" 2>/dev/null || true\necho "# altered" >> "$0"\nexit 0\n'
        home, _, jobs, _ = setup_project(tmp, tamper)
        snap_root = tmp / "gate-tmp"
        snap_root.mkdir()
        res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"],
                             env=gate_env(home, {"TMPDIR": str(snap_root), "TEMP": str(snap_root), "TMP": str(snap_root)}),
                             capture_output=True, text=True)
        assert res.returncode == 2 and "snapshot changed" in res.stderr, res.stdout + res.stderr
        assert not (jobs / "j1" / "round-1" / "checks.md").exists()
        assert not list(snap_root.glob("factory-checks-*")), "snapshot temp dir leaked after tamper abort"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
