"""The weekly Kaizen report (RM-068): delivery metrics from a project's jobs/events.jsonl and jobs/*/usage.jsonl.

  report(jobs, days, now) -> dict    reads only; a row it cannot parse is skipped, never fatal
  text(report) -> str                the plain-text form `factory kaizen` prints
"""

import json
from datetime import datetime, timedelta, timezone
from statistics import median


def rows(path):
    out = []
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def when(row):
    try:
        return datetime.fromisoformat(str(row.get("at")).replace("Z", "+00:00"))
    except ValueError:
        return None


def report(jobs, days=7, now=None):
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    # stage changes only: typed rows (mcp, cleanup) are not moves
    moves = sorted((r for r in rows(jobs / "events.jsonl") if "type" not in r and r.get("job") and when(r)), key=when)
    first = {}
    for r in moves:
        first.setdefault(r["job"], when(r))
    recent = [r for r in moves if when(r) >= since]
    active = {r["job"] for r in recent}
    merged = {r["job"]: when(r) for r in recent if r.get("to") == "merged"}
    rounds = {}
    for r in recent:
        rounds[r["job"]] = max(rounds.get(r["job"], 0), r.get("round") or 0)
    escalated = {r["job"] for r in recent if r.get("to") == "needs-human"}
    day = since.strftime("%Y-%m-%d")  # usage rows carry a day, not a time; rows without one don't count
    usage = [r for f in sorted(jobs.glob("*/usage.jsonl")) for r in rows(f) if str(r.get("day") or "") >= day]
    lead = [(merged[j] - first[j]).total_seconds() / 3600 for j in merged]
    cost = round(sum(r.get("cost_usd") or 0 for r in usage), 2)
    return {"days": days, "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "jobs_started": sum(1 for t in first.values() if t >= since), "jobs_merged": len(merged),
            "lead_time_hours_median": round(median(lead), 1) if lead else None,
            "rounds_per_job": round(sum(rounds.values()) / len(rounds), 2) if rounds else None,
            "escalation_rate": round(len(escalated) / len(active), 2) if active else None,
            "failed_stage_rate": round(sum(1 for r in usage if not r.get("ok")) / len(usage), 2) if usage else None,
            "cost_usd": cost, "cost_per_merged_job_usd": round(cost / len(merged), 2) if merged else None}


def text(rep):
    def show(v, unit="", pre=""):
        return "-" if v is None else f"{pre}{v}{unit}"
    return "\n".join([
        f"Kaizen, last {rep['days']} days (since {rep['since']})",
        f"  jobs started            {rep['jobs_started']}",
        f"  jobs merged             {rep['jobs_merged']}",
        f"  lead time, median       {show(rep['lead_time_hours_median'], ' h')}  (first stage change to merge)",
        f"  rounds per job          {show(rep['rounds_per_job'])}",
        f"  escalation rate         {show(rep['escalation_rate'])}  (jobs sent to needs-human / jobs active)",
        f"  failed-stage rate       {show(rep['failed_stage_rate'])}  (stage runs not ok / stage runs)",
        f"  cost                    ${rep['cost_usd']}",
        f"  cost per merged job     {show(rep['cost_per_merged_job_usd'], pre='$')}",
    ])
