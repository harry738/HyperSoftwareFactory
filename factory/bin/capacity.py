"""Hold new jobs while a project has its open-PR limit, `pr.max_open` (RM-015).

`factory run` calls held() before it creates a job from a ready issue. Without `pr.max_open` it starts as before
and calls nothing. With it, the open PRs are listed with gh, and only a same-repo PR on a real job's branch counts,
as factory/bin/policy decides. At or over the limit, or when gh fails or the list may be cut short, no new job
starts this run (fail closed): held() prints why and appends one `"type": "pr-max-open"` row to events.jsonl.
Jobs already in flight carry on.
"""

import json
import os
import shlex
import subprocess
import time

import proc

GH = shlex.split(os.environ.get("FACTORY_GH", "gh"))  # tests point this at a stand-in
LIMIT = 1000  # a list this long may be cut short, so it is not counted


def job_branches(jobs):
    """Each job's branch. An unreadable job.json never makes a PR a factory PR."""
    branches = set()
    for f in jobs.glob("*/job.json"):
        try:
            branch = json.loads(f.read_text()).get("branch")
        except (OSError, ValueError):
            continue
        if branch:
            branches.add(branch)
    return branches


def open_job_prs(repo, jobs):
    """The number of open factory PRs. Raises RuntimeError when they cannot be counted."""
    res = subprocess.run([*GH, "pr", "list", "--state", "open", "--limit", str(LIMIT),
                          "--json", "number,headRefName,isCrossRepository"], cwd=repo, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"could not list open PRs: {(res.stderr or res.stdout).strip()}")
    try:
        prs = json.loads(res.stdout)
    except ValueError:
        raise RuntimeError("could not read gh's list of open PRs") from None
    if len(prs) >= LIMIT:
        raise RuntimeError(f"{len(prs)} open PRs, the list may be cut short")
    branches = job_branches(jobs)
    return sum(1 for p in prs if not p.get("isCrossRepository") and p.get("headRefName") in branches)


def may_start(config, repo, jobs):
    """(True, "") when a new job may start, else (False, why)."""
    most = (config.get("pr") or {}).get("max_open")
    if most is None:
        return True, ""
    try:
        n = open_job_prs(repo, jobs)
    except RuntimeError as e:
        return False, f"run: {e}; pr.max_open is {most}: no new job"
    if n >= most:
        return False, f"run: {n} open factory PRs, pr.max_open is {most}: no new job"
    return True, ""


def held(config, repo, jobs, issue):
    """None when a new job may start; otherwise why not, printed and logged."""
    ok, why = may_start(config, repo, jobs)
    if ok:
        return None
    print(why, flush=True)
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "job": None, "issue": int(issue),
           "type": "pr-max-open", "why": why, "policy_id": os.environ.get("FACTORY_POLICY"), "hsf": proc.hsf()}
    jobs.mkdir(parents=True, exist_ok=True)
    with (jobs / "events.lock").open("w") as lock:  # the lock factory/bin/job takes for the same file
        proc.lock(lock)
        with (jobs / "events.jsonl").open("a") as f:
            f.write(json.dumps(row) + "\n")
    return why
