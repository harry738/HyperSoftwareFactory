"""The shadow council's agreement report (RM-066, slice 9b): how often each seat and the tally agreed with what the
operator then did. Report only, like `factory grade`: it reads a project's jobs folder and writes nothing.

  options(args) -> dict | None                      `[--last N] [--json]`, or None for anything else
  report(jobs, last, decision_days, now) -> dict    every council 9a recorded, with its outcome, and the agreement
                                                    over the last N decided councils
  text(report) -> str                               the plain-text form `factory council-report` prints

A council's outcome is the first decisive event for its job after the council started, within decision_days:
MERGE (a `to: merged` row), REWRITE (a person's feedback: a needs-human -> build row whose feedback-<k>.md, the newest
written by the row's time, says `From @<login>` or `From a review on the pull request`), ESCALATE (a `to: rejected` row). Feedback from CI or the PR
policy is not a person's and is passed over. With none, the council is undecided; a skipped council is listed only.
"""

import json
from datetime import datetime, timedelta, timezone

PEOPLE = ("From @", "From a review on the pull request")
POSITIONS = ("MERGE", "REWRITE", "ESCALATE")


def options(args):
    opts, args = {"--last": 20, "--json": False}, list(args)
    while args:
        a = args.pop(0)
        if a == "--json":
            opts["--json"] = True
        elif a == "--last" and args and args[0].isascii() and args[0].isdigit() and int(args[0]) > 0:
            opts["--last"] = int(args.pop(0))
        else:
            return None
    return opts


def _at(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _person(jobs, job, k):
    try:
        lines = (jobs / job / f"feedback-{k}.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return next((ln for ln in lines if ln.strip() and not ln.startswith("#")), "").startswith(PEOPLE)


def _sent(jobs, job, at, after):
    """The k of the feedback-<k>.md a needs-human -> build row at `at` sent: the newest one written by then, past
    `after` (the last one paired). Counting rows drifts: `job merge-main` writes feedback-<k>.md on review -> build
    too. `job` writes the file just before it logs the row, whose `at` is cut to the second, hence the + 1.
    ponytail: a jobs folder copied without its mtimes pairs nothing, so those councils read undecided."""
    best, cut = None, at.timestamp() + 1
    for f in (jobs / job).glob("feedback-*.md"):
        try:
            n, t = int(f.stem[9:]), f.stat().st_mtime
        except (ValueError, OSError):
            continue
        if n > after and t < cut and (best is None or n > best):
            best = n
    return best


def _decisions(jobs):
    """Per job, its decisive stage changes in order: (time, MERGE | REWRITE | ESCALATE)."""
    out, rounds, k = {}, {}, {}
    path = jobs / "events.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            r = json.loads(line)
            if not isinstance(r, dict) or r.get("type") or not r.get("job"):
                continue  # typed rows (council, mcp) are not stage changes
            at, job = _at(r["at"]), r["job"]
        except (ValueError, KeyError, TypeError):
            continue
        prev, rounds[job] = rounds.get(job), r.get("round")
        if r.get("to") == "merged":
            kind = "MERGE"
        elif r.get("to") == "rejected":
            kind = "ESCALATE"
        elif r.get("from") == "needs-human" and r.get("to") == "build" and (prev is None or (r.get("round") or 0) > prev):
            # feedback starts a new round and `job retry` does not; the row's file is found by time, not by count
            sent = _sent(jobs, job, at, k.get(job, 0))
            if sent is None:
                kind = "undecided"  # whose feedback it was is unknown: never guess an outcome
            else:
                k[job] = sent
                kind = "REWRITE" if _person(jobs, job, sent) else None
        else:
            kind = None
        if kind:
            out.setdefault(job, []).append((at, kind))
    return out


def report(jobs, last=20, decision_days=14, now=None):
    if isinstance(decision_days, bool) or not isinstance(decision_days, (int, float)) or decision_days <= 0:
        raise ValueError(f"council.decision_days {decision_days!r} is not a positive number")
    now = _at(now) if isinstance(now, str) else now or datetime.now(timezone.utc)
    decisions, councils = _decisions(jobs), []
    for f in jobs.glob("*/council/round-*/record.json"):
        rec = _json(f)
        try:
            start = _at(rec["started"])
        except (TypeError, KeyError, ValueError):
            continue
        if rec.get("skipped"):
            outcome = "skipped"
        else:
            end = start + timedelta(days=decision_days)
            outcome = next((kind for at, kind in decisions.get(rec.get("job") or f.parts[-4], [])
                            if start <= at <= end and at <= now), "undecided")
        seats = {s: ((v.get("r2") or {}).get("position") or "INVALID") for s, v in (rec.get("seats") or {}).items()}
        councils.append({"job": rec.get("job") or f.parts[-4], "round": rec.get("round"), "started": rec["started"],
                         "tally": (rec.get("tally") or {}).get("position"), "seats": seats, "outcome": outcome})
    councils.sort(key=lambda c: c["started"])
    decided = [c for c in councils if c["outcome"] in POSITIONS][-last:]
    seats = {}
    for c in decided:
        for s, p in c["seats"].items():
            row = seats.setdefault(s, {"agree": 0, "of": 0, "invalid": 0})
            row["of"] += 1
            row["agree"] += p == c["outcome"]  # INVALID never matches: a disagreement
            row["invalid"] += p == "INVALID"
    return {"last": last, "decision_days": decision_days, "councils": councils, "decided": len(decided),
            "undecided": sum(c["outcome"] == "undecided" for c in councils),
            "skipped": sum(c["outcome"] == "skipped" for c in councils),
            "tally": {"agree": sum(c["tally"] == c["outcome"] for c in decided), "of": len(decided)}, "seats": seats}


def _rate(row):
    return f"{row['agree']}/{row['of']}" + (f" ({100 * row['agree'] // row['of']}%)" if row["of"] else "")


def text(rep):
    lines = [f"council agreement over the last {rep['decided']} decided councils (of up to {rep['last']}); "
             f"undecided {rep['undecided']}, skipped {rep['skipped']}",
             f"  tally  {_rate(rep['tally'])}"]
    lines += [f"  {s}  {_rate(r)}, invalid {r['invalid']}" for s, r in sorted(rep["seats"].items())]
    lines += [""] + [f"  {c['started']}  {c['job']} round {c['round']}  tally {c['tally'] or '-'}  -> {c['outcome']}"
                     for c in rep["councils"]]
    return "\n".join(lines)
