"""A recorded red base stays red until every check on the newest commit has passed (RM-008). A check that was
cancelled, never started or is stale has finished, but it proves nothing.

Run from anywhere: python factory/test_red_base_outcomes.py
No network: real `job line` runs with a temporary FACTORY_HOME and a stand-in for `gh`.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FAKE_GH = r'''
import json, os, sys
runs = json.loads(os.environ["FAKE_RUNS"])
print(json.dumps({"total_count": len(runs), "check_runs": runs} if "/check-runs" in sys.argv[2] else {"statuses": []}))
'''


def line(outcomes, was=("tests",)):
    """Run `job line` with these check outcomes on the base. (stdout, what is recorded as red afterwards)."""
    with tempfile.TemporaryDirectory() as t:
        home, jobs = Path(t) / "home", Path(t) / "home" / "work" / "demo" / "jobs"
        for folder in (home / "projects" / "demo", home / "work" / "demo" / "repo", jobs):
            folder.mkdir(parents=True)
        (home / "projects" / "demo" / "config.json").write_text((ROOT / "config.json").read_text(encoding="utf-8"),
                                                                encoding="utf-8")
        (Path(t) / "gh.py").write_text(FAKE_GH)
        red = jobs / "red-base.json"
        if was:
            red.write_text(json.dumps(list(was)))
        runs = [{"id": n, "name": f"check-{n}", "status": "completed" if outcome else "in_progress",
                 "conclusion": outcome} for n, outcome in enumerate(outcomes)]
        env = dict(os.environ, FACTORY_HOME=str(home), FACTORY_PROJECT="demo", FAKE_RUNS=json.dumps(runs),
                   FACTORY_GH=f'"{sys.executable}" "{Path(t) / "gh.py"}"')
        res = subprocess.run([sys.executable, str(ROOT / "bin" / "job"), "line"], capture_output=True, text=True, env=env)
        assert res.returncode == 0, res.stdout + res.stderr
        return res.stdout, json.loads(red.read_text()) if red.exists() else []


def test_a_finished_check_that_did_not_pass_does_not_clear_a_red_base():
    for outcome in ("cancelled", "startup_failure", "action_required", "stale", "an outcome GitHub adds later", None):
        out, red = line(["success", outcome])
        assert red == ["tests"] and "line cleared" not in out, (outcome, out, red)


def test_the_message_names_the_check_that_keeps_it_red_and_the_way_out():
    out, _ = line(["success", "cancelled", "stale"])
    assert "check-1, check-2 finished without passing" in out and "rerun" in out and "check-0" not in out, out
    for outcomes in (["success", "cancelled", None], []):  # still running or not started: it may yet decide by itself
        assert line(outcomes) == ("line: nothing\n", ["tests"]), outcomes


def test_passing_outcomes_clear_it():
    out, red = line(["success", "neutral", "skipped"])
    assert red == [] and "line cleared: main is green" in out, (out, red)


def test_a_check_that_proves_nothing_does_not_stop_a_line_that_was_running():
    out, red = line(["success", "cancelled"], was=())
    assert (out, red) == ("line: nothing\n", []), (out, red)


def test_a_failure_still_replaces_what_was_recorded():
    out, red = line(["cancelled", "failure", None])
    assert red == ["check-1"], (out, red)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("all passed")
