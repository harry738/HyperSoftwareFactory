"""A claim whose run process is gone is reclaimed at once (RM-014): a hard-killed run never runs its finally, and
its job must not stay held until the lease runs out. A live run's claim, or an owner that is not run-<pid>-<hex>,
still holds until it expires, as does a dead run's claim while the job has an open reservation younger than the
attempt life (its stage may outlive the run), or when the caller gives no attempt life.

Run from anywhere: python factory/test_claim_dead_owner.py
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import claim  # noqa: E402


def held_by(owner):
    d = Path(tempfile.mkdtemp(prefix="factory-claim-dead-test-"))
    (d / "claims").mkdir()
    (d / "claims" / "job-1.json").write_text(json.dumps({"owner": owner, "expires_at": time.time() + 15600}))
    return d


def test_a_dead_runs_claim_is_reclaimed_and_logged():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()  # its pid now names no process
    d = held_by(f"run-{p.pid}-0123abcd")
    (d / "reservations.json").write_text(json.dumps({"r1": {"job": "job-2", "at": time.time()},
                                                     "r2": {"job": "job-1", "at": time.time() - 100}}))
    took, old = claim.claim(d, "job-1", "next-run", 60, 50)
    assert took and old["owner"] == f"run-{p.pid}-0123abcd", old
    row = json.loads((d / "events.jsonl").read_text().splitlines()[-1])
    assert (row["type"], row["expired_owner"], row["owner"], row["reason"]) == \
        ("claim-reclaimed", f"run-{p.pid}-0123abcd", "next-run", "owner process gone"), row


def test_a_dead_runs_claim_holds_while_its_attempt_may_run():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    for reservations in ({"r1": {"job": "job-1", "at": time.time()}}, "not json", {"r1": {"job": "job-1"}}, None):
        d = held_by(f"run-{p.pid}-0123abcd")
        if reservations is not None:
            (d / "reservations.json").write_text(json.dumps(reservations) if isinstance(reservations, dict)
                                                 else reservations)
        life = None if reservations is None else 7800
        took, holder = claim.claim(d, "job-1", "next-run", 60, life)
        assert not took and holder["owner"] == f"run-{p.pid}-0123abcd", (reservations, holder)
        assert not (d / "events.jsonl").exists()


def test_a_live_runs_claim_and_other_owners_still_hold():
    for owner in (f"run-{os.getpid()}-0123abcd", "other-run", "run-0-0123abcd", "run-12x-0123abcd"):
        took, holder = claim.claim(held_by(owner), "job-1", "next-run", 60, 7800)
        assert not took and holder["owner"] == owner, (owner, holder)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
