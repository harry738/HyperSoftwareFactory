"""Claims with leases: at most one run works a job at a time (RM-014, slices 1 and 2).

  claim(jobs, job_id, owner, lease)    take the job for `lease` seconds: (True, the expired claim it reclaimed or
                                       None), or (False, the live claim that holds it)
  renew(jobs, job_id, owner, lease)    push the claim's expiry out; False when it is no longer this owner's
  release(jobs, job_id, owner)         drop the claim if it is still this owner's
  heartbeat(jobs, job_id, owner, lease, lost=None)  a with-block: a thread renews the claim every third of its
                                       lease while it runs; the Event it yields (lost, if given) is set once a renewal
                                       finds another owner, or two renewals in a row fail with an OSError
  recover(jobs, owner, stage_of)       at a run's start: drop every other owner's expired claim, each a
                                       `claim-recovered` row naming the job's stage, stage_of(job); returns the rows

A claim is jobs/claims/<job>.json, {"job", "owner", "at", "expires_at"} in epoch seconds, written in one replace
while jobs/claims/claims.lock is held, so two processes can never both take a job. A claim past its expires_at may
be taken by another owner, and that reclaim is a `claim-reclaimed` row in the jobs folder's events.jsonl naming the
expired owner. A claim file that cannot be read is never reclaimed: the job stays held until a person removes it.
A run killed mid-stage stops its heartbeat, so its claim expires within one lease and the next run recovers the job.
"""

import json
import math
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone

import proc

UNREADABLE = {"owner": "an unreadable claim file", "expires_at": float("inf")}  # fail closed: never expires


@contextmanager
def _locked(jobs, job_id):
    """Hold the claims lock and yield the claim's path and its row (None when there is no claim)."""
    folder = jobs / "claims"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "claims.lock").open("w") as f:
        proc.lock(f)
        path = folder / f"{job_id}.json"
        row = None  # no claim file: no claim
        if path.exists():
            try:
                row = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                row = UNREADABLE
            if not _valid(row):  # null, a list, a bool or NaN expiry, no owner: held, never reclaimed
                row = UNREADABLE
        yield path, row


def _valid(row):
    expires = row.get("expires_at") if isinstance(row, dict) else None
    return (isinstance(row, dict) and isinstance(row.get("owner"), str) and row["owner"] != ""
            and type(expires) in (int, float) and math.isfinite(expires))


def _write(path, job_id, owner, lease):
    now = time.time()
    part = path.with_suffix(".part")
    part.write_text(json.dumps({"job": job_id, "owner": owner, "at": now, "expires_at": now + lease}) + "\n",
                    encoding="utf-8")
    os.replace(part, path)


def _log(jobs, event):
    with (jobs / "events.lock").open("w") as held:  # the lock factory/bin/job takes for the same file
        proc.lock(held)
        with (jobs / "events.jsonl").open("a") as f:
            f.write(json.dumps(event) + "\n")


def claim(jobs, job_id, owner, lease):
    with _locked(jobs, job_id) as (path, row):
        if row and row["owner"] != owner and row["expires_at"] > time.time():
            return False, row
        reclaimed = row if row and row["owner"] != owner else None
        if reclaimed:
            event = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "job": job_id,
                     "type": "claim-reclaimed", "expired_owner": row["owner"], "expired_at": row["expires_at"],
                     "owner": owner}
            _log(jobs, event)
        _write(path, job_id, owner, lease)
        return True, reclaimed


def renew(jobs, job_id, owner, lease):
    with _locked(jobs, job_id) as (path, row):
        if not row or row["owner"] != owner:
            return False
        _write(path, job_id, owner, lease)
        return True


def release(jobs, job_id, owner):
    with _locked(jobs, job_id) as (path, row):
        if row and row["owner"] == owner:
            path.unlink()


@contextmanager
def heartbeat(jobs, job_id, owner, lease, lost=None):
    stop, lost = threading.Event(), threading.Event() if lost is None else lost

    def beat():
        errors = 0
        while not stop.wait(lease / 3):
            try:
                if not renew(jobs, job_id, owner, lease):
                    return lost.set()  # another owner holds it now
                errors = 0
            except OSError:  # a passing error (a Windows replace racing a reader) is retried on the next beat
                errors += 1
                if errors >= 2:  # fail closed: two thirds of the lease gone unrenewed, before it can expire
                    return lost.set()
    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield lost
    finally:
        stop.set()
        thread.join()


def recover(jobs, owner, stage_of):
    rows = []
    for path in sorted((jobs / "claims").glob("*.json")):
        with _locked(jobs, path.stem) as (held, row):
            if not row or row is UNREADABLE or row["owner"] == owner or row["expires_at"] > time.time():
                continue
            event = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "job": path.stem,
                     "type": "claim-recovered", "stage": stage_of(path.stem), "expired_owner": row["owner"],
                     "expired_at": row["expires_at"], "owner": owner}
            _log(jobs, event)
            held.unlink()
            rows.append(event)
    return rows
