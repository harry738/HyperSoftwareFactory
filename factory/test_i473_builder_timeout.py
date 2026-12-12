"""Issue #473: a builder that hits the stage time limit after writing STATUS: READY, with its commits in place, goes
to the gate; one that hits it with no READY build.md, or in a later round with only round 1's READY, stops as before;
and a stage that `job retry` put back and that stops again with the branch where it was says so in decision.md and in
the next retry preview.

Run from anywhere: python factory/test_i473_builder_timeout.py
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_run as e2e  # noqa: E402

NOTHING = "Nothing changed since the last stop"


def into_build(n):
    """Issue n's job, waiting in build: its builder failed once, so the next run starts the builder first."""
    e2e.label(n)
    res = e2e.factory("run", "demo", FAKE_FAIL="builder")
    assert res.returncode == 1 and e2e.job_for_issue(n)["stage"] == "build", res.stdout + res.stderr


def timed_out(**fake):
    e2e.config(stage_timeout_minutes=0.5)  # 30 s: the runaway builder runs for 120 s
    try:
        res = e2e.factory("run", "demo", **fake)
    finally:
        e2e.config(stage_timeout_minutes=2)
    assert res.returncode == 0, res.stdout + res.stderr
    return res


def decision(n):
    return (e2e.JOBS / e2e.job_for_issue(n)["id"] / "decision.md").read_text()


def builder_rows(n):
    path = e2e.JOBS / e2e.job_for_issue(n)["id"] / "usage.jsonl"
    return [r for r in map(json.loads, path.read_text().splitlines()) if r["agent"] == "builder"]


def test_a_ready_build_at_the_time_limit_goes_to_the_gate():
    into_build(96)
    res = timed_out(FAKE_RUNAWAY_AFTER="builder")
    assert "build.md says STATUS: READY: the build goes to the gate" in res.stdout, res.stdout + res.stderr
    assert builder_rows(96)[-1]["class"] == "timeout", builder_rows(96)
    j = e2e.job_for_issue(96)
    assert j.get("pr") and "stopped_in" not in j and j["gate"] == "PASS", j
    assert decision(96).startswith("APPROVE"), decision(96)  # reviewed and approved, not handed over at the limit


def test_a_later_round_stops_on_round_1s_ready_and_goes_to_the_gate_on_its_own_after_a_retry():
    e2e.label(98)  # round 1 fails the gate; round 2's builder commits a first fix, adds to build.md, and runs away
    res = timed_out(FAKE_GATE_FAIL="1", FAKE_RUNAWAY_UNCOMMITTED="builder", FAKE_PARTIAL="1")
    j = e2e.job_for_issue(98)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "build" and j["round"] == 2, j
    assert "goes to the gate" not in res.stdout and "ran past its" in decision(98), res.stdout + decision(98)
    assert not (e2e.JOBS / j["id"] / "round-2" / "checks.md").exists(), "round 2 went to the gate half built"
    assert (e2e.JOBS / j["id"] / "build.md").read_text().startswith("STATUS: BUILDING round 2")
    assert "back in build" in e2e.retry(j["id"])
    res = timed_out(FAKE_RUNAWAY_AFTER="builder")  # the fix is committed already: READY with no new commit, then busy
    assert "build.md says STATUS: READY: the build goes to the gate" in res.stdout, res.stdout + res.stderr
    j = e2e.job_for_issue(98)
    assert j["round"] == 2 and "stopped_in" not in j and j["gate"] == "PASS", j


def test_a_spec_stage_retried_that_stops_again_unchanged_says_so():
    e2e.label(95)
    timed_out(FAKE_RUNAWAY="spec-writer")
    j = e2e.job_for_issue(95)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "spec", j
    assert "back in intake" in e2e.retry(j["id"])
    timed_out(FAKE_RUNAWAY="spec-writer")  # intake and route again, then the same spec stop
    j = e2e.job_for_issue(95)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "spec", j
    assert NOTHING in decision(95), decision(95)


def test_a_build_with_no_ready_build_md_stops_and_a_retry_that_changes_nothing_says_so():
    into_build(97)
    timed_out(FAKE_RUNAWAY="builder")  # runs away before it commits or writes build.md
    j = e2e.job_for_issue(97)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "build" and not j.get("pr"), j
    assert "ran past its" in decision(97) and NOTHING not in decision(97), decision(97)
    assert "back in build" in e2e.retry(j["id"])
    timed_out(FAKE_RUNAWAY="builder")  # the same stop again, the branch where the retry found it
    j = e2e.job_for_issue(97)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "build", j
    assert "ran past its" in decision(97) and NOTHING in decision(97) and "job feedback" in decision(97), decision(97)
    shown = subprocess.run([sys.executable, str(e2e.BIN / "job"), "retry", j["id"]],
                           env=e2e.env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert shown.returncode == 0 and NOTHING in shown.stdout and "approve exactly this" in shown.stdout, shown.stdout


if __name__ == "__main__":
    e2e.set_up()
    e2e.test_onboard_registers_clones_and_reports()
    e2e.config(stage_budget_usd=1)  # a failed or timed-out stage is charged the stage budget: keep inside the job's
    res = e2e.factory("run", "demo")  # issue 1, labelled by set_up, out of the way first
    assert res.returncode == 0, res.stdout + res.stderr
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
