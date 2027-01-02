"""The shadow council's agreement, counted strictly (RM-066, multi-lab design slice 9b). council.py pairs each council
with what the operator then did; this keeps its report and its keys, takes out what would flatter the council, and
survives a damaged row or record.

Usage: python factory/bin/council_report.py <project> [--last N] [--json]     reads $FACTORY_HOME, writes nothing

  report(jobs, last, decision_days, now) -> dict    council.report()'s dict, with the changes below
  text(report) -> str                               council.text()'s lines and one for what was not counted

The outcomes are the design's table (section 5.6). Changed from council.report():
  factory   an end with no decision by the operator is `undecided`, as the table's last row has it, with `factory` set:
            a merge that `job merge` made itself (it notes that in job.json's `watch`; a PR it finds merged on GitHub
            leaves none, and is MERGE from any stage), and a close by another PR, or by nobody who can be named. An
            issue closed by hand is the operator turning the job down: ESCALATE
  unread    a merge or feedback that does not show whose it was is `undecided` too
  lost      a council that sat and handed its job on but left no readable record.json is listed, and counts as a
            disagreement once its job is decided, instead of vanishing from the total
  tally     agrees only when most seats took that position: ESCALATE is also run's answer to a tie or a missing seat,
            and a council that said nothing is not right because the operator closed the job
  open      no decision yet, inside decision_days; `undecided` is only for a window that has passed
  tally_without_closed    the same tally without the jobs the operator closed (design open question 9)
A damaged row, or one naming a job that can have no folder, is passed over and counted in `damaged`, and a damaged part
of a record agrees with nothing. Only `round-<n>` as run writes it is a council's folder: any other is a copy.
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import council
import proc

DAMAGED = (OSError, ValueError, KeyError, TypeError, RecursionError)  # RecursionError: JSON nested too deeply
# a job's folder name, never a path out of the jobs folder, nor longer than a name can be: looking for that raises
JOB = re.compile(r"\w[\w.-]{0,254}", re.ASCII)
ROUND = re.compile(r"round-([1-9][0-9]*)")  # int() alone takes round-01 and round-+1 too
FACTORY = ("From CI on the pull request", "From the PR policy", "From the factory: ")  # job's other feedback signatures


def _events(jobs):
    """The rows of events.jsonl that name a job and a time, and how many lines should and do not. A `round` that is not
    a whole number is None."""
    path, rows, damaged = jobs / "events.jsonl", [], 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []:
        try:
            r = json.loads(line)
            council._at(r["at"])
        except DAMAGED:
            damaged += bool(line.strip())
            continue
        if isinstance(r.get("job"), str) and JOB.fullmatch(r["job"]):
            rows.append({**r, "round": r["round"] if type(r.get("round")) is int else None})
        else:
            damaged += not r.get("type") or r["type"] == "council"  # the rows read here; another type may name no job
    return rows, damaged


def _lines(path):
    """The file's lines that are not blank, or [] when it cannot be read. `job` writes in the host's own encoding, so a
    byte that is not UTF-8 is replaced: what is asked for is the signature at the top, which is ASCII."""
    try:
        return [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    except OSError:
        return []


def _turned_down(folder):
    """Whether a person turned the job down: `job reject` signs rejection.md `By @<login>`, and `job superseded`, which
    signs `By the factory`, says so when it finds the issue closed and no PR that closed it."""
    _, by, why, *_ = [*_lines(folder / "rejection.md"), "", "", ""]
    return by.startswith("By @") or by.startswith("By the factory") and "closed (GitHub reports no closing PR)" in why


def _merged_by(folder):
    """The kind of a merge from `merging`, by the job.json saved with it: "factory" when `job merge` noted that it made
    the merge itself, MERGE when it did not, and "undecided" when that cannot be read.
    ponytail: a merge made just before `job` died is found merged by the next run, and counts as the operator's."""
    try:
        job = json.loads((folder / "job.json").read_text(encoding="utf-8", errors="replace"))
    except DAMAGED:
        return "undecided"
    if isinstance(job, dict) and "watch" in job:
        return "factory"
    return "MERGE" if isinstance(job, dict) and job.get("stage") == "merged" else "undecided"


def _decisions(jobs, rows):
    """council._decisions() over checked rows: per job, (time, kind) in order. "factory" is an end that shows no
    decision by the operator, and "undecided" a merge or feedback that does not show whose it was."""
    out, rounds, sent = {}, {}, {}
    for r in rows:
        if r.get("type"):
            continue
        at, job, old, new, kind = council._at(r["at"]), r["job"], r.get("from"), r.get("to"), None
        prev, rounds[job] = rounds.get(job), r["round"]
        if new == "merged":
            kind = "MERGE" if isinstance(old, str) and old != "merging" else _merged_by(jobs / job)
        elif new == "rejected":
            kind = "ESCALATE" if _turned_down(jobs / job) else "factory"
        elif old == "needs-human" and new == "build" and (None in (prev, r["round"]) or r["round"] > prev):
            try:
                k = council._sent(jobs, job, at, sent.get(job, 0))
            except (OSError, ValueError):  # the job's folder cannot be listed
                k = None
            by = ""
            if k is not None:
                sent[job] = k
                by = next((ln for ln in _lines(jobs / job / f"feedback-{k}.md") if not ln.startswith("#")), "")
            # CI's, the PR policy's and merge-main's are passed over; one that names nobody may be a person's
            kind = "REWRITE" if by.startswith(council.PEOPLE) else None if by.startswith(FACTORY) else "undecided"
        if kind:
            out.setdefault(job, []).append((at, kind))
    return out


def _position(answer):
    p = answer.get("position") if isinstance(answer, dict) else None
    return p if p in council.POSITIONS else None


def _councils(jobs):
    """Each council whose record.json can be read, under the job and round of the folder run wrote it in, so that one
    council is one entry whatever its record says of itself."""
    for f in jobs.glob("*/council/round-*/record.json"):
        name = ROUND.fullmatch(f.parent.name)
        if not name:
            continue
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
            council._at(rec["started"])
        except DAMAGED:
            continue
        seats = rec["seats"] if isinstance(rec.get("seats"), dict) else {}
        second = {s: a.get("r2") if isinstance(a, dict) else None for s, a in seats.items()}
        yield {"job": f.parts[-4], "round": int(name[1]), "started": rec["started"],
               "tally": _position(rec.get("tally")), "seats": {s: _position(a) or "INVALID" for s, a in second.items()},
               "outcome": "skipped" if rec.get("skipped") else None}


def _agreement(councils):
    agree = sum(c["tally"] == c["outcome"] and list(c["seats"].values()).count(c["outcome"]) * 2 > len(c["seats"])
                for c in councils)
    return {"agree": agree, "of": len(councils)}


def _window(days):
    """decision_days as a timedelta, or ValueError."""
    if isinstance(days, bool) or not isinstance(days, (int, float)) or not days > 0:
        raise ValueError(f"council.decision_days {days!r} is not a positive number")
    try:
        return timedelta(days=days)
    except OverflowError:
        raise ValueError(f"council.decision_days {days!r} is too long") from None


def report(jobs, last=20, decision_days=14, now=None):
    jobs, window = Path(jobs), _window(decision_days)
    now = council._at(now) if isinstance(now, str) else now or datetime.now(timezone.utc)
    (rows, damaged), councils = _events(jobs), list(_councils(jobs))
    decisions, sat, left = _decisions(jobs, rows), {}, set()
    for r in rows:
        key = (r["job"], r["round"])
        if r.get("type") == "council" and r.get("event") != "skip" and r["round"] is not None:
            sat.setdefault(key, r["at"])
        elif not r.get("type") and r.get("from") == "council":
            left.add(key)
    lost = left - {(c["job"], c["round"]) for c in councils}  # a council still sitting has not left its stage
    councils += [{"job": job, "round": rnd, "started": at, "tally": None, "seats": {}, "outcome": None, "lost": True}
                 for (job, rnd), at in sat.items() if (job, rnd) in lost]
    for c in councils:
        if c["outcome"] == "skipped":
            continue
        start = council._at(c["started"])
        kind = next((k for at, k in decisions.get(c["job"], []) if start <= at <= now and at - start <= window), None)
        if kind == "factory":
            c["factory"], kind = True, "undecided"
        c["outcome"] = kind or ("undecided" if now - start > window else "open")
    councils.sort(key=lambda c: c["started"])
    decided = [c for c in councils if c["outcome"] in council.POSITIONS][-last:]
    seats = {}
    for c in decided:
        for s, p in c["seats"].items():
            row = seats.setdefault(s, {"agree": 0, "of": 0, "invalid": 0})
            row["of"] += 1
            row["agree"] += p == c["outcome"]
            row["invalid"] += p == "INVALID"
    return {"last": last, "decision_days": decision_days, "councils": councils, "decided": len(decided), "seats": seats,
            "tally": _agreement(decided), "damaged": damaged,
            "tally_without_closed": _agreement([c for c in decided if c["outcome"] != "ESCALATE"]),
            **{o: sum(c["outcome"] == o for c in councils) for o in ("undecided", "skipped", "open")},
            **{flag: sum(c.get(flag, False) for c in councils) for flag in ("lost", "factory")}}


def text(rep):
    head, tally, *rest = council.text(rep).split("\n")
    lines = [head, tally, f"  tally without the jobs the operator closed  {council._rate(rep['tally_without_closed'])}",
             f"  not counted: open {rep['open']}, undecided {rep['undecided']} ({rep['factory']} ended by the factory); "
             f"counted as a disagreement: lost {rep['lost']}"]
    if rep["damaged"]:
        lines.append(f"  {rep['damaged']} lines of events.jsonl cannot be read: a decision may be missing")
    return "\n".join(lines + rest)


def main(argv):
    try:
        opts = council.options(argv[1:]) if argv else None
    except ValueError:  # str.isdigit takes a superscript two, and int does not
        opts = None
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
    except (OSError, ValueError, RecursionError) as e:  # RecursionError: a config.json nested too deeply
        sys.exit(f"council-report: {e}")
    sys.stdout.reconfigure(errors="backslashreplace")  # a damaged seat name may be one this output cannot encode
    print(json.dumps(rep, indent=2) if opts["--json"] else text(rep))


if __name__ == "__main__":
    main(sys.argv[1:])
