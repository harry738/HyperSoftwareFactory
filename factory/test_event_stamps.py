"""The claim-reclaimed (RM-014) and cleanup (RM-083) rows in events.jsonl carry `hsf` and the run's `policy_id`, as
every other events.jsonl row does.

Run from anywhere: python factory/test_event_stamps.py
No network, token, gh or claude.
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import claim  # noqa: E402
import cleanup  # noqa: E402
import proc  # noqa: E402

os.environ["FACTORY_POLICY"] = "policy-test-1"


def rows(jobs):
    return [json.loads(line) for line in (jobs / "events.jsonl").read_text(encoding="utf-8").splitlines()]


def test_a_claim_reclaimed_row_is_stamped():
    jobs = Path(tempfile.mkdtemp(prefix="factory-stamps-test-"))
    assert claim.claim(jobs, "job-1", "run-a", 0)[0]
    time.sleep(0.01)
    assert claim.claim(jobs, "job-1", "run-b", 60)[0]
    [row] = rows(jobs)
    assert row["type"] == "claim-reclaimed"
    assert row["hsf"] == proc.hsf() and row["policy_id"] == "policy-test-1", row


def test_a_cleanup_row_is_stamped():
    work = Path(tempfile.mkdtemp(prefix="factory-stamps-test-"))
    jobs, area, outside = work / "jobs", work / "worktrees", work / "elsewhere"
    for d in (jobs / "job-1", area, outside):
        d.mkdir(parents=True)
    (jobs / "job-1" / "job.json").write_text(json.dumps(
        {"id": "job-1", "issue": 1360, "stage": "merged", "worktree": str(outside)}), encoding="utf-8")
    cleanup.sweep(jobs, area)
    [row] = rows(jobs)
    assert row["type"] == "cleanup" and row["result"] == "refused"
    assert row["hsf"] == proc.hsf() and row["policy_id"] == "policy-test-1", row


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
