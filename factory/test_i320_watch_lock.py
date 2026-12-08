"""Issue #320 (RM-062, slice 2): cmd_watch serializes each watch under a cross-process lock and reloads job state.

Run from anywhere: python factory/test_i320_watch_lock.py
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"

WORKER = r"""
import importlib.machinery, importlib.util, json, os, sys, time
from pathlib import Path
from types import SimpleNamespace

bin_dir = Path(sys.argv[1])
tmp = Path(sys.argv[2])
role = sys.argv[3]
sys.path.insert(0, str(bin_dir))

spec = importlib.util.spec_from_loader("job_mod", importlib.machinery.SourceFileLoader("job_mod", str(bin_dir / "job")))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

mod.JOBS = tmp / "jobs"
mod.BASE = "main"
mod.current_policy = lambda: "pol-1"
mod.all_jobs = lambda: [json.loads((mod.JOBS / "001-watch" / "job.json").read_text())]
mod.run = lambda *a, **kw: SimpleNamespace(returncode=0, stdout=json.dumps({"mergeCommit": {"oid": "abc1234567"}}), stderr="")
mod.commit_checks = lambda sha: [("ci", "completed", "failure")]

started = tmp / "revert_started"
p2_ready = tmp / "p2_ready"

def fake_open_revert(j, sha, red):
    with (tmp / "reverts.log").open("a", encoding="utf-8") as f:
        f.write(role + "\n")
    if role == "p1":
        started.write_text("1", encoding="utf-8")
        deadline = time.time() + 5
        while not p2_ready.exists() and time.time() < deadline:
            time.sleep(0.02)
        time.sleep(0.3)
        return "https://example.test/org/repo/pull/99"
    time.sleep(0.5)
    raise mod.Refused("worktree already exists")

mod.open_revert = fake_open_revert
if role == "p2":
    while not started.exists():
        time.sleep(0.02)
    p2_ready.write_text("1", encoding="utf-8")
mod.cmd_watch()
"""


def test_two_overlapping_watch_runs_open_one_revert_and_keep_its_url():
    with tempfile.TemporaryDirectory(prefix="factory-i320-") as td:
        tmp = Path(td)
        home = tmp / "home"
        (home / "projects" / "test").mkdir(parents=True)
        (home / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
        jobs = tmp / "jobs"
        job_dir = jobs / "001-watch"
        job_dir.mkdir(parents=True)
        (job_dir / "job.json").write_text(
            json.dumps({
                "id": "001-watch",
                "issue": 1,
                "stage": "merged",
                "round": 1,
                "pr": 10,
                "watch": "pending",
                "stage_runs": [],
            }),
            encoding="utf-8",
        )
        env = dict(os.environ, FACTORY_HOME=str(home), FACTORY_PROJECT="test", PYTHONUTF8="1")
        p1 = subprocess.Popen([sys.executable, "-X", "utf8", "-c", WORKER, str(BIN), str(tmp), "p1"],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        p2 = subprocess.Popen([sys.executable, "-X", "utf8", "-c", WORKER, str(BIN), str(tmp), "p2"],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        out1, err1 = p1.communicate(timeout=30)
        out2, err2 = p2.communicate(timeout=30)
        assert p1.returncode == 0, out1 + err1
        assert p2.returncode == 0, out2 + err2

        reverts = (tmp / "reverts.log").read_text(encoding="utf-8").splitlines()
        assert reverts == ["p1"], f"expected only p1 to open revert, got {reverts}"
        saved = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        assert saved["watch"] == "red", saved
        assert saved["revert_pr"] == "https://example.test/org/repo/pull/99", saved
        ev = [json.loads(line) for line in (jobs / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        assert len(ev) == 1 and ev[0]["revert_pr"] == "https://example.test/org/repo/pull/99", ev


if __name__ == "__main__":
    test_two_overlapping_watch_runs_open_one_revert_and_keep_its_url()
    print("ok test_two_overlapping_watch_runs_open_one_revert_and_keep_its_url")
