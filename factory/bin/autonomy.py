"""The evidence ladder (RM-021, slice 4): the level a project has earned, computed from its own logs. Report only: it
reads the factory home and writes nothing, and no merge path asks it.

  report(home, project, now=None, logs=None) -> dict   the view: `earned`, each level's criteria with the count needed,
                                            the count there is and the jobs behind it, one row per counted job,
                                            `problems`, and the sha256 of every log it read
  earned(home, project, now=None) -> str    the report's `earned`; "L0" when the report cannot be made at all
  lowest(*levels) -> str                    the lowest of LEVELS given; anything that is not a level is L0
  read(path, problems, now=None, wrong=None)   a JSON-lines file's rows and sha256; each line that is no row is a problem
  read_logs(home, project, now) -> dict     both configs and every log, each file read once: what report rests on, and
                                            the allowance's report with it
  signed(row) -> dict                       who wrote an operator row, and whether `factory record` did it for them

The rules are in reference/design/rm021-autonomy.md, section 5.1. A project counts only when its config.json says
"autonomy": {"counts": true}, and a job only when it ended, merged or rejected with a PR, after the first policy
revision that says so. Any problem (a line that does not parse, a row with no time, an operator row that cannot be used,
an unreadable config) makes the earned level L0, and evidence that is missing or out of place is not counted. Each
criterion that rests on the operator's own rows shows who wrote them. L4 is not computed. Earned L3 is the first half of
the build plan's L3; the second half is the allowance (RM-064).

Read from <home>: config.json, policy-revisions.jsonl, projects/<project>/config.json and operator-record.jsonl (the
operator's own rows: seeded, review, match), and from work/<project>/jobs/: events.jsonl, grading.jsonl,
verdicts-posted.jsonl, rollback-rehearsals.jsonl, and the round-<N>/ and council/ records of the jobs. No stage writes
verdicts-posted.jsonl or rollback-rehearsals.jsonl yet, so no project can earn more than L1 today.
"""

import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import council  # factory/bin/council.py: what each council said and what the operator then did (RM-066)
import proc  # factory/bin/proc.py
import round_record  # factory/bin/round_record.py
from kaizen import when  # a row's `at` as an aware datetime, or None

LEVELS = ("L0", "L1", "L2", "L3-probation", "L3", "L4")  # lowest first
HANDOFF = ("needs-human", "council")  # with a shadow council, job logs the move to a person as a move to council
POSITION = {"merge": "MERGE", "changes": "REWRITE"}  # an operator review's decision, as the council words it
GRADES = ("clean", "reverted", "hot-fixed")  # what factory/bin/grade writes; any other word is no grade
KINDS = ("seeded", "review", "match", "ack", "release")  # the operator's rows; ack and release are the allowance's
SKEW = timedelta(minutes=1)  # a row logged while the report runs, or by a clock a little ahead, is not from the future


def lowest(*levels):
    return LEVELS[min((LEVELS.index(x) if x in LEVELS else 0 for x in levels), default=0)]


def _finite(text):
    """JSON has no NaN or Infinity, and a browser refuses a view that holds one."""
    if not math.isfinite(number := float(text)):
        raise ValueError(f"{text} is not a finite number")
    return number


def read(path, problems, now=None, wrong=None):
    """The rows of a JSON-lines file and the sha256 of the bytes they came from; ([], None) when there is no file.
    Each line that is not a JSON object is left out and added to problems, naming the file and line, and so is, given
    now, one without an `at` time up to now and, given wrong, one it returns a reason for."""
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
            row = json.loads(line.decode("utf-8"), parse_float=_finite, parse_constant=_finite)
        except (ValueError, RecursionError):
            row = None
        if not isinstance(row, dict):
            problems.append(f"{path.name}:{n}: not a JSON object")
        elif now and not ((at := when(row)) and at <= now + SKEW):
            problems.append(f"{path.name}:{n}: no `at` time, or one in the future")
        elif why := wrong and wrong(row):
            problems.append(f"{path.name}:{n}: {why}")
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


def signed(row):  # `factory record` signs its rows with a nonce; a row without one was typed into the file
    return {"who": row.get("who"), "via": "factory record" if row.get("nonce") else "hand edit"}


def _who(row):
    return {"job": row["job"], **signed(row)}


# ---- Rows that cannot be used ------------------------------------------------
# Any of these may hold what would lower the level, so it is a problem and not passed over.


def _wrong_event(row):
    """A row with no type is a stage change, or one of proc.approved's checks, which names no job. A stage change must
    name its job as the job's folder is named, since records are read from there."""
    if "type" in row:
        return None if isinstance(row["type"], str) and row["type"] else "its type is not a name"
    if "job" not in row and "to" not in row:
        return None
    job = row.get("job")
    if not (isinstance(job, str) and re.fullmatch(proc.PROJECT_NAME, job)):
        return f"{job!r} is not a job id"
    return None if isinstance(row.get("to"), str) else "it names no stage"


def _wrong_posting(row):
    return None if _key(row) else "it names no job and round"


def _wrong_grade(row):
    if type(row.get("pr")) is int and row.get("grade") in GRADES:
        return None
    return f"it names no PR, or its grade is not one of {', '.join(GRADES)}"


def _wrong_operator_row(row):
    kind = row.get("kind")
    if kind not in KINDS:
        return f"its kind is not one of {', '.join(KINDS)}"
    if kind in ("review", "match") and (_key(row) is None or _issue_ids(row) is None):
        return f"a {kind} row needs a job, a round and a list of issues, each with an id"
    if kind == "review" and row.get("decision") not in tuple(POSITION):  # a tuple: a list in its place has no hash
        return f"a review's decision is one of {', '.join(POSITION)}"
    return None


def _issue_ids(row):
    issues = row.get("issues")
    if isinstance(issues, list) and all(isinstance(i, dict) and isinstance(i.get("id"), str) and i["id"] for i in issues):
        return [i["id"] for i in issues]
    return None


# ---- What one job shows ------------------------------------------------------


def gate_failures(path):
    """What failed in a gate record: setup.sh, checks.sh, the test file scripts/test.sh named as the last line of the
    checks.sh log (by gate's own rule, so a name a test prints does not count), holdouts, protected_paths. Empty unless
    the record says GATE: FAIL.
    Above gate's own section stand the names of the protected files, with any line break git let into them, and below it
    the log: both are the branch's to choose. gate always writes that section, and once, so where there are two nobody
    can tell which is gate's, and only the header counts.
    ponytail: a log that ends with a whole gate record names nothing either, nor does a gate failed by the mutation
    score alone, so neither can be a seed."""
    header = round_record.read_gate(path)
    if header.get("GATE") != "FAIL":
        return set()
    names = {"holdouts"} if header.get("HOLDOUTS", "").startswith("FAIL") else set()
    # only "\n" ends a line, as in round_record: read_text would end one at a "\r" in a name too
    text = path.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n")
    sections = list(re.finditer(r"^## (setup\.sh|checks\.sh)\nExit (-?\d+) in [^\n]*:\n\n```$", text, re.M))
    if len(sections) != 1:
        return names
    script, code, above, log = sections[0][1], sections[0][2], text[:sections[0].start()], text[sections[0].end():]
    if not above.endswith("\n## Protected paths\nNone changed.\n\n"):
        names.add("protected_paths")
    # these run only once checks.sh is settled: it passed on the second attempt, or CI overrode what failed here
    settled = any(not header.get(k, "not run").startswith("not run") for k in ("HOLDOUTS", "MUTATION"))
    if code != "0" and not settled:
        names.add(script)
        last = re.search(r"\n[ \t]*test\.sh: FAILED (\S+\.py) \(exit (-?\d+)\)\s*\n```\s*\Z", log)
        if script == "checks.sh" and last and last[2] == code:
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


def _blind_reviews(operator, posted, counted):
    """The operator's reviews written before the engine first posted that job and round's verdicts, the match rows about
    them written after, every issue in the reviews, and the issues no reviewer found. An issue is found only when each
    match row about it says so."""
    shown = {}
    for p in posted:
        shown[_key(p)] = min(shown.get(_key(p), when(p)), when(p))
    reviews = [o for o in operator if o["kind"] == "review" and _key(o)[0] in counted and _key(o) in shown
               and when(o) < shown[_key(o)]]
    blind = {_key(o) for o in reviews}
    matches = [o for o in operator if o["kind"] == "match" and _key(o) in blind and when(o) >= shown[_key(o)]]
    answers = {}
    for o in matches:
        for i in o["issues"]:
            answers.setdefault((*_key(o), i["id"]), []).append(i.get("reviewers_found") is True)
    issues = {(*_key(o), i) for o in reviews for i in _issue_ids(o)}
    return reviews, matches, issues, {i for i in issues if not all(answers.get(i, [False]))}


def _feedback_says_whose(folder):
    """Whether each feedback file names its sender as job writes it. council.py passes over one that is not a person's,
    and reads an empty or unreadable one as not a person's."""
    for f in folder.glob("feedback-*.md"):
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            return False
        if not next((ln for ln in lines if ln.strip() and not ln.startswith("#")), "").startswith("From "):
            return False
    return True


def _council_matches(folder, operator, counted, central, now):
    """The counted jobs whose every council that sat said what the operator did, and the operator's rows that settled it.
    What the operator did is their own review of that round or, without one, what followed as council-report pairs it: a
    merge is MERGE, and feedback or a closed PR is REWRITE (council-report words a closed PR ESCALATE, but section 5.1
    reads it as `changes`). A council matches nothing when it gave neither of the two (run tallies no majority as
    ESCALATE), when a seat gave no answer or when it is not known what followed; nor does a job with a council whose
    record is missing or unreadable."""
    conf = central.get("council")
    found = council.report(folder, decision_days=conf.get("decision_days", 14) if isinstance(conf, dict) else 14,
                           now=now)["councils"]
    said = {}
    for o in operator:
        if o["kind"] == "review":
            said.setdefault(_key(o), []).append(o)
    sat, read_back = Counter(d.parts[-3] for d in folder.glob("*/council/round-*")), Counter(c["job"] for c in found)
    agreed, settled = {}, {}
    for c in found:
        if c["job"] not in counted or (c["outcome"] == "skipped" and c["tally"] is None):
            continue
        reviews = said.get(_key(c), [])
        want = {POSITION[o["decision"]] for o in reviews}
        if not want and _feedback_says_whose(folder / c["job"]):
            want = {"REWRITE" if c["outcome"] == "ESCALATE" else c["outcome"]}
        agreed.setdefault(c["job"], []).append(_key(c) is not None and c["tally"] in POSITION.values()
                                               and want == {c["tally"]} and bool(c["seats"])
                                               and "INVALID" not in c["seats"].values())
        settled.setdefault(c["job"], []).extend(reviews)
    matched = [j for j in counted if all(agreed.get(j, [False])) and sat[j] == read_back[j]]
    return matched, [o for j in matched for o in settled[j]]


# ---- The ladder --------------------------------------------------------------


def read_logs(home, project, now):
    """Both configs, the rows of every log, the project's own policy revisions, the `problems` found in them and the
    logs' sha256 as `inputs`. Each file is read once, so that all of a report rests on one state of the home.
    ponytail: council.py reads events.jsonl again for itself, but only what it says of a job that had ended is used."""
    if not (isinstance(project, str) and re.fullmatch(proc.PROJECT_NAME, project)):
        raise ValueError(f"{project!r} is not a project name: {proc.PROJECT_NAME_RULE}")
    home, problems, inputs = Path(home), [], {}
    conf, folder = home / "projects" / project, home / "work" / project / "jobs"

    def rows(path, wrong=None, timed=now):
        found, inputs[path.name] = read(path, problems, timed, wrong)
        return found

    central, config = read_config(home / "config.json", problems), read_config(conf / "config.json", problems)
    revisions = rows(home / proc.POLICY_REVISIONS, timed=None)  # its rows have a `time`, and one without starts nothing
    return {"folder": folder, "central": central, "config": config, "problems": problems, "inputs": inputs,
            "revisions": [r for r in revisions if r.get("file") == f"projects/{project}/config.json"],
            "operator": rows(conf / "operator-record.jsonl", _wrong_operator_row),
            "events": rows(folder / "events.jsonl", _wrong_event), "grading": rows(folder / "grading.jsonl", _wrong_grade),
            "posted": rows(folder / "verdicts-posted.jsonl", _wrong_posting),
            "rehearsals": rows(folder / "rollback-rehearsals.jsonl")}


def report(home, project, now=None, logs=None):
    """logs is what read_logs gave for the same home, project and now, for a caller that needs it too."""
    now = now or datetime.now(timezone.utc)
    logs = logs or read_logs(home, project, now)
    folder, central, config, operator, posted = (logs[k] for k in ("folder", "central", "config", "operator", "posted"))
    problems = list(logs["problems"])

    since = [t for r in logs["revisions"] if _counts(r.get("after")) and (t := when({"at": r.get("time")}))]
    moves, counted = {}, {}  # job -> its stage changes, and for a counted job the one that ended it
    for r in logs["events"]:
        if "type" not in r and "to" in r:  # the other rows are not stage changes
            moves.setdefault(r["job"], []).append(r)
    named = {r["job"] for r in (*operator, *posted) if isinstance(r.get("job"), str)}
    problems += [f"events.jsonl: no job {j!r}, which operator-record.jsonl or verdicts-posted.jsonl names"
                 for j in sorted(named - set(moves))]
    for job, found in moves.items():
        end = next((r for r in found if r.get("to") == "merged" or (r.get("to") == "rejected" and r.get("pr"))), None)
        if _counts(config) and since and end and when(end) > min(since):  # nothing says one of the same second was after
            counted[job] = end

    seeds = [o for o in operator if o["kind"] == "seeded" and isinstance(o.get("job"), str) and o["job"] in counted]
    caught = [o for o in seeds if isinstance(o.get("expect_check"), str)
              and o["expect_check"] in _failed_checks(folder / o["job"], moves[o["job"]])]
    changes = [j for j in counted if _changes_round(folder / j, moves[j])]
    escalated = [j for j in counted if any(_escalation(r) for r in moves[j])]
    reviews, matches, issues, missed = _blind_reviews(operator, posted, counted)
    try:
        matched, settled = _council_matches(folder, operator, counted, central, now)
    except Exception as e:  # noqa: BLE001 - fail closed: a council record of the wrong shape earns nothing
        matched, settled = [], []
        problems.append(f"council records: {type(e).__name__}: {e}")
    rehearsed = [r for r in logs["rehearsals"] if r.get("result") == "pass" and r.get("project") == project]

    def need(cid, count, evidence, have=None, **more):
        have = len(evidence) if have is None else have
        return {"id": cid, "need": count, "have": have, "met": have >= count, "evidence": evidence, **more}

    def by_operator(cid, count, found, **more):  # each row counted is shown, and a job counts once
        return need(cid, count, [_who(o) for o in found], len({o["job"] for o in found}), **more)

    ladder = {
        "L1": [need("L1-a", 10, list(counted)),
               by_operator("L1-b", 1, caught, missed=sorted({o["job"] for o in seeds if o not in caught})),
               need("L1-c", 1, changes), need("L1-d", 1, escalated)],
        "L2": [by_operator("L2-a", 20, reviews), need("L2-b", 10, sorted({o["job"] for o in reviews}), len(issues)),
               {"id": "L2-c", "need": "under 1 in 10", "have": f"{len(missed)} of {len(issues)}",
                "met": len(missed) * 10 < len(issues), "evidence": sorted(map(list, missed)),
                "matches": [_who(o) for o in matches]}],
        "L3": [need("L3-a", 20, matched, reviews=[_who(o) for o in settled]),
               need("L3-b", 1, [r["at"] for r in rehearsed])]}
    levels, got = {}, "L0"
    holds = not problems
    for level, criteria in ladder.items():  # each level needs the one below it
        holds = holds and all(c["met"] for c in criteria)
        levels[level] = {"met": holds, "criteria": criteria}
        got = level if holds else got
    grades = {g["job"]: g for g in logs["grading"] if isinstance(g.get("job"), str)}
    return {"version": 1, "project": project, "computed_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "policy_id": ".".join(proc.policy_hash(c)[:12] for c in (central, config)),  # record_policy's, not recorded
            "earned": got, "levels": levels, "problems": problems, "inputs": logs["inputs"],
            "jobs": [_facts(j, moves[j], end, grades.get(j, {})) for j, end in counted.items()]}


def earned(home, project, now=None):
    try:
        return report(home, project, now)["earned"]
    except Exception:  # noqa: BLE001 - fail closed: evidence that cannot be read earns nothing; report() says why
        return "L0"
