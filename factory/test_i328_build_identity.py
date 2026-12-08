"""RM-108 (#328): record the running build's identity before a resumed stage starts.

Run from anywhere: python factory/test_i328_build_identity.py
Needs no GitHub access, Docker, network or model.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-i328-test-"))
HOME = TMP / "factory-home"
FAIL = f"{Path(sys.executable).as_posix()} -c \"import sys; sys.exit(1)\""
os.environ.update({"FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "alpha", "FACTORY_GH": FAIL})
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
import version  # noqa: E402

IDENTITY = version.identity()
JOBS = HOME / "work" / "alpha" / "jobs"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


write(HOME / "config.json", {"stage_budget_usd": 5})
write(HOME / "projects" / "alpha" / "config.json",
      {**json.loads((BIN.parent / "config.json").read_text(encoding="utf-8")), "repo": "your-org/project-alpha"})
JOBS.mkdir(parents=True, exist_ok=True)


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def seed_job(job_id, issue, stage, round_num, hsf_a):
    """Create a job directory and save initial state under build identity hsf_a."""
    d = JOBS / job_id
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
    code = """
import os, runpy, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
g = runpy.run_path(sys.argv[1], run_name="job_seed")["save"].__globals__
g["proc"]._hsf = sys.argv[2]
job = {
    "id": sys.argv[3], "issue": int(sys.argv[4]), "title": "test",
    "issue_url": "https://example.com/issues/1", "pr": None, "pr_url": None,
    "branch": f"factory/{sys.argv[3]}", "worktree": (g["WORKTREES"] / sys.argv[3]).as_posix(),
    "stage": sys.argv[5], "round": int(sys.argv[6]), "round_limit": 3,
    "intake": None, "agents": None, "gate": None, "reviews": {},
    "cost_usd": 0.0, "started": None, "ended": None,
    "budget_usd": 10.0, "is_followup": False, "created_by": sys.argv[2],
}
g["save"](job)
"""
    res = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code, str(BIN / "job"), hsf_a, job_id, str(issue), stage, str(round_num)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_job_start_records_new_identity_and_keeps_transition_events():
    events_file = JOBS / "events.jsonl"
    if events_file.exists():
        events_file.unlink()
    seed_job("328-spec", 328, "spec", 0, "0.1.0+aaaaaaa")
    before_events = [r for r in rows(events_file) if r.get("job") == "328-spec"]
    assert len(before_events) == 1 and before_events[0]["to"] == "spec", before_events

    res = subprocess.run([sys.executable, str(BIN / "job"), "start", "328-spec"],
                         capture_output=True, text=True, encoding="utf-8")
    assert res.returncode == 0, res.stdout + res.stderr

    saved = json.loads((JOBS / "328-spec" / "job.json").read_text(encoding="utf-8"))
    assert saved["stage_runs"] == [
        {"stage": "spec", "round": 0, "hsf": "0.1.0+aaaaaaa"},
        {"stage": "spec", "round": 0, "hsf": IDENTITY},
    ], saved["stage_runs"]

    after_events = [r for r in rows(events_file) if r.get("job") == "328-spec"]
    assert after_events == before_events, f"expected no new transition event: {after_events}"

    # Idempotent under the same build identity
    res2 = subprocess.run([sys.executable, str(BIN / "job"), "start", "328-spec"],
                          capture_output=True, text=True, encoding="utf-8")
    assert res2.returncode == 0, res2.stdout + res2.stderr
    saved2 = json.loads((JOBS / "328-spec" / "job.json").read_text(encoding="utf-8"))
    assert saved2["stage_runs"] == saved["stage_runs"], saved2["stage_runs"]

    # Refuses waiting/terminal stages
    seed_job("328-wait", 329, "needs-human", 1, "0.1.0+aaaaaaa")
    bad = subprocess.run([sys.executable, str(BIN / "job"), "start", "328-wait"],
                         capture_output=True, text=True, encoding="utf-8")
    assert bad.returncode == 1 and "needs-human" in bad.stderr, bad.stdout + bad.stderr


def test_run_step_records_resumed_identity_before_stage_runs():
    events_file = JOBS / "events.jsonl"
    if events_file.exists():
        events_file.unlink()
    for job_id, issue, stage, rnd in (("328-run-spec", 330, "spec", 0), ("328-run-build", 331, "build", 1)):
        seed_job(job_id, issue, stage, rnd, "0.1.0+aaaaaaa")
        before_events = [r for r in rows(events_file) if r.get("job") == job_id]
        assert len(before_events) == 1, before_events

        runner = """
import json, os, runpy, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
g = runpy.run_path(sys.argv[1], run_name="run_under_test")["step"].__globals__
seen = {}
def fake_run_agent(j, agent, message, **kw):
    saved = json.loads((g["JOBS"] / j["id"] / "job.json").read_text(encoding="utf-8"))
    seen["agent"] = agent
    seen["stage_runs"] = saved["stage_runs"]
    return False  # stop after recording what was on disk before the stage ran
g["run_agent"] = fake_run_agent
g["proc"].schedule_open = lambda *a: True
g["proc"].holdouts_on = lambda *a: False
j = g["load"](sys.argv[2])
g["step"](j)
print(json.dumps(seen))
"""
        res = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", runner, str(BIN / "run"), job_id],
            capture_output=True, text=True, encoding="utf-8",
        )
        assert res.returncode == 0, res.stdout + res.stderr
        seen = json.loads(res.stdout.strip().splitlines()[-1])
        expected_agent = "spec-writer" if stage == "spec" else "builder"
        assert seen["agent"] == expected_agent, seen
        assert seen["stage_runs"] == [
            {"stage": stage, "round": rnd, "hsf": "0.1.0+aaaaaaa"},
            {"stage": stage, "round": rnd, "hsf": IDENTITY},
        ], seen
        after_events = [r for r in rows(events_file) if r.get("job") == job_id]
        assert after_events == before_events, f"expected transition records preserved: {after_events}"


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
        print("all passed")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
