"""Checks that `factory run` syncs the roadmap before it picks up work (RA-1, slice 4): the sync's
counts are in the run's output, every sync is a line in roadmap.runs.jsonl, and a refused, halted
or failed sync is reported while the run goes on to do its jobs.

Run from anywhere: python factory/test_roadmap_run.py
Uses the harness of factory/test_run.py: stand-ins for gh and claude, a local bare repo as origin.
Needs git and bash. No GitHub access and no model calls.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_run as t  # noqa: E402

ROADMAP = t.CONF / "roadmap.json"
RUNS = t.CONF / "roadmap.runs.jsonl"
DOC = {"version": 1, "scoring": {"value": 1, "confidence": 1, "effort": 1}, "items": [
    {"id": "R1.1", "title": "Item R1.1", "value": 3, "confidence": 1, "effort": 2, "depends_on": [],
     "blocker": False, "pinned": False, "never_queue": False, "source": "operator", "closed": None,
     "evidence": [], "notes": ""}]}


def runs():
    return [json.loads(line) for line in RUNS.read_text(encoding="utf-8").splitlines()] if RUNS.exists() else []


def run(n=None, **extra):
    """factory run, after labelling issue n so the run has a job to do."""
    if n:
        t.label(n)
    res = t.factory("run", "demo", **extra)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout.splitlines()


def first_stage(lines, n):
    return min(i for i, line in enumerate(lines) if f"#{n}" in line)


def test_a_project_without_a_roadmap_writes_no_roadmap_file():
    run()
    assert not any((t.CONF / name).exists() for name in
                   ("roadmap.status.json", "ROADMAP.md", "roadmap.runs.jsonl")), list(t.CONF.iterdir())


def test_a_run_syncs_the_roadmap_before_its_jobs():
    ROADMAP.write_text(json.dumps(DOC))
    lines = run(2)
    synced = [i for i, line in enumerate(lines) if line.startswith("synced: ")]
    assert len(synced) == 1 and lines[synced[0]].endswith(": 1 items, 0 unmapped, 0 mismatches"), lines
    assert synced[0] < first_stage(lines, 2), lines
    assert (t.CONF / "roadmap.status.json").exists() and (t.CONF / "ROADMAP.md").exists()
    [line] = runs()
    assert line["origin"] == "run" and line["outcome"] == "ok" and line["items"]["planned"] == 1, line
    assert t.job(2)["stage"] == "needs-human", t.job(2)  # the job ran as before


def test_an_invalid_roadmap_is_reported_and_the_run_does_its_jobs():
    ROADMAP.write_text(json.dumps(dict(DOC, version=2)))
    lines = run(3)
    assert any(line.startswith("roadmap: the sync failed (exit 1)") for line in lines), lines
    assert runs()[-1]["outcome"] == "invalid" and runs()[-1]["origin"] == "run", runs()
    assert t.job(3)["stage"] == "needs-human", t.job(3)


def test_a_halted_read_is_reported_and_the_run_does_its_jobs():
    ROADMAP.write_text(json.dumps(DOC))
    lines = run(4, FAKE_GH_FAIL="issue list --state all")  # the sync's read only, not the queue's
    assert any(line.startswith("roadmap: gh issue list failed") for line in lines), lines
    assert any(line.startswith("roadmap: the sync failed (exit 2)") for line in lines), lines
    assert runs()[-1]["outcome"] == "halted", runs()
    assert t.job(4)["stage"] == "needs-human", t.job(4)


def test_an_unexpected_error_does_not_stop_the_run():
    view = t.CONF / "ROADMAP.md"
    view.unlink()
    view.mkdir()  # the sync cannot write its view over a folder
    try:
        lines = run(5)
    finally:
        view.rmdir()
        (t.CONF / "ROADMAP.md.tmp").unlink(missing_ok=True)
    assert any(line.startswith("roadmap: the sync failed (exit 3)") for line in lines), lines
    assert runs()[-1]["outcome"] == "error", runs()
    assert t.job(5)["stage"] == "needs-human", t.job(5)


def test_every_run_appends_one_line():
    before = RUNS.read_bytes()
    run()
    after = RUNS.read_bytes()
    assert after.startswith(before) and len(runs()) == 5, runs()
    assert [r["outcome"] for r in runs()] == ["ok", "invalid", "halted", "error", "ok"], runs()
    assert all(r["origin"] == "run" for r in runs()), runs()


def test_a_sync_adds_no_model_call():
    before = len(t.calls())
    run()
    assert len(t.calls()) == before, t.calls()[before:]


if __name__ == "__main__":
    began = time.monotonic()
    t.set_up()
    t.test_onboard_registers_clones_and_reports()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print(f"total  {time.monotonic() - began:.0f}s")
    print("all passed")
