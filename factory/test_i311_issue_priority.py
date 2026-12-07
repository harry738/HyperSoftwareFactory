"""Issue #311: `factory run <project> <issue>` offers a free concurrency slot to the named issue
ahead of lower-numbered queued issues, and prints why and exits non-zero when no slot is free.

Run from anywhere: python factory/test_i311_issue_priority.py
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_run as e2e  # noqa: E402


def jobs_by_issue():
    return {j["issue"]: j for j in (json.loads(f.read_text(encoding="utf-8")) for f in e2e.JOBS.glob("*/job.json"))}


def queue_rows(*args):
    out = e2e.job_cmd("queue", *args)
    return [line.split("\t") for line in out.splitlines() if "\t" in line]


def run_job(*args, stdin=None):
    return subprocess.run(
        [sys.executable, str(e2e.BIN / "job"), *args],
        input=stdin,
        env=e2e.env(FACTORY_PROJECT="demo"),
        capture_output=True,
        text=True,
    )


def test_named_issue_gets_free_slot_ahead_of_lower_numbered_issues():
    e2e.config(concurrency=1)
    e2e.label(2)
    e2e.label(3)

    # Without an issue argument, `job queue` keeps lowest-number-first order and its existing hold reason.
    rows = queue_rows()
    assert [r[:2] for r in rows] == [["new", "1"], ["hold", "2"], ["hold", "3"]], rows
    assert rows[1][4] == "concurrency 1 reached" and rows[2][4] == "concurrency 1 reached", rows

    # With an issue argument, that issue gets the free slot first.
    rows3 = queue_rows("3")
    assert [r[:2] for r in rows3] == [["new", "3"], ["hold", "1"], ["hold", "2"]], rows3

    res = e2e.factory("run", "demo", "3")
    assert res.returncode == 0, res.stdout + res.stderr
    made = jobs_by_issue()
    assert set(made) == {3}, made
    assert made[3]["stage"] == "needs-human", made[3]


def test_named_issue_fails_nonzero_with_reason_when_slot_is_held():
    # Create a job for issue 1 (starts in `intake`, a running stage) so concurrency=1 is full.
    job1 = e2e.job_cmd("create", "1").strip()

    # No-arg `job queue` still prints the same hold reason as before.
    rows = queue_rows()
    hold2 = next(r for r in rows if r[1] == "2")
    assert hold2[0] == "hold" and hold2[4] == "concurrency 1 reached", rows

    # Named `job queue 2` reports the hold with the concurrency limit and running job id.
    rows2 = queue_rows("2")
    hold2_named = next(r for r in rows2 if r[1] == "2")
    assert hold2_named[0] == "hold" and "concurrency 1 reached" in hold2_named[4] and job1 in hold2_named[4], rows2

    res = e2e.factory("run", "demo", "2")
    assert res.returncode != 0, res.stdout + res.stderr
    assert "#2" in res.stdout and "not started" in res.stdout, res.stdout
    assert "concurrency 1 reached" in res.stdout and job1 in res.stdout, res.stdout

    made = jobs_by_issue()
    assert 2 not in made, made
    assert made[1]["stage"] == "intake", made[1]


def test_wait_named_issue_and_bad_queue_args():
    # Issue 3 is in `wait` (needs-human): naming it keeps today's exit-0 behaviour even while job 1 holds the slot.
    res = e2e.factory("run", "demo", "3")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "not started" not in res.stdout, res.stdout

    # `job queue` refuses non-numeric or extra arguments (fail-closed).
    bad = run_job("queue", "not-a-number")
    assert bad.returncode != 0, bad.stdout + bad.stderr
    extra = run_job("queue", "1", "2")
    assert extra.returncode != 0, extra.stdout + extra.stderr


def test_unnamed_run_keeps_lowest_number_first():
    # Free the slot held by issue 1 by stopping it to needs-human, then queue issue 4 alongside issue 2.
    job1 = jobs_by_issue()[1]["id"]
    stopped = run_job("stop", job1, stdin="free slot for queue order test\n")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    e2e.label(4)

    rows = queue_rows()
    new_or_hold = [r[:2] for r in rows if r[0] in {"new", "hold"}]
    assert new_or_hold == [["new", "2"], ["hold", "4"]], rows

    res = e2e.factory("run", "demo")
    assert res.returncode == 0, res.stdout + res.stderr
    made = jobs_by_issue()
    assert {2, 4} <= set(made), made
    assert made[2]["id"] < made[4]["id"], (made[2]["id"], made[4]["id"])


if __name__ == "__main__":
    e2e.set_up()
    e2e.test_onboard_registers_clones_and_reports()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
