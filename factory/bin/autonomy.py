"""The evidence ladder (RM-021, slice 4): the level a project has earned, computed from its own logs. Report only: it
reads the factory home and writes nothing, and no merge path asks it.

  report(home, project, now=None) -> dict   the view: `earned`, each level's criteria with the count needed, the count
                                            there is and the jobs behind it, one row per counted job, `problems`, and
                                            the sha256 of every file it read
  earned(home, project, now=None) -> str    the report's `earned`; "L0" when the report cannot be made at all
  lowest(*levels) -> str                    the lowest of LEVELS given; anything that is not a level is L0
  read(path, problems, now=None)            a JSON-lines file's rows and sha256; each line that is no row is a problem

The rules are in reference/design/rm021-autonomy.md, section 5.1. A project counts only when its config.json says
"autonomy": {"counts": true}, and a job only when it ended, merged or rejected with a PR, after the first policy
revision that says so. Any problem (a line that does not parse, an unreadable config) makes the earned level L0, and
evidence that is missing or out of place is not counted. L4 is not computed. Earned L3 is the first half of the build
plan's L3; the second half is the allowance (RM-064).

Read from <home>: config.json, policy-revisions.jsonl, projects/<project>/config.json and operator-record.jsonl (the
operator's own rows: seeded, review, match), and from work/<project>/jobs/: events.jsonl, grading.jsonl,
verdicts-posted.jsonl, rollback-rehearsals.jsonl, and the round-<N>/ and council/ records of the jobs. No stage writes
verdicts-posted.jsonl or rollback-rehearsals.jsonl yet, so no project can earn more than L1 today.
"""

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import council  # factory/bin/council.py: what each council said and what the operator then did (RM-066)
import proc  # factory/bin/proc.py
import round_record  # factory/bin/round_record.py
from kaizen import when  # a row's `at` as an aware datetime, or None

LEVELS = ("L0", "L1", "L2", "L3-probation", "L3", "L4")  # lowest first
HANDOFF = ("needs-human", "council")  # with a shadow council, job logs the move to a person as a move to council
POSITION = {"merge": "MERGE", "changes": "REWRITE"}  # an operator review's decision, as the council words it


def lowest(*levels):
    return LEVELS[min((LEVELS.index(x) if x in LEVELS else 0 for x in levels), default=0)]


def read(path, problems, now=None):
    """The rows of a JSON-lines file and the sha256 of the bytes they came from; ([], None) when there is no file.
    Each line that is not a JSON object is added to problems, naming the file and line, and so is, given now, one
    without an `at` time up to now."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return [], None
    except OSError as e:
        problems.append(f"{path.name}: unreadable: {e.strerror or type(e).__name__}")
        return [], None
    rows = []
    for n, line in enumerate(data.split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            row = None
        if not isinstance(row, dict):
            problems.append(f"{path.name}:{n}: not a JSON object")
        elif now and not ((at := when(row)) and at <= now):
            problems.append(f"{path.name}:{n}: no `at` time, or one in the future")
        else:
            rows.append(row)
    return rows, hashlib.sha256(data).hexdigest()


def read_config(path, problems):
    try:
        return proc.json_object(path)
    except (OSError, ValueError, RecursionError) as e:
        problems.append(f"{path.name}: {e}")
        return {}


def _counts(config):
    block = config.get("autonomy") if isinstance(config, dict) else None
    return isinstance(block, dict) and block.get("counts") is True


def _round(row):
    return row["round"] if type(row.get("round")) is int else None  # not a bool, which is an int too


def _key(row):
    return (row["job"], _round(row)) if isinstance(row.get("job"), str) and _round(row) is not None else None


def _who(row):  # `factory record` signs its rows with a nonce; a row without one was typed into the file
    return {"job": row["job"], "who": row.get("who"), "via": "factory record" if row.get("nonce") else "hand edit"}


# ---- What one job shows ------------------------------------------------------


def gate_failures(path):
    """What failed in a gate record: setup.sh, checks.sh, the test file scripts/test.sh named as the log's last line
    (by gate's own rule, so a name a test prints does not count), holdouts, protected_paths. Empty unless the record
    says GATE: FAIL. ponytail: a gate failed by the mutation score alone names nothing, so it cannot be a seed."""
    header = round_record.read_gate(path)
    if header.get("GATE") != "FAIL":
        return set()
    text = path.read_text(encoding="utf-8", errors="replace")
    names = {"holdouts"} if header.get("HOLDOUTS", "").startswith("FAIL") else set()
    if re.search(r"^## Protected paths\n- ", text, re.M):
        names.add("protected_paths")
    ran = re.search(r"^## (setup\.sh|checks\.sh)\nExit (-?\d+) in ", text, re.M)
    if ran and ran[2] != "0":
        names.add(ran[1])
        last = re.search(r"\n[ \t]*test\.sh: FAILED (\S+\.py) \(exit (-?\d+)\)\s*\n```\s*\Z", text)
        if last and last[2] == ran[2]:
            names.add(last[1])
    return names


def _left_in(row):
    """The round a stage change ended: job logs the row that sends a job back to build in the round it starts."""
    n = _round(row)
    return None if n is None else n - (row.get("to") == "build")


def _failed_checks(folder, moves):
    rounds = {_left_in(r) for r in moves if r.get("from") == "gate" and r.get("to") in ("build", *HANDOFF)} - {None}
    return set().union(*(gate_failures(folder / f"round-{n}" / "checks.md") for n in rounds))


def _changes_round(folder, moves):
    """Whether a reviewer said CHANGES and a build followed. The row back to build carries no reviews (job clears them
    for the new round), so the verdict is read from the round's review records."""
    for i, r in enumerate(moves):
        if r.get("from") != "review" or not any(later.get("to") == "build" for later in moves[i:]):
            continue
        logged = r.get("reviews")
        if (isinstance(logged, dict) and "CHANGES" in logged.values()) or any(
                round_record.read_review(f).verdict == "CHANGES"
                for f in (folder / f"round-{_left_in(r)}").glob("review-*.md")):
            return True
    return False


def _escalation(row):
    """Who sent the job to a person: "always-stop", "approver", or None when it was neither (a limit, a failed gate:
    job writes ESCALATE for those itself)."""
    if row.get("to") not in HANDOFF or row.get("stopped_in"):
        return None
    if row.get("always_stop") and row.get("from") in ("approve", "merging"):
        return "always-stop"
    return "approver" if row.get("from") == "approve" and row.get("decision") == "ESCALATE" else None


def _facts(job, moves, end, grade):
    """L1-e: what is logged about one job; None is missing, and missing fails nothing."""
    start = next((r for r in moves if r.get("to") == "intake"), None)
    causes = [_escalation(r) or r.get("from") for r in moves if r.get("to") in HANDOFF and r.get("from") != "council"
              and not str(r.get("decision")).startswith("APPROVE")]
    return {"job": job, "cycle_hours": round((when(end) - when(start)).total_seconds() / 3600, 1) if start else None,
            "cost_usd": end.get("cost_usd"), "operator_commits": grade.get("operator_commits"),
            "grade": grade.get("grade"), "escalations": causes}


# ---- What the operator's record and the councils show ------------------------


def _issue_ids(row):
    issues = row.get("issues")
    if isinstance(issues, list) and all(isinstance(i, dict) and isinstance(i.get("id"), str) and i["id"] for i in issues):
        return [i["id"] for i in issues]
    return None


def _blind_reviews(operator, posted, counted):
    """The operator's reviews written before the engine posted that job and round's verdicts, every issue in them, and
    the issues no reviewer found. An issue is found only when each match row about it, written once the verdicts were
    posted, says so."""
    shown = {}
    for p in posted:
        if k := _key(p):
            shown[k] = min(shown.get(k, when(p)), when(p))
    reviews = [o for o in operator if o.get("kind") == "review" and (k := _key(o)) and k[0] in counted and k in shown
               and when(o) < shown[k] and o.get("decision") in POSITION and _issue_ids(o) is not None]
    issues = {(*_key(o), i) for o in reviews for i in _issue_ids(o)}
    answers = {}
    for o in operator:
        if o.get("kind") == "match" and (k := _key(o)) and k in shown and when(o) >= shown[k] and _issue_ids(o):
            for i in o["issues"]:
                answers.setdefault((*k, i["id"]), []).append(i.get("reviewers_found") is True)
    return reviews, issues, {i for i in issues if not all(answers.get(i, [False]))}


def _council_matches(folder, operator, counted, central, now):
    """The counted jobs whose every decided council said what the operator did. The outcome is council-report's, or
    the operator's own review of that round when there is one. A council with a seat that gave no answer, and a job
    with a council record that cannot be read, match nothing."""
    conf = central.get("council")
    found = council.report(folder, decision_days=conf.get("decision_days", 14) if isinstance(conf, dict) else 14,
                           now=now)["councils"]
    said = {}
    for o in operator:
        if o.get("kind") == "review" and (k := _key(o)):
            said.setdefault(k, set()).add(POSITION.get(o.get("decision")))
    records = Counter(f.parts[-4] for f in folder.glob("*/council/round-*/record.json"))
    read_back, agreed = Counter(c["job"] for c in found), {}
    for c in found:
        want = said.get((c["job"], c["round"]), {c["outcome"]})
        if c["outcome"] == "skipped" or want == {"undecided"}:
            continue
        agreed.setdefault(c["job"], []).append(
            want == {c["tally"]} and bool(c["seats"]) and "INVALID" not in c["seats"].values())
    return [j for j in counted if all(agreed.get(j, [False])) and records[j] == read_back[j]]


# ---- The ladder --------------------------------------------------------------


def report(home, project, now=None):
    if not (isinstance(project, str) and re.fullmatch(proc.PROJECT_NAME, project)):
        raise ValueError(f"{project!r} is not a project name: {proc.PROJECT_NAME_RULE}")
    now, home = now or datetime.now(timezone.utc), Path(home)
    conf, folder = home / "projects" / project, home / "work" / project / "jobs"
    problems, inputs = [], {}

    def rows(path, timed=False):
        found, inputs[path.name] = read(path, problems, now if timed else None)
        return found

    central, config = read_config(home / "config.json", problems), read_config(conf / "config.json", problems)
    revisions, operator = rows(home / proc.POLICY_REVISIONS), rows(conf / "operator-record.jsonl", timed=True)
    events, grading = rows(folder / "events.jsonl"), rows(folder / "grading.jsonl")
    posted, rehearsals = rows(folder / "verdicts-posted.jsonl", timed=True), rows(folder / "rollback-rehearsals.jsonl")

    since = [t for r in revisions if r.get("file") == f"projects/{project}/config.json" and _counts(r.get("after"))
             and (t := when({"at": r.get("time")}))]
    moves, counted = {}, {}  # job -> its stage changes, and for a counted job the one that ended it
    for r in events:
        if "type" not in r and isinstance(r.get("job"), str) and when(r):  # typed rows are not stage changes
            moves.setdefault(r["job"], []).append(r)
    for job, found in moves.items():
        end = next((r for r in found if r.get("to") == "merged" or (r.get("to") == "rejected" and r.get("pr"))), None)
        if _counts(config) and since and end and when(end) >= min(since):
            counted[job] = end

    seeds = [o for o in operator if o.get("kind") == "seeded" and isinstance(o.get("job"), str) and o["job"] in counted]
    caught = {o["job"]: _who(o) for o in seeds if isinstance(o.get("expect_check"), str)
              and o["expect_check"] in _failed_checks(folder / o["job"], moves[o["job"]])}
    changes = [j for j in counted if _changes_round(folder / j, moves[j])]
    escalated = [j for j in counted if any(_escalation(r) for r in moves[j])]
    reviews, issues, missed = _blind_reviews(operator, posted, counted)
    blind = {o["job"]: _who(o) for o in reviews}
    try:
        matched = _council_matches(folder, operator, counted, central, now)
    except Exception as e:  # noqa: BLE001 - fail closed: a council record of the wrong shape earns nothing
        matched = []
        problems.append(f"council records: {type(e).__name__}: {e}")
    rehearsed = [r for r in rehearsals if r.get("result") == "pass" and r.get("project", project) == project]

    def need(cid, count, evidence, have=None, **more):
        have = len(evidence) if have is None else have
        return {"id": cid, "need": count, "have": have, "met": have >= count, "evidence": evidence, **more}

    ladder = {
        "L1": [need("L1-a", 10, list(counted)),
               need("L1-b", 1, list(caught.values()), missed=sorted({o["job"] for o in seeds} - set(caught))),
               need("L1-c", 1, changes), need("L1-d", 1, escalated)],
        "L2": [need("L2-a", 20, list(blind.values())), need("L2-b", 10, list(blind), len(issues)),
               {"id": "L2-c", "need": "under 1 in 10", "have": f"{len(missed)} of {len(issues)}",
                "met": len(missed) * 10 < len(issues), "evidence": sorted(map(list, missed))}],
        "L3": [need("L3-a", 20, matched), need("L3-b", 1, [r.get("at") for r in rehearsed])]}
    levels, got = {}, "L0"
    holds = not problems
    for level, criteria in ladder.items():  # each level needs the one below it
        holds = holds and all(c["met"] for c in criteria)
        levels[level] = {"met": holds, "criteria": criteria}
        got = level if holds else got
    grades = {g["job"]: g for g in grading if isinstance(g.get("job"), str)}
    return {"version": 1, "project": project, "computed_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "policy_id": ".".join(proc.policy_hash(c)[:12] for c in (central, config)),  # record_policy's, not recorded
            "earned": got, "levels": levels, "problems": problems, "inputs": inputs,
            "jobs": [_facts(j, moves[j], end, grades.get(j, {})) for j, end in counted.items()]}


def earned(home, project, now=None):
    try:
        return report(home, project, now)["earned"]
    except Exception:  # noqa: BLE001 - fail closed: evidence that cannot be read earns nothing; report() says why
        return "L0"
