"""The merge allowance (RM-063, RM-064; RM-021 design, slice 5): how far a project's unattended merging may go given how
its merges turned out. Report only: it reads the factory home, asks GitHub nothing and writes nothing; it says which rows
are due and appends none, and no merge path asks it.

  report(home, project, found=None, now=None) -> dict   the allowance, already no higher than the ceiling, the active
                                            holds (any one stops every unattended merge, whatever the allowance), the
                                            escapes without an ack, each ack and release it counts and who wrote it,
                                            the rows due, and the daily cap the allowance sets beside the merges of
                                            this UTC day
  fold(engine, operator, grades, merges, revisions, ceiling="L0") -> dict     the state the logs add up to
  due(state, found, now, repo, promote_after, policy_id) -> list              the rows a run would append to
                                            jobs/allowance.jsonl now: drop, hold, start or promote. The fold takes them,
                                            also when the clock was set back: they are then dated after the newest row
  factory_merges(events, problems) -> list  the merges the factory made unattended, oldest first
  escape(merge, found, repo)                ("reverted" | "hot-fixed", PRs) for a merge a later PR undid, or None
  ceiling(config, central, earned)          (the lowest of grant, central max_level and earned, a problem or None)
  daily_cap(level) -> int | None            the most unattended merges a UTC day the level allows

found is GitHub's answer to one search for the PRs merged since state["scan_since"]: a list of {number, title, body,
mergedAt}. None, a full page (LIMIT) or anything malformed is unreadable, and a hold is due: unreadable is not clean.
So is any answer when the project's `repo` names no owner/name: a PR citing owner/name#N may then mean this project's.

The rules are in reference/design/rm021-autonomy.md, section 5.6. The allowance starts at L3-probation when the operator
raises the project's merge.level to L3 or more, drops one level on an escape, and climbs only on graded clean merges in
merge order. After a drop nothing rises until an operator `ack` names the escape and its root cause. Rows that do not
add up (a promote before the ack or without the clean merges it names, a start with no raise of the grant) make it L0,
as an unreadable line does.
In the report a due drop or hold counts at once; a due start or promote counts only once it is recorded.
Whoever appends the rows must hold jobs/merge.lock from the read to the write.
Left for the slice that lets this decide a merge (slice 6): refusing one over daily_cap. Here it is only shown.
"""

import re
from datetime import datetime, timedelta, timezone

import autonomy  # factory/bin/autonomy.py: the levels, the earned level and the log reader
from kaizen import when  # a row's `at` as an aware datetime, or None

START = "L3-probation"
DOWN = {"L3": "L2", START: "L2", "L2": "L1", "L1": "L0", "L0": "L0"}  # one level: probation is part of L3
UP = {START: "L3"}  # nothing promotes to L4: no evidence for it is computed
GRANTS = tuple(x for x in autonomy.LEVELS if x != START)  # what a person can grant
PROMOTE_AFTER, FEWEST, MOST = 20, 5, 100  # the clean merges a promotion takes, and the bounds of what a project may ask
LATE = autonomy.SKEW + timedelta(seconds=1)  # a row's time is cut to the second, and a grade it counts may be SKEW ahead
LIMIT = 1000  # the most results one GitHub search gives; the caller asks for this many
WINDOW = timedelta(days=14)
GRADES = set(autonomy.GRADES)


def _reaches(level, floor):
    return autonomy.lowest(level, floor) == floor


# ---- What the operator grants ------------------------------------------------


def _merge(config):
    block = config.get("merge", {}) if isinstance(config, dict) else None
    return block if isinstance(block, dict) else None


def _grant(config, key="level"):
    level = (_merge(config) or {}).get(key, "L0")
    return level if level in GRANTS else "L0"


def ceiling(config, central, earned):
    for conf, key, name in ((config, "level", "merge.level"), (central, "max_level", "the central merge.max_level")):
        if (_merge(conf) or {}).get(key, "L0") not in GRANTS:
            return "L0", f"{name} is not one of {', '.join(GRANTS)}"
    grant, top = _grant(config), _grant(central, "max_level")
    if not _reaches(top, grant):
        return "L0", f"merge.level {grant} is above the central merge.max_level {top}"
    return autonomy.lowest(grant, earned), None


def promote_after(config):
    """The clean merges a promotion takes, or None for a value that is not a whole number from FEWEST to MOST."""
    block = _merge(config)
    n = None if block is None else block.get("promote_after", PROMOTE_AFTER)
    return n if type(n) is int and FEWEST <= n <= MOST else None


def daily_cap(level):
    """0 below probation, where nothing merges unattended, 1 on probation (section 5.1), and None at L3 and up, which
    leaves the project's own merge.daily_cap as the only one."""
    return {START: 1, "L3": None, "L4": None}.get(autonomy.lowest(level), 0)


def _raised(revision):
    """Whether this policy revision raised the project's grant to L3 or more. The first revision there is shows no
    raise: a lost history must not start an allowance."""
    before, after = _grant(revision.get("before")), _grant(revision.get("after"))
    return isinstance(revision.get("before"), dict) and _reaches(after, "L3") and not _reaches(before, after)


# ---- What became of the merges -----------------------------------------------


def factory_merges(events, problems):
    """`unattended` is True when the merged row's `authority` says so, and None when a merge the factory made carries
    no such record. A merge by a person is left out. One without a PR number or a time goes to problems.
    ponytail: `at`, when the engine logged the merge, stands in for GitHub's mergedAt, seconds earlier."""
    found = {}
    for r in events:
        if "type" in r or r.get("to") != "merged":
            continue
        authority = r.get("authority")
        unattended = authority.get("unattended") if isinstance(authority, dict) else None
        if unattended is False or (unattended is not True and r.get("from") != "merging"):
            continue
        if type(r.get("pr")) is not int or not when(r):
            problems.append(f"events.jsonl: the merge of job {r.get('job')} has no PR number or time")
            continue
        found.setdefault(r["pr"], {"at": r["at"], "pr": r["pr"], "unattended": True if unattended is True else None})
    return sorted(found.values(), key=when)


def _own(repo):
    """The owner/name a project's `repo` names, or None: `factory onboard` also takes a path, and other URLs."""
    m = re.fullmatch(r"(?:(?:https?|ssh)://[^/\s]+/|[^/:@\s]+@[^/:@\s]+:/?)?([a-z0-9][a-z0-9_-]*/[a-z0-9_.-]+?)(?:\.git)?/*",
                     repo.strip().lower() if isinstance(repo, str) else "")
    return m and m[1]


def cites(text, n, repo):
    """factory/bin/grade's cites_pr, which cannot be imported (the script reads its project first), for a `repo` whose
    owner/name is plain. factory/test_allowance.py runs both on the same texts. Two things keep a long body quick: one
    that never holds the number is not searched, and owner/name is tried only where a word starts."""
    if str(n) not in text:
        return False
    word, own = r"[A-Za-z0-9_.-]", _own(repo)
    for m in re.finditer(rf"(?:(?<!{word})({word}+/{word}+))?(?:#|/pull/){n}(?!\d)", text, re.I):
        if m[1] is None or m[1].lower() == own:
            return True
    return False


def escape(merge, found, repo):
    """factory/bin/grade's rules on a merge that has no grade yet."""
    merged, reverts, fixes = when(merge), [], []
    for p in found:
        text, landed = f"{p['title']}\n{p.get('body') or ''}", when({"at": p["mergedAt"]})
        if p["number"] == merge["pr"] or landed.date() < merged.date() or not cites(text, merge["pr"], repo):
            continue
        if p["title"].lower().startswith("revert"):
            reverts.append(p["number"])
        elif re.search(r"\bfix", text, re.I) and timedelta(0) <= landed - merged <= WINDOW:
            fixes.append(p["number"])
    return ("reverted", reverts) if reverts else ("hot-fixed", fixes) if fixes else None


def _readable(found):
    return isinstance(found, list) and len(found) < LIMIT and all(
        isinstance(p, dict) and type(p.get("number")) is int and isinstance(p.get("title"), str)
        and isinstance(p.get("body", 0), (str, type(None))) and when({"at": p.get("mergedAt")}) for p in found)


# ---- The fold ----------------------------------------------------------------


def _because(row):
    return row["because"] if isinstance(row.get("because"), dict) else {}


def _step(row, level, unacked):
    """The level an engine row moves to, or None when it does not follow from the rows before it."""
    kind, old, new = row.get("kind"), row.get("from"), row.get("to")
    if kind == "hold":
        return level
    if old != level:
        return None
    if kind == "drop":
        return new if new == DOWN[level] and type(_because(row).get("pr")) is int else None
    if kind == "start":
        return new if new == START and not _reaches(level, START) and not unacked else None
    return new if kind == "promote" and level in UP and new == UP[level] else None  # a drop left it below UP's levels


def _shown(row):
    return {**{k: row[k] for k in ("at", "kind", "pr", "root_cause", "hold_at") if k in row}, **autonomy.signed(row)}


def fold(engine, operator, grades, merges, revisions, ceiling="L0"):
    """Replays the engine's rows (allowance.jsonl) and the operator's `ack` and `release` rows in time order, an engine
    row first in a tie. A row that raised the level must still rest on what the other logs say of its time. revisions
    are the project's own policy revisions. Without a ceiling the level is L0."""
    level, holds, unacked, dropped, counted, problems, notes = "L0", [], [], set(), [], [], []
    first = mark = None  # the first start, and the newest start, drop or promote: a streak and a raise count from it

    def raised(by=None):
        """When the grant was last raised since mark, or None."""
        times = [when({"at": r.get("time")}) for r in revisions if _raised(r)]
        return max((t for t in times if t and (mark is None or t > mark) and (by is None or t <= by)), default=None)

    def tally(by=None):
        """The merges that count, the grades they had by then, those with none, and the streak of clean ones."""
        graded, streak = {}, 0
        for g in grades:
            if type(g.get("pr")) is int and (by is None or ((t := when(g)) and t < by)):
                graded.setdefault(g["pr"], set()).add(str(g.get("grade")))
        # A merge with no authority on record counts against the project, from the first start on: before it there was no
        # allowance to lose. Times are cut to the second, so one in the start's own second counts too.
        mine = [m for m in merges if m["unattended"] or (first and when(m) >= first)]
        ungraded = [m for m in mine if not graded.get(m["pr"], set()) & GRADES and m["pr"] not in dropped]
        for m in mine:
            if m in ungraded:
                break  # it may yet be reverted: later clean merges do not count past it, whichever side of mark it is on
            if mark and when(m) > mark:
                if not m["unattended"] or graded.get(m["pr"]) != {"clean"}:
                    break
                streak += 1
        return mine, graded, ungraded, streak

    def unfounded(row, t):
        """Why the other logs do not bear out an engine row that follows from the ones before it, or None."""
        if row["kind"] == "start" and not raised(t):
            return "comes after no raise of the grant"
        count = _because(row).get("count")
        if row["kind"] == "promote" and not (type(count) is int and FEWEST <= count <= tally(t + LATE)[3]):
            return "does not name a count of clean merges the logs bear out"
        return None

    timed = [(when(r), 0, r) for r in engine] + [(when(r), 1, r) for r in operator if r.get("kind") in ("ack", "release")]
    if any(t is None for t, _, _ in timed):
        problems.append("allowance.jsonl or operator-record.jsonl: a row has no `at` time")
        timed = [x for x in timed if x[0]]
    for t, by_operator, r in sorted(timed, key=lambda x: x[:2]):
        if not by_operator:
            to = _step(r, level, unacked)
            if why := "does not follow from the rows before it" if to is None else unfounded(r, t):
                problems.append(f"allowance.jsonl: the {r.get('kind')} row at {r['at']} {why}")
                break  # nothing after it can be placed
            level = to
            if r["kind"] == "hold":
                holds.append(r)
                continue
            mark = t
            if r["kind"] == "start":
                first = first or t
            if r["kind"] == "drop":
                unacked.append(r["because"]["pr"])
                dropped.add(r["because"]["pr"])
        elif r["kind"] == "ack":
            why = r.get("root_cause")
            if type(r.get("pr")) is int and r["pr"] in unacked and isinstance(why, str) and why.strip():
                unacked.remove(r["pr"])
                counted.append(_shown(r))
            else:
                notes.append(f"the ack at {r['at']} names no outstanding escape PR and root cause; ignored")
        else:
            named = [h for h in holds if h["at"] == r.get("hold_at") and ("pr" not in r or r["pr"] == _because(h).get("pr"))]
            if unacked:
                notes.append(f"the release at {r['at']} came with a drop outstanding (no ack for "
                             f"{', '.join(f'#{n}' for n in unacked)}); ignored")
            elif len(named) != 1:
                notes.append(f"the release at {r['at']} names no one active hold; ignored")
            else:
                holds.remove(named[0])
                counted.append(_shown(r))
    mine, graded, ungraded, streak = tally()
    return {"level": "L0" if problems else autonomy.lowest(level, ceiling), "recorded": level, "ceiling": ceiling,
            "holds": holds, "unacked": unacked, "operator": counted, "streak": streak, "raised": raised(), "merges": mine,
            "graded": graded, "dropped": dropped, "ungraded": ungraded,
            "scan_since": ungraded[0]["at"] if ungraded else None,
            "newest": max((t for t, _, _ in timed), default=None), "problems": problems, "notes": notes}


def due(state, found, now, repo="", promote_after=None, policy_id=None):
    if state["problems"]:
        return []  # a log that does not add up is repaired by a person first
    rows, now, newest, level = [], now.replace(microsecond=0), state["newest"], state["recorded"]
    # The fold reads the rows by time: with the clock set back, or in the newest row's own second, a row dated now could
    # sort before the ones it follows from, and the log would never add up again.
    behind = newest is not None and now <= newest
    stamp = newest.replace(microsecond=0) + timedelta(seconds=1) if behind else now

    def add(kind, to, **because):
        rows.append({"at": stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": kind, "from": level,
                     "to": to, "because": because, "who": "engine", "policy_id": policy_id})
        return to

    readable, known = _readable(found), _own(repo) is not None
    for m in state["merges"]:
        if m["pr"] in state["dropped"]:
            continue  # its escape is on record: a later grade confirms it
        bad = sorted(state["graded"].get(m["pr"], set()) & {"reverted", "hot-fixed"}, reverse=True)
        if bad:
            level = add("drop", DOWN[level], source="grade", pr=m["pr"], grade=bad[0])
        elif m in state["ungraded"] and readable and (hit := escape(m, found, repo)):
            level = add("drop", DOWN[level], source="early-escape", pr=m["pr"], grade=hit[0], by=hit[1])
    unreadable = "escape-scan-unreadable"
    if state["ungraded"] and not (readable and known) and all(
            _because(h).get("source") != unreadable for h in state["holds"]):
        add("hold", level, source=unreadable, **({} if known else {"why": "the project's repo names no owner/name"}))
    # Nothing rises on a run that found trouble, while held or unacked, or before the clock has passed the newest row.
    if rows or state["holds"] or state["unacked"] or behind:
        return rows
    if not _reaches(level, START):  # a raise dated after the start would still be newer than a drop that follows it
        if state["raised"] and state["raised"] <= now and _reaches(state["ceiling"], START):
            add("start", START, source="grant")
    elif level in UP and promote_after and state["streak"] >= promote_after and _reaches(state["ceiling"], UP[level]):
        add("promote", UP[level], source="streak", count=state["streak"])
    return rows


# ---- The report --------------------------------------------------------------


def report(home, project, found=None, now=None):
    """ValueError for a project that is not a plain folder name; everything else unreadable is in `problems`."""
    now = now or datetime.now(timezone.utc)
    logs = autonomy.read_logs(home, project, now)  # once, for both reports: a due row then names the policy it rests on
    ladder, config = autonomy.report(home, project, now, logs), logs["config"]
    problems = list(ladder["problems"])
    engine, sha = autonomy.read(logs["folder"] / "allowance.jsonl", problems, now)
    merges = factory_merges(logs["events"], problems)
    revisions = [r for r in logs["revisions"] if (t := when({"at": r.get("time")})) and t <= now + autonomy.SKEW]
    top, why = ceiling(config, logs["central"], ladder["earned"])
    after = promote_after(config)
    problems += [why] if why else []
    problems += [] if after else [f"merge.promote_after is not a whole number from {FEWEST} to {MOST}"]

    def state(extra=()):
        return fold([*engine, *extra], logs["operator"], logs["grading"], merges, revisions, top)

    got = state()
    todo = [] if problems else due(got, found, now, config.get("repo"), after, ladder["policy_id"])
    if lower := [r for r in todo if r["kind"] in ("drop", "hold")]:
        got = state(lower)
    problems += got["problems"]
    level, day = "L0" if problems else got["level"], now.astimezone(timezone.utc).date()
    return {"version": 1, "project": project, "computed_at": ladder["computed_at"], "policy_id": ladder["policy_id"],
            "earned": ladder["earned"], "ceiling": top, "recorded": got["recorded"], "allowance": level,
            "daily_cap": daily_cap(level),
            "merged_today": sum(when(m).astimezone(timezone.utc).date() == day for m in got["merges"]),
            "holds": got["holds"], "unacked": got["unacked"], "operator": got["operator"],
            "streak": got["streak"], "promote_after": after, "scan_since": got["scan_since"], "due": todo,
            "notes": got["notes"], "problems": problems, "inputs": {**logs["inputs"], "allowance.jsonl": sha}}
