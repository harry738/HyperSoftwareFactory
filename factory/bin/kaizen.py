"""The weekly and daily Kaizen reports (RM-068 / RM-110): delivery metrics and daily journal from a project's
jobs/events.jsonl, jobs/*/usage.jsonl, and jobs/flakes.jsonl.

  report(jobs, days, now) -> dict            weekly window; reads only; unparseable rows are skipped, never fatal
  text(report) -> str                        the plain-text form `factory kaizen` prints
  grading(jobs) -> dict | None               graded / reverted / hot-fixed merges by verdict and risk (RM-063)
  parse_day(text) -> date | None             strict YYYY-MM-DD UTC date parser (fail-closed)
  daily_report(jobs, day, now) -> dict       one UTC day plus Worked / Didn't work / Lesson candidates (7d window)
  daily_text(report) -> str                  the plain-text form `factory kaizen --day` prints
  journal_text(jobs, report) -> str          the daily journal markdown: What Worked / What Didn't Work / What To Do Better
  write_journal(jobs, report) -> Path        writes <work>/<project>/journal/YYYY-MM-DD.md, replacing only that day's file
  job_journal_rows(jobs, job_id) -> list     one closed job's Worked / Didn't work / Do better rows; append_journal_rows writes them
  ratchet_gaps(jobs) -> list                 escapes / WORK-LOSS rows with no guard+test row in jobs/ratchet.jsonl (RM-111)
  record_incident(jobs, kind, ref, at, text) an operator work-loss / escape journal row via append_journal_rows (RM-111)
  record_link(jobs, ref, guard, test, commit, now=None)  appends an incident's guard+test row to jobs/ratchet.jsonl (RM-111)
"""

import json
import os
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from statistics import median

DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
BUDGET_WHY_RE = re.compile(r"\bbudget\b", re.I)
LIMIT_CLASSES = frozenset({"timeout", "time-limit", "limit", "budget", "budget-limit"})


def rows(path):
    out = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def when(row):
    raw = row.get("at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def parse_day(text):
    """Parse a strict YYYY-MM-DD calendar date, or return None."""
    if not isinstance(text, str) or not DAY_RE.fullmatch(text):
        return None
    try:
        return date(int(text[0:4]), int(text[5:7]), int(text[8:10]))
    except ValueError:
        return None


def _num(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _is_approve_handoff(row):
    return row.get("to") == "needs-human" and str(row.get("decision") or "").strip().startswith("APPROVE")


def _usage_day(row):
    d = row.get("day")
    return d if isinstance(d, str) and parse_day(d) is not None else None


def _load_moves(jobs):
    # stage changes only: typed rows (mcp, cleanup) are not moves
    moves = sorted((r for r in rows(jobs / "events.jsonl") if "type" not in r and r.get("job") and when(r)), key=when)
    first = {}
    for r in moves:
        first.setdefault(r["job"], when(r))
    return moves, first


def _load_usage(jobs):
    out = []
    if not jobs.exists():
        return out
    for f in sorted(jobs.glob("*/usage.jsonl")):
        jid = f.parent.name
        for r in rows(f):
            out.append((jid, r))
    return out


def _window_metrics(moves, first, usage_rows, since, until=None):
    recent = [r for r in moves if when(r) >= since and (until is None or when(r) < until)]
    active = {r["job"] for r in recent}
    merged = {r["job"]: when(r) for r in recent if r.get("to") == "merged"}
    rounds = {}
    for r in recent:
        rounds[r["job"]] = max(rounds.get(r["job"], 0), _int(r.get("round")) or 0)
    escalated = {r["job"] for r in recent if r.get("to") == "needs-human" and not _is_approve_handoff(r)}
    since_day = since.strftime("%Y-%m-%d")  # usage rows carry a day, not a time; rows without a valid day don't count
    until_day = until.strftime("%Y-%m-%d") if until is not None else None
    usage = [r for _, r in usage_rows
             if (d := _usage_day(r)) is not None and d >= since_day and (until_day is None or d < until_day)]
    lead = [(merged[j] - first[j]).total_seconds() / 3600 for j in merged]
    cost = round(sum(_num(r.get("cost_usd")) or 0.0 for r in usage), 2)
    metrics = {
        "jobs_started": sum(1 for t in first.values() if t >= since and (until is None or t < until)),
        "jobs_merged": len(merged),
        "lead_time_hours_median": round(median(lead), 1) if lead else None,
        "rounds_per_job": round(sum(rounds.values()) / len(rounds), 2) if rounds else None,
        "escalation_rate": round(len(escalated) / len(active), 2) if active else None,
        "failed_stage_rate": round(sum(1 for r in usage if not r.get("ok")) / len(usage), 2) if usage else None,
        "cost_usd": cost,
        "cost_per_merged_job_usd": round(cost / len(merged), 2) if merged else None,
    }
    return metrics, recent


def report(jobs, days=7, now=None):
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    moves, first = _load_moves(jobs)
    metrics, _ = _window_metrics(moves, first, _load_usage(jobs), since)
    return {"days": days, "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"), **metrics, "grading": grading(jobs),
            "ratchet_gaps": ratchet_gaps(jobs)}


VERDICT_RE = re.compile(r"[A-Z][A-Z_-]{0,14}")  # fits the 24-column label
RISK_RE = re.compile(r"[a-z0-9-]{1,18}")


def grading(jobs):
    """Counts from jobs/grading.jsonl (RM-063, slice 2), or None when nothing is graded yet. Report only.

    All rows, no date window: a grade lands 14 days after its merge. One row per PR (the first); rows without
    an int pr or a known grade are skipped. by_verdict / by_risk map a value to [graded, reverted, hot-fixed].
    """
    path = jobs / "grading.jsonl"
    if not path.exists():
        return None
    seen, out = set(), {"graded": 0, "reverted": 0, "hot_fixed": 0, "by_verdict": {}, "by_risk": {}}
    for row in _jsonl(path):
        pr, grade = row.get("pr"), row.get("grade")
        if _int(pr) is None or pr in seen or grade not in ("clean", *INCIDENT_GRADES):
            continue
        seen.add(pr)
        word = (row.get("decision") or "").split(" ", 1)[0] if isinstance(row.get("decision"), str) else ""
        risk = row.get("risk") if isinstance(row.get("risk"), str) else ""
        hit = [1, grade == "reverted", grade == "hot-fixed"]
        for key, value in (("by_verdict", word if VERDICT_RE.fullmatch(word) else "unknown"),
                           ("by_risk", risk if RISK_RE.fullmatch(risk) else "unknown")):
            out[key][value] = [a + b for a, b in zip(out[key].get(value, [0, 0, 0]), hit)]
        out["graded"], out["reverted"], out["hot_fixed"] = (
            out["graded"] + 1, out["reverted"] + hit[1], out["hot_fixed"] + hit[2])
    out["by_verdict"], out["by_risk"] = dict(sorted(out["by_verdict"].items())), dict(sorted(out["by_risk"].items()))
    return out


def _grading_lines(g):
    head = ["", "Post-merge grading (14 days on)"]
    if g is None:
        return [*head, "  no grades yet  (factory grade <project> writes them)"]
    return [*head, f"  graded merges           {g['graded']}", f"  reverted                {g['reverted']}",
            f"  hot-fixed               {g['hot_fixed']}",
            *(f"  {kind} {value:<{23 - len(kind)}}{n} graded, {rev} reverted, {hot} hot-fixed"
              for kind, key in (("verdict", "by_verdict"), ("risk", "by_risk"))
              for value, (n, rev, hot) in g[key].items())]


def _metric_lines(metrics):
    def show(v, unit="", pre=""):
        return "-" if v is None else f"{pre}{v}{unit}"
    return [
        f"  jobs started            {metrics['jobs_started']}",
        f"  jobs merged             {metrics['jobs_merged']}",
        f"  lead time, median       {show(metrics['lead_time_hours_median'], ' h')}  (first stage change to merge)",
        f"  rounds per job          {show(metrics['rounds_per_job'])}",
        f"  escalation rate         {show(metrics['escalation_rate'])}  (jobs sent to needs-human / jobs active)",
        f"  failed-stage rate       {show(metrics['failed_stage_rate'])}  (stage runs not ok / stage runs)",
        f"  cost                    ${metrics['cost_usd']}",
        f"  cost per merged job     {show(metrics['cost_per_merged_job_usd'], pre='$')}",
    ]


def text(rep):
    return "\n".join([f"Kaizen, last {rep['days']} days (since {rep['since']})", *_metric_lines(rep),
                      *_grading_lines(rep["grading"]), *_gap_lines(rep["ratchet_gaps"])])


def _flake_day(row):
    d = row.get("day")
    if isinstance(d, str) and parse_day(d) is not None:
        return d
    dt = when(row)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d") if dt is not None else None


def _flake_check(row):
    for key in ("check", "name"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "checks.sh"


def _load_flakes(jobs):
    out = []
    for r in rows(jobs / "flakes.jsonl"):
        d = _flake_day(r)
        if d is None:
            continue
        jid = r.get("job") if isinstance(r.get("job"), str) and r["job"] else None
        out.append({"day": d, "check": _flake_check(r), "job": jid})
    return out


def _job_issue(jobs, jid, moves):
    for r in reversed(moves):
        if r["job"] == jid and _int(r.get("issue")) is not None:
            return r["issue"]
    meta = jobs / jid / "job.json"
    if meta.exists():
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict) and _int(data.get("issue")) is not None:
            return data["issue"]
    return None


def _decision_why(jobs, jid):
    """Read the ## Why body from <jobs>/<jid>/decision.md when it starts with ESCALATE."""
    path = jobs / jid / "decision.md"
    if not path.is_file():
        return None
    try:
        text_body = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    lines = text_body.splitlines()
    if not lines or lines[0].strip() != "ESCALATE":
        return None
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "## Why":
            why = "\n".join(lines[i + 1:]).strip()
            return why or None
    return None


def _event_failure_class(row, why_text=None):
    for key in ("stop_reason", "ci_class", "class", "reason"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    if why_text and BUDGET_WHY_RE.search(why_text):
        return "budget"
    return None


def _event_reason(row, why_text=None):
    if cls := _event_failure_class(row, why_text):
        return cls
    if why_text:
        return why_text.splitlines()[0].strip()
    decision = row.get("decision")
    if isinstance(decision, str) and decision.strip():
        return decision.strip()
    return str(row.get("to") or "unknown")


def _usage_class(row):
    for key in ("class", "how"):
        val = row.get(key)
        if isinstance(val, str) and val.strip() and val.strip() != "ok":
            return val.strip()
    return "failed"


def _usage_reason(row):
    for key in ("why", "reason"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return _usage_class(row)


def _usage_stage(row):
    for key in ("agent", "stage"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "unknown"


def _lesson_candidates(jobs, moves, usage_rows, flakes, win_start, win_end, win_start_day, day_str, latest_esc):
    stage_limits = {}   # (stage, limit) -> [(occ_id, job_id)]
    fail_classes = {}   # cls -> [(occ_id, job_id)]
    flaky_checks = {}   # check -> [(occ_id, job_id)]
    occ = 0

    for jid, r in usage_rows:
        d = _usage_day(r)
        if d is None or not (win_start_day <= d <= day_str) or r.get("ok"):
            continue
        cls = _usage_class(r)
        stage = _usage_stage(r)
        occ += 1
        fail_classes.setdefault(cls, []).append((occ, jid))
        if cls in LIMIT_CLASSES and stage != "unknown":
            stage_limits.setdefault((stage, cls), []).append((occ, jid))

    for r in moves:
        t = when(r)
        if not (win_start <= t < win_end):
            continue
        if r.get("to") not in ("needs-human", "rejected") or _is_approve_handoff(r):
            continue
        jid = r["job"]
        why_text = _decision_why(jobs, jid) if r.get("to") == "needs-human" and latest_esc.get(jid) == t else None
        cls = _event_failure_class(r, why_text)
        if not cls:
            continue
        stage = str(r.get("stopped_in") or r.get("from") or "").strip()
        occ += 1
        fail_classes.setdefault(cls, []).append((occ, jid))
        if cls in LIMIT_CLASSES and stage:
            stage_limits.setdefault((stage, cls), []).append((occ, jid))

    for fl in flakes:
        if not (win_start_day <= fl["day"] <= day_str):
            continue
        occ += 1
        flaky_checks.setdefault(fl["check"], []).append((occ, fl["job"]))

    candidates = []
    covered_limit_occs = set()
    for (stage, lim), items in sorted(stage_limits.items()):
        if len(items) < 2:
            continue
        covered_limit_occs.update(i for i, _ in items)
        candidates.append({
            "kind": "stage_limit",
            "pattern": f"{stage}:{lim}",
            "stage": stage,
            "limit": lim,
            "count": len(items),
            "jobs": sorted({j for _, j in items if j}),
        })

    for cls, items in sorted(fail_classes.items()):
        if len(items) < 2:
            continue
        if {i for i, _ in items} <= covered_limit_occs:
            continue
        candidates.append({
            "kind": "failure_class",
            "pattern": cls,
            "count": len(items),
            "jobs": sorted({j for _, j in items if j}),
        })

    for check, items in sorted(flaky_checks.items()):
        if len(items) < 2:
            continue
        candidates.append({
            "kind": "flaky_check",
            "pattern": check,
            "count": len(items),
            "jobs": sorted({j for _, j in items if j}),
        })

    candidates.sort(key=lambda c: (-c["count"], c["kind"], c["pattern"]))
    return candidates


def daily_report(jobs, day=None, now=None):
    """One UTC day (default yesterday) of metrics plus Worked, Didn't work, and Lesson candidates (7-day window)."""
    now = now or datetime.now(timezone.utc)
    if day is None:
        target = now.astimezone(timezone.utc).date() - timedelta(days=1)
    elif isinstance(day, date) and not isinstance(day, datetime):
        target = day
    else:
        target = parse_day(day)
        if target is None:
            raise ValueError(f"invalid UTC date {day!r}: expected YYYY-MM-DD")

    day_str = target.isoformat()
    start = datetime(target.year, target.month, target.day, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    win_start = start - timedelta(days=7)
    win_start_day = (target - timedelta(days=7)).isoformat()

    moves, first = _load_moves(jobs)
    usage_rows = _load_usage(jobs)
    flakes = _load_flakes(jobs)

    metrics, recent = _window_metrics(moves, first, usage_rows, start, end)
    day_usage = [(jid, r) for jid, r in usage_rows if _usage_day(r) == day_str]
    day_flakes = [fl for fl in flakes if fl["day"] == day_str]
    has_activity = bool(recent or day_usage or day_flakes)

    moves_to_day = [r for r in moves if when(r) < end]
    lifetime_cost = {}
    for jid, r in usage_rows:
        d = _usage_day(r)
        if d is not None and d <= day_str:
            lifetime_cost[jid] = lifetime_cost.get(jid, 0.0) + (_num(r.get("cost_usd")) or 0.0)

    merged_by_job = {}
    for r in recent:
        if r.get("to") == "merged":
            merged_by_job[r["job"]] = r

    worked = []
    for jid, r in sorted(merged_by_job.items(), key=lambda kv: (when(kv[1]), kv[0])):
        explicit_min = _num(r.get("minutes"))
        if explicit_min is not None:
            minutes = int(explicit_min)
        elif jid in first:
            minutes = int((when(r) - first[jid]).total_seconds() // 60)
        else:
            minutes = None
        if jid in lifetime_cost:
            cost = round(lifetime_cost[jid], 2)
        else:
            cost = round(_num(r.get("cost_usd")) or 0.0, 2)
        rounds = _int(r.get("round"))
        if rounds is None:
            rounds = max((_int(m.get("round")) or 0 for m in moves_to_day if m["job"] == jid), default=0) or None
        worked.append({
            "job": jid,
            "issue": _job_issue(jobs, jid, moves_to_day),
            "rounds": rounds,
            "minutes": minutes,
            "cost_usd": cost,
        })

    latest_esc = {}
    for r in moves:
        if r.get("to") == "needs-human" and not _is_approve_handoff(r):
            latest_esc[r["job"]] = when(r)

    didnt_jobs = []
    for r in recent:
        if r.get("to") in ("needs-human", "rejected") and not _is_approve_handoff(r):
            jid = r["job"]
            stage = str(r.get("stopped_in") or r.get("from") or r["to"]).strip()
            why_text = _decision_why(jobs, jid) if r.get("to") == "needs-human" and latest_esc.get(jid) == when(r) else None
            didnt_jobs.append({
                "job": jid,
                "to": r["to"],
                "stage": stage,
                "reason": _event_reason(r, why_text),
            })

    failed_stages = []
    for jid, r in day_usage:
        if not r.get("ok"):
            entry = {
                "job": jid,
                "stage": _usage_stage(r),
                "class": _usage_class(r),
                "reason": _usage_reason(r),
            }
            if (rnd := _int(r.get("round"))) is not None:
                entry["round"] = rnd
            failed_stages.append(entry)

    flakes_by_check = {}
    for fl in day_flakes:
        rec = flakes_by_check.setdefault(fl["check"], {"count": 0, "jobs": set()})
        rec["count"] += 1
        if fl["job"]:
            rec["jobs"].add(fl["job"])
    flake_summary = [
        {"check": check, "count": rec["count"], "jobs": sorted(rec["jobs"])}
        for check, rec in sorted(flakes_by_check.items())
    ]

    candidates = _lesson_candidates(jobs, moves, usage_rows, flakes, win_start, end, win_start_day, day_str, latest_esc)

    return {
        "version": 1,
        "day": day_str,
        "from": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "to": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pattern_window_from": win_start_day,
        "pattern_window_to": day_str,
        "has_activity": has_activity,
        "metrics": metrics,
        "worked": worked,
        "didnt_work": {
            "jobs": didnt_jobs,
            "failed_stages": failed_stages,
            "flakes": flake_summary,
        },
        "lesson_candidates": candidates,
        "ratchet_gaps": ratchet_gaps(jobs),
    }


def daily_text(rep):
    if not rep["has_activity"]:
        return "\n".join([f"Kaizen daily, {rep['day']} (UTC): no activity", *_gap_lines(rep["ratchet_gaps"])])

    lines = [f"Kaizen daily, {rep['day']} (UTC)", *_metric_lines(rep["metrics"]), "", "Worked"]
    if rep["worked"]:
        for w in rep["worked"]:
            issue = f"#{w['issue']}" if w["issue"] is not None else "#-"
            rounds = f"rounds {w['rounds']}" if w["rounds"] is not None else "rounds -"
            mins = f"{w['minutes']} min" if w["minutes"] is not None else "- min"
            lines.append(f"  {w['job']}  {issue}  {rounds}  {mins}  ${w['cost_usd']:.2f}")
    else:
        lines.append("  none")

    lines.extend(["", "Didn't work"])
    dw = rep["didnt_work"]
    if dw["jobs"] or dw["failed_stages"] or dw["flakes"]:
        for j in dw["jobs"]:
            lines.append(f"  {j['job']}  {j['stage']} -> {j['to']}  ({j['reason']})")
        for s in dw["failed_stages"]:
            detail = s["class"] if s["reason"] == s["class"] else f"{s['class']}: {s['reason']}"
            lines.append(f"  {s['job']}  stage {s['stage']} failed  ({detail})")
        for fl in dw["flakes"]:
            noun = "re-run" if fl["count"] == 1 else "re-runs"
            who = ", ".join(fl["jobs"]) or "-"
            lines.append(f"  flaky check  {fl['check']}  {fl['count']} {noun}  ({who})")
    else:
        lines.append("  none")

    lines.extend(["", f"Lesson candidates ({rep['pattern_window_from']}..{rep['pattern_window_to']}; do better next time)"])
    if rep["lesson_candidates"]:
        for c in rep["lesson_candidates"]:
            who = ", ".join(c["jobs"]) or "-"
            if c["kind"] == "stage_limit":
                label = f"stage limit    {c['stage']} ({c['limit']})"
            elif c["kind"] == "flaky_check":
                label = f"flaky check    {c['pattern']}"
            else:
                label = f"failure class  {c['pattern']}"
            lines.append(f"  {label}  {c['count']}x  ({who})")
    else:
        lines.append("  none")

    lines.extend(_gap_lines(rep["ratchet_gaps"]))
    return "\n".join(lines)


def _one_line(value):
    return " ".join(str(value).split())


def journal_text(jobs, rep):
    """The daily journal (RM-110, #365): three headings, one line per finding, each naming its jobs and issues.
    Built only from daily_report and events/job records, so the same inputs give the same bytes."""
    end = datetime.fromisoformat(rep["to"].replace("Z", "+00:00"))
    moves = [r for r in _load_moves(jobs)[0] if when(r) < end]

    def ref(*jids):
        refs = []
        for jid in jids or ("-",):
            issue = _job_issue(jobs, jid, moves) if jid != "-" else None
            refs.append(f"job {jid}, issue #{issue if issue is not None else '-'}")
        return "; ".join(refs)

    worked, didnt, better = [], [], []
    for w in rep["worked"]:
        rounds = w["rounds"] if w["rounds"] is not None else "-"
        mins = w["minutes"] if w["minutes"] is not None else "-"
        worked.append(f"{ref(w['job'])}: merged, rounds {rounds}, {mins} min, ${w['cost_usd']:.2f}")
    dw = rep["didnt_work"]
    for j in dw["jobs"]:
        didnt.append(f"{ref(j['job'])}: {j['stage']} -> {j['to']} ({j['reason']})")
    for s in dw["failed_stages"]:
        detail = s["class"] if s["reason"] == s["class"] else f"{s['class']}: {s['reason']}"
        rnd = f" round {s['round']}" if "round" in s else ""
        didnt.append(f"{ref(s['job'])}: stage {s['stage']}{rnd} failed ({detail})")
    for fl in dw["flakes"]:
        noun = "re-run" if fl["count"] == 1 else "re-runs"
        didnt.append(f"{ref(*fl['jobs'])}: flaky check {fl['check']}, {fl['count']} {noun}")
    for c in rep["lesson_candidates"]:
        label = {"stage_limit": f"stage limit {c.get('stage')} ({c.get('limit')})",
                 "flaky_check": f"flaky check {c['pattern']}"}.get(c["kind"], f"failure class {c['pattern']}")
        better.append(f"{ref(*c['jobs'])}: {label}, {c['count']}x in "
                      f"{rep['pattern_window_from']}..{rep['pattern_window_to']}")

    out = [f"Engineering journal, {rep['day']} (UTC)"]
    for heading, items in (("What Worked", worked), ("What Didn't Work", didnt),
                           ("What To Do Better Next Time", better)):
        out += ["", f"## {heading}", ""] + [f"- {_one_line(i)}" for i in items or ["none"]]
    return "\n".join(out) + "\n"


def write_journal(jobs, rep):
    """Write <work>/<project>/journal/<day>.md atomically; a re-run of the same day replaces only that file."""
    folder = jobs.parent / "journal"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{rep['day']}.md"
    tmp = folder / f".{rep['day']}.md.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:  # Windows: LF there too, so the bytes match
        f.write(journal_text(jobs, rep))
    os.replace(tmp, path)
    return path


# ---- Per-job journal rows (RM-110, #386) -----------------------------------

CLOSES = ("merged", "rejected", "needs-human")
TEXT_MAX = 200
PART_MAX = 40  # each model-influenced key part (stage, class, run); capped so the key itself stays short


def _part(value):
    """One key part on one line, at most PART_MAX characters. Parts are capped, not the whole key,
    so the trailing `at` that tells two stops apart is never cut off."""
    value = _one_line(value)
    return value if len(value) <= PART_MAX else value[:PART_MAX - 3] + "..."


def _cut(key, reason):
    """key + reason in at most TEXT_MAX characters, one line. The reason is cut first; the key is built
    from _part-capped pieces, and the final slice is only a backstop."""
    reason = _one_line(reason)
    room = TEXT_MAX - len(key)
    if len(reason) > room:
        reason = reason[:max(room - 3, 0)] + "..."
    return _one_line(key + reason)[:TEXT_MAX]


def _event_day(row):
    return when(row).astimezone(timezone.utc).strftime("%Y-%m-%d")


def job_journal_rows(jobs, job_id):
    """The journal rows for one job, from its stage-change rows in events.jsonl and its usage.jsonl only.
    Empty unless the job's latest move is to merged, rejected or needs-human. Same inputs, same rows."""
    moves, first = _load_moves(jobs)
    mine = [r for r in moves if r["job"] == job_id]
    if not mine or mine[-1].get("to") not in CLOSES:
        return []
    last = mine[-1]
    closed_to = last["to"]
    issue = next((r["issue"] for r in reversed(mine) if _int(r.get("issue")) is not None), None)
    usage = []  # (1-based line number, row): the number keys the row, since agent, round and run repeat
    path = jobs / job_id / "usage.jsonl"
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines() if path.exists() else [], 1):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            usage.append((n, r))

    def row(heading, kind, text, detail, source, source_key, at=None, day=None, iss=issue):
        return {"v": 1, "day": day, "at": at, "job": job_id, "issue": iss, "closed_to": closed_to,
                "heading": heading, "kind": kind, "text": text, "detail": detail, "source": source,
                "source_key": source_key}

    out = []
    if closed_to == "merged":  # the same numbers daily_report shows for the job on its merge day
        day = _event_day(last)
        end = datetime.fromisoformat(day + "T00:00:00+00:00") + timedelta(days=1)
        explicit_min = _num(last.get("minutes"))
        minutes = int(explicit_min) if explicit_min is not None else int((when(last) - first[job_id]).total_seconds() // 60)
        spent = [_num(r.get("cost_usd")) or 0.0 for _, r in usage if (d := _usage_day(r)) is not None and d <= day]
        cost = round(sum(spent), 2) if spent else round(_num(last.get("cost_usd")) or 0.0, 2)
        rounds = _int(last.get("round"))
        if rounds is None:
            rounds = max((_int(m.get("round")) or 0 for m in mine if when(m) < end), default=0) or None
        text_ = (f"merged, rounds {rounds if rounds is not None else '-'}, "
                 f"{minutes} min, ${cost:.2f}")
        out.append(row("worked", "merged", text_, {"rounds": rounds, "minutes": minutes, "cost_usd": cost},
                       "events", {"at": last["at"], "to": "merged"}, last["at"], day, last.get("issue")))

    for r in mine:
        if r.get("to") not in ("rejected", "needs-human") or _is_approve_handoff(r):
            continue
        stage = str(r.get("stopped_in") or r.get("from") or r["to"]).strip()
        rnd = _int(r.get("round"))
        key = f"{_part(stage)} -> {r['to']}, round {rnd if rnd is not None else '-'}, at {r['at']}: "
        out.append(row("didnt_work", r["to"], _cut(key, _event_reason(r)),
                       {"stage": stage, "round": rnd, "class": _event_failure_class(r)},
                       "events", {"at": r["at"], "to": r["to"]}, r["at"], _event_day(r), r.get("issue")))

    classes = {}
    for n, r in usage:
        if r.get("ok"):  # as daily_report counts a failed stage run
            continue
        stage, cls, rnd, run = _usage_stage(r), _usage_class(r), _int(r.get("round")), r.get("run")
        classes.setdefault(cls, []).append(_usage_day(r))
        key = (f"stage {_part(stage)} round {rnd if rnd is not None else '-'}"
               + (f" run {_part(run)}" if run is not None else "") + f" failed, usage line {n}: {_part(cls)}")
        reason = _usage_reason(r)
        text_ = _cut(key + ": ", reason) if reason != cls else _cut(key, "")
        out.append(row("didnt_work", "stage-failed", text_, {"stage": stage, "round": rnd, "class": cls},
                       "usage", {"agent": r.get("agent"), "round": r.get("round"), "run": run, "line": n},
                       None, _usage_day(r)))

    for cls, days in classes.items():
        if len(days) >= 2:
            out.append(row("do_better", "repeat-class", _cut(f"failure class {_part(cls)}, {len(days)}x in failed stage runs", ""),
                           {"class": cls, "count": len(days)}, "usage", {"class": cls}, None, days[-1]))
    rounds = max((_int(m.get("round")) or 0 for m in mine), default=0)
    if rounds > 1:
        out.append(row("do_better", "multi-round", f"took {rounds} rounds", {"rounds": rounds}, "events",
                       {"at": last["at"], "to": closed_to}, last["at"], _event_day(last)))
    return out


def _journal_key(r):
    if r.get("source") == "operator":  # one row per incident ref, checked under rows.lock (RM-111)
        return ("operator", r.get("ref"))
    if r.get("heading") == "do_better":  # its count grows between closes, so it is written once (design 5.1)
        return (r.get("job"), "do_better", r.get("kind"), (r.get("detail") or {}).get("class"))
    return (r.get("job"), r.get("heading"), r.get("text"))


def append_journal_rows(jobs, new_rows):
    """Append rows to <work>/<project>/journal/rows.jsonl under rows.lock, skipping any already there.
    Returns how many were written. The read, dedupe and append all happen under the lock."""
    import proc  # ponytail: only the writer needs the lock helper; the report readers stay import-free
    folder = jobs.parent / "journal"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "rows.lock").open("w") as held:
        proc.lock(held)
        path = folder / "rows.jsonl"
        seen = {_journal_key(r) for r in rows(path)}
        lines = []
        for r in new_rows:
            if (k := _journal_key(r)) not in seen:
                seen.add(k)
                lines.append(json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")
        if lines:
            with open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write("".join(lines))
    return len(lines)


# ---- Ratchet gaps (RM-111, #389) -------------------------------------------

INCIDENT_GRADES = ("reverted", "hot-fixed")
INCIDENT_KINDS = ("work-loss", "escape")


def _filled(row, field):
    value = row.get(field)
    return isinstance(value, str) and bool(value.strip())


def _incidents(jobs):
    """(source, ref) -> (kind, at) for every incident (design 5.5); the first row in each file wins."""
    incidents = {}
    for row in _jsonl(jobs / "grading.jsonl"):
        if isinstance(row.get("job"), str) and row["job"] and row.get("grade") in INCIDENT_GRADES:
            incidents.setdefault(("grading", row["job"]), (row["grade"], row.get("at")))
    for row in _jsonl(jobs.parent / "journal" / "rows.jsonl"):
        if isinstance(row.get("ref"), str) and row["ref"] and row.get("kind") in INCIDENT_KINDS:
            incidents.setdefault(("journal", row["ref"]), (row["kind"], row.get("at")))
    return incidents


def ratchet_gaps(jobs):
    """Escapes and WORK-LOSS rows with no ratchet.jsonl row holding both a guard and a test (RM-111, design 5.5).

    No date filter: a gap stays listed until it is linked, whatever the report window.
    """
    incidents = _incidents(jobs)
    links = {}  # ref -> [missing fields per link row, file order]
    for row in _jsonl(jobs / "ratchet.jsonl"):
        if isinstance(row.get("ref"), str) and row["ref"]:
            links.setdefault(row["ref"], []).append([f for f in ("guard", "test") if not _filled(row, f)])
    gaps = []
    for (_, ref), (kind, at) in incidents.items():
        # the most complete link row decides; ties go to the last row; [] means linked
        missing = min(reversed(links.get(ref, [["guard", "test"]])), key=len)
        if missing:
            gaps.append({"ref": ref, "kind": kind, "at": at if isinstance(at, str) else None, "missing": missing})
    return sorted(gaps, key=lambda g: (g["at"] or "", g["ref"], g["kind"]))


def _jsonl(path):
    # ponytail: split on LF only and decode per line, so a U+2028 / U+0085 inside a string or one bad byte
    # drops at most that line, never the incident or the report; only an unreadable file (OSError) is fatal
    out = []
    for line in path.read_bytes().split(b"\n") if path.exists() else []:
        try:
            row = json.loads(line.decode("utf-8"))
        except ValueError:  # UnicodeDecodeError is a ValueError
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _gap_lines(gaps):
    return ["", "Ratchet gaps", *([f"  {g['ref']}  {g['kind']}  missing {', '.join(g['missing'])}" for g in gaps]
                                 or ["  none"])]


# ---- Ratchet commands (RM-111, #422) ---------------------------------------

REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
JOB_ID_RE = re.compile(r"[0-9]{3,}-.*")  # job ids are NNN-slug
AT_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
COMMIT_RE = re.compile(r"[0-9a-f]{7,40}")


def _line(name, value):
    """Refuse an empty, over-long or unsafe text: any C* category (newline, U+202E, ...) or Zl / Zp (U+2028)."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is empty")
    if len(value) > TEXT_MAX:
        raise ValueError(f"{name} is longer than {TEXT_MAX} characters")
    if any((c := unicodedata.category(ch)).startswith("C") or c in ("Zl", "Zp") for ch in value):
        raise ValueError(f"{name} has a control, format or line-separator character")
    return value


def record_incident(jobs, kind, ref, at, text):
    """One operator work-loss / escape row in journal/rows.jsonl (design 5.1, 5.5). Every field comes from the
    arguments; the clock is read only to refuse a future `at`. Raises ValueError and writes nothing on a refusal."""
    if kind not in INCIDENT_KINDS:
        raise ValueError(f"kind must be one of {', '.join(INCIDENT_KINDS)}")
    if not isinstance(ref, str) or not REF_RE.fullmatch(ref):
        raise ValueError("ref must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}")
    if JOB_ID_RE.fullmatch(ref) or (jobs / ref).exists():
        raise ValueError(f"ref {ref} is a job id; grade the job instead")
    if any(r.get("job") == ref and r.get("grade") in INCIDENT_GRADES for r in _jsonl(jobs / "grading.jsonl")):
        raise ValueError(f"ref {ref} is already a graded incident")
    if not isinstance(at, str) or not AT_RE.fullmatch(at):
        raise ValueError("at must be YYYY-MM-DDTHH:MM:SSZ")
    try:
        when_ = datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise ValueError("at is not a real date and time") from None
    if when_ > datetime.now(timezone.utc):  # the clock only refuses; it is never stored
        raise ValueError("at is in the future")
    _line("text", text)
    row = {"v": 1, "at": at, "day": at[:10], "job": None, "issue": None, "closed_to": None,
           "heading": "didnt_work", "kind": kind, "text": text, "detail": {}, "source": "operator",
           "source_key": {"ref": ref}, "ref": ref}
    if append_journal_rows(jobs, [row]) == 0:
        raise ValueError(f"ref {ref} already recorded")
    return row


def record_link(jobs, ref, guard, test, commit, now=None):
    """Append {ref, kind, guard, test, commit, at} to jobs/ratchet.jsonl under jobs/ratchet.lock (design 5.5).
    `kind` is the incident's own; `at` is the time of writing. The incident and already-linked checks and the
    append all happen under the lock. Raises ValueError and writes nothing on a refusal."""
    import proc  # ponytail: as append_journal_rows, only the writer needs the lock helper
    _line("guard", guard)
    _line("test", test)
    if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        raise ValueError("commit must match [0-9a-f]{7,40}")
    jobs.mkdir(parents=True, exist_ok=True)
    with (jobs / "ratchet.lock").open("w") as held:
        proc.lock(held)
        kinds = [kind for (_, r), (kind, _) in _incidents(jobs).items() if r == ref]
        if not kinds:
            raise ValueError(f"ref {ref} is not an incident")
        if len(kinds) > 1:
            raise ValueError(f"ref {ref} is ambiguous")
        path = jobs / "ratchet.jsonl"
        if any(r.get("ref") == ref and _filled(r, "guard") and _filled(r, "test") for r in _jsonl(path)):
            raise ValueError(f"ref {ref} is already linked")
        at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        row = {"ref": ref, "kind": kinds[0], "guard": guard, "test": test, "commit": commit, "at": at}
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n")
    return row
