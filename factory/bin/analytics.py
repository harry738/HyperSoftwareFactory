"""The dashboard's Analytics view (RM-068): one project's delivery, quality, time, checks, knowledge, usage and error
numbers over a window, from files the engine already writes. No model calls, no writes.

  local(jobs, days, now=None) -> dict          from jobs/events.jsonl, jobs/*/usage.jsonl, jobs/*/round-*/*.md,
                                               jobs/flakes.jsonl, jobs/ratchet.jsonl, jobs/*/properties.jsonl and
                                               journal/rows.jsonl
  fetch(repo, days, gh, now=None) -> dict      the repo's PRs, inline review comments and CI runs, over GitHub's REST API
  github(raw, days, now=None, author=None)     the same shape of numbers from what fetch() read, for one PR author or all

Every group keeps "no rows" apart from zero: a statistic with no samples is None, never 0. Weeks start on Monday, UTC,
and every week of the window is listed, so a week with nothing in it is a visible zero and not a line drawn across it.
Unparseable rows are skipped, as in kaizen.py.
"""

import json
import re
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import kaizen
import ledger

DAYS = (7, 30, 90)
PAGES = 10  # ponytail: at most 1000 rows per GitHub list; `truncated` says when a repo outgrows that
ERRORS_SHOWN = 200
VERDICT_RE = re.compile(r"^(?:VERDICT|GATE):\s*(PASS|CHANGES|FAIL)\s*$")
SEVERITY_RE = re.compile(r"(?<![A-Za-z])(Critical|Major|Minor|Trivial)(?![A-Za-z])")
PRIORITY_RE = re.compile(r"!\[P([0-3]) Badge\]")
PRIORITY = {"0": "critical", "1": "major", "2": "minor", "3": "trivial"}
FAILED = {"failure", "timed_out", "startup_failure"}


def stats(values):
    """Average, median, P75 and P90 (linear interpolation) of hours, or None for no samples."""
    v = sorted(values)
    if not v:
        return None

    def pct(p):
        k = (len(v) - 1) * p
        low = int(k)
        high = min(low + 1, len(v) - 1)
        return round(v[low] + (v[high] - v[low]) * (k - low), 3)

    return {"n": len(v), "avg": round(sum(v) / len(v), 3), "median": pct(.5), "p75": pct(.75), "p90": pct(.9)}


def week(dt):
    return (dt - timedelta(days=dt.weekday())).strftime("%Y-%m-%d")


def weeks(since, now):
    out, at = [], since - timedelta(days=since.weekday())
    while at.date() <= now.date():
        out.append(at.strftime("%Y-%m-%d"))
        at += timedelta(days=7)
    return out


def hours(a, b):
    return (b - a).total_seconds() / 3600


def ratio(part, whole):
    return round(part / whole, 4) if whole else None


def findings(text):
    """The numbered items under a review file's `## Findings`."""
    body = re.split(r"^## Findings[ \t]*$", text, maxsplit=1, flags=re.M)
    if len(body) < 2:
        return []
    return re.findall(r"^\d+\.\s+(.+)$", re.split(r"^## ", body[1], maxsplit=1, flags=re.M)[0], flags=re.M)


def _read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _verdict(text):
    m = VERDICT_RE.match(text.split("\n", 1)[0].strip())
    return m.group(1) if m else "INVALID"


def _rounds(jobs, moves):
    """One row per round file: {"job", "round", "who" (gate or a reviewer), "verdict", "findings", "at"}. A round is dated
    by the job's first stage change after it was reviewed or gated, so a copied folder's file times do not matter."""
    when_of = defaultdict(dict)  # job -> {(round, stage left): time}
    for r in moves:
        prev = when_of[r["job"]].get("round")
        if prev is not None:
            when_of[r["job"]].setdefault((prev, r.get("from")), kaizen.when(r))
        when_of[r["job"]]["round"] = r.get("round")
    out = []
    for folder in sorted(jobs.glob("*/round-*")) if jobs.exists() else ():
        number = folder.name[6:]
        if not (number.isascii() and number.isdigit()):
            continue
        job, n = folder.parent.name, int(number)
        for f in sorted(folder.glob("*.md")):
            who = "gate" if f.name == "checks.md" else f.stem[7:] if f.name.startswith("review-") else None
            at = when_of[job].get((n, "gate" if who == "gate" else "review")) if who else None
            if at is None:
                continue  # still running, or a job events.jsonl does not know
            text = _read(f)
            out.append({"job": job, "round": n, "who": who, "verdict": _verdict(text), "at": at,
                        "findings": len(findings(text)) if who != "gate" else 0})
    return out


def local(jobs, days=30, now=None):
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    axis = weeks(since, now)
    moves, first = kaizen._load_moves(jobs)
    usage = kaizen._load_usage(jobs)
    events = kaizen.rows(jobs / "events.jsonl")
    fresh = lambda r: (t := kaizen.when(r)) is not None and since <= t <= now  # noqa: E731
    recent = [r for r in moves if fresh(r)]
    by_job = defaultdict(list)
    for r in moves:
        by_job[r["job"]].append(r)
    since_day, now_day = since.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d")
    runs = [(j, r) for j, r in usage if (d := kaizen._usage_day(r)) and since_day <= d <= now_day]
    rounds = [r for r in _rounds(jobs, moves) if since <= r["at"] <= now]

    # Delivery and time
    merged = {r["job"]: kaizen.when(r) for r in recent if r["to"] == "merged"}
    rejected = {r["job"] for r in recent if r["to"] == "rejected"}
    stopped = [r for r in recent if r["to"] == "needs-human" and not kaizen._is_approve_handoff(r)]
    started = {j: t for j, t in first.items() if since <= t <= now}
    active = {r["job"] for r in recent}
    in_stage, lead_by_week = defaultdict(list), defaultdict(list)
    for rows in by_job.values():
        for a, b in zip(rows, rows[1:]):
            if fresh(b):  # time in a stage counts in the window the job left it
                in_stage[a["to"]].append(hours(kaizen.when(a), kaizen.when(b)))
    for j, t in merged.items():
        lead_by_week[week(t)].append(hours(first[j], t))
    cost = lambda rs: round(sum(kaizen._num(r.get("cost_usd")) or 0 for _, r in rs), 2)  # noqa: E731
    failed = [(j, r) for j, r in runs if not r.get("ok")]
    day_week = lambda r: week(datetime.strptime(r["day"], "%Y-%m-%d"))  # noqa: E731
    weekly = [{"week": w,
               "started": sum(week(t) == w for t in started.values()),
               "merged": sum(week(t) == w for t in merged.values()),
               "stopped": sum(week(kaizen.when(r)) == w for r in stopped),
               "cost_usd": cost([x for x in runs if day_week(x[1]) == w]),
               "stage_runs": sum(day_week(r) == w for _, r in runs),
               "failed_runs": sum(day_week(r) == w for _, r in failed),
               "gate_pass": sum(week(r["at"]) == w and r["verdict"] == "PASS" for r in rounds if r["who"] == "gate"),
               "gate_fail": sum(week(r["at"]) == w and r["verdict"] == "FAIL" for r in rounds if r["who"] == "gate"),
               "findings": sum(r["findings"] for r in rounds if week(r["at"]) == w),
               "lead": stats(lead_by_week[w])} for w in axis]

    # Quality: a finding is addressed when the same reviewer passes a later round of the same job
    passed = {}
    for r in rounds:
        if r["verdict"] == "PASS":
            passed[(r["job"], r["who"])] = max(r["round"], passed.get((r["job"], r["who"]), 0))
    reviewers = {}
    for r in rounds:
        if r["who"] == "gate":
            continue
        q = reviewers.setdefault(r["who"], {"reviews": 0, "pass": 0, "changes": 0, "invalid": 0, "findings": 0,
                                            "addressed": 0})
        q["reviews"] += 1
        q[{"PASS": "pass", "CHANGES": "changes"}.get(r["verdict"], "invalid")] += 1
        if r["verdict"] == "CHANGES":  # a PASS may list findings too, but nothing has to follow them
            q["findings"] += r["findings"]
            q["addressed"] += r["findings"] if passed.get((r["job"], r["who"]), 0) > r["round"] else 0
    posted, addressed = (sum(q[k] for q in reviewers.values()) for k in ("findings", "addressed"))

    # Checks
    typed = lambda kind: [e for e in events if e.get("type") == kind and fresh(e)]  # noqa: E731
    acceptance = Counter()
    for e in typed("acceptance"):
        acceptance.update(str(v) for v in (e.get("verdicts") or {}).values())
        acceptance["MISSING"] += len(e.get("missing") or [])
    policy = defaultdict(Counter)
    for e in typed("pr-policy"):
        policy[str(e.get("rule"))][str(e.get("outcome"))] += 1
    flakes = Counter(f["check"] for f in kaizen._load_flakes(jobs) if since_day <= f["day"] <= now_day)
    gate = Counter(r["verdict"] for r in rounds if r["who"] == "gate")

    # Knowledge
    journal = [r for r in kaizen._jsonl(jobs.parent / "journal" / "rows.jsonl")
               if isinstance(r.get("day"), str) and since_day <= r["day"] <= now_day]
    guards = [r for r in kaizen._jsonl(jobs / "ratchet.jsonl") if kaizen._filled(r, "guard") and kaizen._filled(r, "test")]
    properties = Counter()
    for f in sorted(jobs.glob("*/properties.jsonl")) if jobs.exists() else ():
        latest = {}
        for r in kaizen._jsonl(f):
            if r.get("type") == "property":
                latest[r.get("id")] = "unproven"
            elif r.get("type") == "result" and r.get("mode") in ledger.LATEST:  # an invalid fail is a latest result too
                latest[r.get("id")] = "passing" if r.get("result") == "pass" else "failing"
        properties.update(latest.values())
    with_context = sum(1 for _, r in runs if r.get("context_sha256"))
    mcp_runs = Counter(m for _, r in runs for m in {str(x) for x in r.get("mcp") or []})
    quarantined = Counter()
    for e in typed("mcp"):
        quarantined[str(e.get("mcp"))] += len(e.get("quarantined") or [])

    # Usage
    def grouped(key):
        groups = defaultdict(list)
        for j, r in runs:
            groups[key(r)].append((j, r))
        return sorted(({"name": k, "runs": len(g), "failed": sum(not r.get("ok") for _, r in g),
                        "held": sum(r.get("class") == "quota" for _, r in g), "cost_usd": cost(g),
                        "minutes": round(sum(kaizen._num(r.get("seconds")) or 0 for _, r in g) / 60, 1),
                        "last": max(r["day"] for _, r in g)} for k, g in groups.items()),
                      key=lambda x: (-x["cost_usd"], x["name"]))
    daily = Counter(r["day"] for _, r in runs)
    held_daily = Counter(r["day"] for _, r in runs if r.get("class") == "quota")

    # Errors: one list, newest first
    errors = [{"at": str(r.get("at") or r["day"]), "job": j, "kind": "stage run", "what": str(r.get("agent")),
               "class": str(r.get("class") or "failed"), "why": str(r.get("why") or r.get("how") or "")} for j, r in failed]
    errors += [{"at": r["at"], "job": r["job"], "kind": "job stopped", "what": str(r.get("stopped_in") or r.get("from")),
                "class": kaizen._event_failure_class(r) or "needs-human", "why": str(r.get("why") or r.get("decision") or "")}
               for r in stopped]
    errors += [{"at": r["at"], "job": r["job"], "kind": "CI", "what": "required checks", "class": str(r["ci_class"]),
                "why": str(r.get("why") or "")} for r in recent if r.get("ci_class")]
    errors += [{"at": e["at"], "job": str(e.get("job")), "kind": "red after merge", "what": f"PR #{e.get('pr')}",
                "class": "post-merge-red", "why": ", ".join(map(str, e.get("red") or []))} for e in typed("post-merge-red")]
    errors += [{"at": e["at"], "job": str(e.get("job")), "kind": "dead run", "what": "claim", "class": kind,
                "why": str(e.get("reason") or e.get("expired_owner") or "")}
               for kind in ("claim-reclaimed", "claim-recovered") for e in typed(kind)]
    errors.sort(key=lambda e: e["at"], reverse=True)

    # Security
    approvals = [e for e in events if "type" not in e and "approval" in e and fresh(e)]
    stops = Counter(str(s) for j in active for s in (by_job[j][-1].get("always_stop") or []))
    risk = Counter(str(by_job[j][-1].get("risk") or "not set") for j in active)

    job_rows = []
    for j in active:
        last, mine = by_job[j][-1], [r for k, r in usage if k == j]
        job_rows.append({"job": j, "pr": last.get("pr"), "stage": last["to"], "risk": last.get("risk"),
                         "started": first[j].strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "hours": round(hours(first[j], kaizen.when(last)), 2) if last["to"] in ("merged", "rejected") else None,
                         "rounds": kaizen._int(last.get("round")), "stage_runs": len(mine),
                         "failed_runs": sum(not r.get("ok") for r in mine),
                         "findings": sum(r["findings"] for r in rounds if r["job"] == j and r["verdict"] == "CHANGES"),
                         "cost_usd": cost([(j, r) for r in mine])})
    finished = [r["rounds"] for r in job_rows if r["stage"] in ("merged", "rejected") and r["rounds"]]
    return {
        "days": days, "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "until": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "summary": {"started": len(started), "merged": len(merged), "rejected": len(rejected),
                    "stopped": len({r["job"] for r in stopped}), "active": len(active), "lead": stats(
                        hours(first[j], t) for j, t in merged.items()),
                    "rounds": round(sum(finished) / len(finished), 2) if finished else None,
                    "cost_usd": cost(runs) if runs else None,
                    "cost_per_merge_usd": round(cost(runs) / len(merged), 2) if merged else None,
                    "findings": posted, "addressed": addressed, "addressed_rate": ratio(addressed, posted)},
        "weekly": weekly,
        "stage_time": {s: stats(v) for s, v in in_stage.items()},
        "reviewers": reviewers,
        "checks": {"gate": dict(gate), "gate_pass_rate": ratio(gate["PASS"], gate["PASS"] + gate["FAIL"]),
                   "acceptance": dict(acceptance), "policy": {k: dict(v) for k, v in policy.items()}, "flakes": dict(flakes),
                   "ci": dict(Counter(str(r["ci_class"]) for r in recent if r.get("ci_class")))},
        "knowledge": {"journal": dict(Counter(str(r.get("heading")) for r in journal)),
                      "kinds": dict(Counter(str(r.get("kind")) for r in journal)),
                      "rows": [{k: r.get(k) for k in ("day", "job", "heading", "kind", "text")} for r in journal[-100:]][::-1],
                      "guards": len(guards), "gaps": kaizen.ratchet_gaps(jobs), "properties": dict(properties),
                      "context_runs": with_context, "context_rate": ratio(with_context, len(runs)),
                      "mcp_runs": dict(mcp_runs), "quarantined": dict(quarantined)},
        "usage": {"runs": len(runs), "failed": len(failed), "failed_rate": ratio(len(failed), len(runs)),
                  "held": sum(held_daily.values()), "held_jobs": len({j for j, r in runs if r.get("class") == "quota"}),
                  "estimated": sum(bool(r.get("estimated")) for _, r in runs),
                  "agents": grouped(lambda r: str(r.get("agent"))), "models": grouped(lambda r: str(r.get("model"))),
                  "labs": grouped(lambda r: str(r.get("lab") or "claude")),
                  "daily": [{"day": d, "runs": daily[d], "held": held_daily[d]} for d in
                            ((since + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days + 1))]},
        "errors": {"classes": dict(Counter(e["class"] for e in errors)), "kinds": dict(Counter(e["kind"] for e in errors)),
                   "total": len(errors), "rows": errors[:ERRORS_SHOWN]},
        "security": {"always_stop": dict(stops), "risk": dict(risk), "quarantined": sum(quarantined.values()),
                     "approvals": {"ok": sum(e.get("ok") is True for e in approvals),
                                   "refused": sum(e.get("ok") is not True for e in approvals)}},
        "jobs": sorted(job_rows, key=lambda r: r["started"], reverse=True),
    }


# ---- GitHub ------------------------------------------------------------------


def fetch(repo, days, gh, now=None):
    """The repo's PRs updated, inline review comments updated and CI runs created in the window. RuntimeError when gh fails."""
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    truncated = []

    def pages(name, path, rows, older):
        out = []
        for n in range(1, PAGES + 1):
            r = subprocess.run([*gh, "api", f"repos/{repo}/{path}&per_page=100&page={n}"], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
            if r.returncode:
                raise RuntimeError(r.stderr.strip() or f"gh exited {r.returncode}")
            got = rows(json.loads(r.stdout))
            out += [x for x in got if not older(x)]
            if len(got) < 100 or older(got[-1]):
                return out
        truncated.append(name)
        return out

    old = lambda x: x["updated_at"] < since  # noqa: E731
    return {"prs": pages("pull requests", "pulls?state=all&sort=updated&direction=desc", lambda d: d, old),
            "comments": pages("review comments", f"pulls/comments?sort=updated&direction=desc&since={since}", lambda d: d, old),
            "runs": pages("CI runs", f"actions/runs?created=%3E%3D{since}", lambda d: d["workflow_runs"], lambda x: False),
            "truncated": truncated}


def finding(comment):
    """(severity, category, addressed) as a review bot wrote them in its comment; None for what it does not say.

    CodeRabbit names a severity and a category on the comment's first line of text and adds "Addressed in commit" when a
    push fixes it. Codex writes a P0 to P3 badge and never marks a fix, so its `addressed` is unknown, not false."""
    body = comment.get("body") or ""
    head = next((x for x in body.split("\n") if x.strip() and not x.strip().startswith("<!--")), "")
    if m := PRIORITY_RE.search(head):
        return PRIORITY[m.group(1)], None, None
    if "coderabbit" not in ((comment.get("user") or {}).get("login") or ""):
        return None, None, None
    plain = re.sub(r"<[^>]*>", "", head)
    parts = [re.sub(r"[^\w&, -]", "", p).strip(" _") for p in re.split(r"\s[·|]\s", plain)]
    severity = SEVERITY_RE.search(plain)
    category = next((p for p in parts if "&" in p or p == "Functional Correctness"), None)
    return severity.group(1).lower() if severity else None, category, "Addressed in commit" in body


def github(raw, days, now=None, author=None):
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    axis = weeks(since, now)
    t = lambda s: kaizen.when({"at": s})  # noqa: E731
    inside = lambda s: (d := t(s)) is not None and since <= d <= now  # noqa: E731
    who = lambda x: (x.get("user") or {}).get("login") or "ghost"  # noqa: E731
    bot = lambda x: (x.get("user") or {}).get("type") == "Bot"  # noqa: E731
    everyone = sorted({who(p) for p in raw["prs"]})
    prs = {p["number"]: p for p in raw["prs"] if author in (None, who(p))}
    created = [p for p in prs.values() if inside(p["created_at"])]
    merged = [p for p in prs.values() if p.get("merged_at") and inside(p["merged_at"])]
    lead = lambda ps: stats(hours(t(p["created_at"]), t(p["merged_at"])) for p in ps)  # noqa: E731
    posted, human = [], []
    for c in raw["comments"]:
        if not inside(c["created_at"]) or c.get("in_reply_to_id"):
            continue  # a reply is a conversation, not another finding
        number = int(c["pull_request_url"].rsplit("/", 1)[1])
        if author and number not in prs:
            continue
        if bot(c):
            severity, category, fixed = finding(c)
            posted.append({"pr": number, "by": who(c), "severity": severity, "category": category, "addressed": fixed,
                           "path": c.get("path"), "week": week(t(c["created_at"]))})
        elif number not in prs or who(c) != who(prs[number]):  # the author's own notes are not a review
            human.append({"pr": number, "by": who(c), "week": week(t(c["created_at"]))})

    def table(key, rows):
        out = {}
        for f in rows:
            g = out.setdefault(str(f[key] or "not stated"), {"posted": 0, "marked": 0, "addressed": 0})
            g["posted"] += 1
            g["marked"] += f["addressed"] is not None
            g["addressed"] += f["addressed"] is True
        return out

    marked = [f for f in posted if f["addressed"] is not None]
    # GitHub's own runs (dependency graph, Dependabot, CodeQL setup) have a dynamic/ path: not this repo's checks
    name = lambda r: str(r.get("path") or "").split("@")[0].rsplit("/", 1)[-1]  # noqa: E731
    done = [r for r in raw["runs"] if r.get("status") == "completed" and str(r.get("path")).startswith(".github/workflows/")]
    # runs come newest first: when the list was cut, a week older than the oldest run read is unknown, not zero
    ci_from = min((week(t(r["created_at"])) for r in raw["runs"]), default="") if "CI runs" in raw["truncated"] else ""
    bad = [r for r in done if r.get("conclusion") in FAILED]
    per_pr = Counter(f["pr"] for f in posted)
    pr_rows = [{"pr": p["number"], "title": p["title"], "url": p["html_url"], "author": who(p),
                "state": "merged" if p.get("merged_at") else "draft" if p.get("draft") and p["state"] == "open" else p["state"],
                "created": p["created_at"], "merged": p.get("merged_at"), "updated": p["updated_at"],
                "hours": round(hours(t(p["created_at"]), t(p["merged_at"])), 2) if p.get("merged_at") else None,
                "findings": per_pr[p["number"]],
                "serious": sum(f["pr"] == p["number"] and f["severity"] in ("critical", "major") for f in posted),
                "addressed": sum(f["pr"] == p["number"] and f["addressed"] is True for f in posted),
                "human": sum(h["pr"] == p["number"] for h in human)} for p in prs.values()]
    people = []
    for login in sorted({who(p) for p in prs.values()}):
        mine = {n for n, p in prs.items() if who(p) == login}
        got = [f for f in posted if f["pr"] in mine]
        known = [f for f in got if f["addressed"] is not None]
        people.append({"author": login, "created": sum(p["number"] in mine for p in created),
                       "merged": sum(p["number"] in mine for p in merged),
                       "median": (lead([p for p in merged if p["number"] in mine]) or {}).get("median"),
                       "findings": len(got), "serious": sum(f["severity"] in ("critical", "major") for f in got),
                       "fixed_rate": ratio(sum(f["addressed"] for f in known), len(known))})
    return {
        "days": days, "truncated": raw["truncated"], "author": author, "everyone": everyone, "people": people,
        "summary": {"created": len(created), "merged": len(merged), "open": sum(p["state"] == "open" for p in prs.values()),
                    "lead": lead(merged), "findings": len(posted), "per_pr": ratio(len(posted), len(per_pr)),
                    "reviewed_prs": len(per_pr), "marked": len(marked), "addressed": sum(f["addressed"] for f in marked),
                    "addressed_rate": ratio(sum(f["addressed"] for f in marked), len(marked)), "human": len(human),
                    "ci_runs": len(done), "ci_failed": len(bad), "ci_failed_rate": ratio(len(bad), len(done))},
        "severity": table("severity", posted), "category": table("category", posted), "bots": table("by", posted),
        "security": table("severity", [f for f in posted if "security" in (f["category"] or "").lower()]),
        "authors": dict(Counter(who(p) for p in merged)),
        "reviewers": dict(Counter(by for by, _ in {(f["by"], f["pr"]) for f in posted + human})),
        "files": dict(Counter(f["path"] for f in posted if f["path"]).most_common(10)),
        "workflows": {n: {"runs": sum(name(r) == n for r in done), "failed": sum(name(r) == n for r in bad)}
                      for n in sorted({name(r) for r in done})},
        "weekly": [{"week": w, "created": sum(week(t(p["created_at"])) == w for p in created),
                    "merged": sum(week(t(p["merged_at"])) == w for p in merged),
                    "lead": lead([p for p in merged if week(t(p["merged_at"])) == w]),
                    "findings": sum(f["week"] == w for f in posted), "reviewed": len({f["pr"] for f in posted if f["week"] == w}),
                    "addressed": sum(f["week"] == w and f["addressed"] is True for f in posted), "human": sum(h["week"] == w for h in human),
                    "ci_failed": sum(week(t(r["created_at"])) == w for r in bad) if w > ci_from or not ci_from else None}
                   for w in axis],
        "prs": sorted(pr_rows, key=lambda r: r["created"], reverse=True),
    }
