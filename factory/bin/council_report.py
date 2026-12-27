"""The shadow council's agreement, counted strictly (RM-066, multi-lab design slice 9b). council.py pairs each council
with what the operator then did; this keeps its report and its keys, and takes out what would flatter the council.

Usage: python factory/bin/council_report.py <project> [--last N] [--json]     reads $FACTORY_HOME, writes nothing

  report(jobs, last, decision_days, now) -> dict    council.report()'s dict, with the changes below
  text(report) -> str                               council.text()'s lines and one for what was not counted

Changed from council.report():
  factory   a merge from `merging`, which the factory makes itself, and a close whose rejection.md no person signed
            (`By @<login>`) are not known to be the operator's decision: listed with this outcome, never counted
  lost      a council that sat and handed its job on but left no readable record.json is listed, and counts as a
            disagreement once its job is decided, instead of vanishing from the total
  tally     agrees only when most seats took that position: ESCALATE is also run's answer to a tie or a missing seat,
            and a council that said nothing is not right because the operator closed the job
  open      no decision yet, inside decision_days; `undecided` is only for a window that has passed
  tally_without_closed    the same tally without the jobs the operator closed (design open question 9)
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import council
import proc


def _events(jobs):
    """The rows of events.jsonl that name a job and a time, as council.py reads them."""
    path = jobs / "events.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            r = json.loads(line)
            council._at(r["at"])
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(r.get("job"), str):
            yield r


def _signed(jobs, job):
    """Whether a person rejected the job: `job reject` signs rejection.md `By @<login>`, the factory `By the factory`."""
    try:
        lines = (jobs / job / "rejection.md").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return False
    return next((ln for ln in lines[1:] if ln.strip()), "").startswith("By @")


def _agreement(councils):
    agree = sum(c["tally"] == c["outcome"] and list(c["seats"].values()).count(c["outcome"]) * 2 > len(c["seats"])
                for c in councils)
    return {"agree": agree, "of": len(councils)}


def report(jobs, last=20, decision_days=14, now=None):
    jobs = Path(jobs)
    now = council._at(now) if isinstance(now, str) else now or datetime.now(timezone.utc)
    rep = council.report(jobs, last, decision_days, now)
    councils, decisions = rep["councils"], council._decisions(jobs)
    recorded = {(c["job"], c["round"]) for c in councils}
    by_factory, sat, left = set(), {}, set()
    for r in _events(jobs):
        key = (r["job"], r.get("round"))
        if r.get("type") == "council" and r.get("event") != "skip":
            sat.setdefault(key, r.get("at"))
        elif not r.get("type") and r.get("from") == "council":
            left.add(key)
        if not r.get("type") and (r.get("to") == "merged" and r.get("from") == "merging"
                                  or r.get("to") == "rejected" and not _signed(jobs, r["job"])):
            by_factory.add(r["job"])
    lost = left - recorded  # a council still sitting has not left its stage
    councils += [{"job": job, "round": rnd, "started": at, "tally": None, "seats": {}, "outcome": None, "lost": True}
                 for (job, rnd), at in sat.items() if (job, rnd) in lost]
    for c in councils:
        if c["outcome"] == "skipped":
            continue
        start = council._at(c["started"])
        end = start + timedelta(days=decision_days)
        kind = next((k for at, k in decisions.get(c["job"], []) if start <= at <= min(end, now)), None)
        if kind is None:
            kind = "undecided" if now > end else "open"
        elif kind in ("MERGE", "ESCALATE") and c["job"] in by_factory:
            kind = "factory"
        c["outcome"] = kind
    councils.sort(key=lambda c: c["started"])
    decided = [c for c in councils if c["outcome"] in council.POSITIONS][-last:]
    seats = {}
    for c in decided:
        for s, p in c["seats"].items():
            row = seats.setdefault(s, {"agree": 0, "of": 0, "invalid": 0})
            row["of"] += 1
            row["agree"] += p == c["outcome"]
            row["invalid"] += p == "INVALID"
    return {**rep, "decided": len(decided), "seats": seats, "tally": _agreement(decided),
            "tally_without_closed": _agreement([c for c in decided if c["outcome"] != "ESCALATE"]),
            "lost": sum(c.get("lost", False) for c in councils),
            **{o: sum(c["outcome"] == o for c in councils) for o in ("undecided", "skipped", "open", "factory")}}


def text(rep):
    head, tally, *rest = council.text(rep).split("\n")
    return "\n".join([head, tally, f"  tally without the jobs the operator closed  {council._rate(rep['tally_without_closed'])}",
                      f"  not counted: open {rep['open']}, factory {rep['factory']}; counted as a disagreement: "
                      f"lost {rep['lost']}", *rest])


def main(argv):
    opts = council.options(argv[1:]) if argv else None
    if opts is None:
        sys.exit("usage: council_report.py <project> [--last N] [--json]")
    if not (home := os.environ.get("FACTORY_HOME")):
        sys.exit("council-report: FACTORY_HOME is not set")
    home = Path(home)
    if argv[0] not in {p.name for p in (home / "projects").glob("*") if p.is_dir()}:
        sys.exit(f"council-report: no project {argv[0]!r} in {home / 'projects'}")
    try:
        conf = proc.central_config(home).get("council")
        rep = report(home / "work" / argv[0] / "jobs", opts["--last"],
                     conf.get("decision_days", 14) if isinstance(conf, dict) else 14)
    except (OSError, ValueError) as e:
        sys.exit(f"council-report: {e}")
    print(json.dumps(rep, indent=2) if opts["--json"] else text(rep))


if __name__ == "__main__":
    main(sys.argv[1:])
