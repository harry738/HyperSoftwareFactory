"""Offline gh for replay benchmark runs (RM-099): answers the engine's issue and PR calls from one task, records
writes in a state file, and fails loudly on any call it does not know. No token, no network.

Usage: python bench_gh.py <gh arguments>   (the engine runs it through FACTORY_GH)
Env: BENCH_TASK (JSON with instance_id and problem_statement), BENCH_GH_STATE (this task's state file, made on
first use), BENCH_ORIGIN (optional: the bare origin, for PR head SHAs).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote

REPO = {"html_url": "https://bench.invalid/repo", "delete_branch_on_merge": True,
        "allow_merge_commit": True, "allow_squash_merge": True, "allow_rebase_merge": True}
AT = "2026-01-01T00:00:00Z"


def hold(lock_path):
    """An exclusive lock on lock_path, freed when the process exits: the engine may call gh from two processes."""
    held = open(lock_path, "w")
    if os.name == "nt":
        import msvcrt
        while True:
            try:
                msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
                return held
            except OSError:
                time.sleep(0.05)
    import fcntl
    fcntl.flock(held, fcntl.LOCK_EX)
    return held


def fresh(task):
    title, _, body = task["problem_statement"].partition("\n")
    return {"issues": [{"number": 1, "title": title.strip() or task["instance_id"], "body": body.strip(),
                        "labels": ["factory"], "state": "OPEN", "comments": []}],
            "prs": [], "labels": [{"name": "factory"}], "unsupported": []}


def head_sha(branch):
    origin = os.environ.get("BENCH_ORIGIN")
    if not origin or not branch:
        return ""
    r = subprocess.run(["git", "--git-dir", origin, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                       capture_output=True, text=True, encoding="utf-8", errors="surrogateescape")
    return r.stdout.strip()


def answer(s, a):
    """(output, exit code) for one gh call; s, the state, is changed in place."""
    def opt(name):
        return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else None

    def issue():
        return next(i for i in s["issues"] if i["number"] == int(a[2]))

    def pr():
        return next(p for p in s["prs"] if p["number"] == int(a[2]))

    path = a[1] if a[:1] == ["api"] and len(a) > 1 else ""
    if a[:2] == ["api", "user"]:
        return "bench", 0
    if path == "repos/{owner}/{repo}" and "PATCH" not in a:
        return json.dumps(REPO), 0
    if "/labels/" in path:
        name = unquote(path.rsplit("/", 1)[1])
        return (json.dumps({"name": name}), 0) if any(x["name"] == name for x in s["labels"]) else ("gh: Not Found (HTTP 404)", 1)
    if path.endswith("/comments") or "/dependencies/blocked_by" in " ".join(a):
        return "[]", 0
    if path.endswith("/check-runs?per_page=100"):
        return json.dumps({"total_count": 0, "check_runs": []}), 0
    if path.endswith("/status"):
        return json.dumps({"state": "pending", "statuses": []}), 0
    if a[:2] == ["label", "list"]:
        return json.dumps([x for x in s["labels"] if (opt("--search") or "") in x["name"]]), 0
    if a[:2] == ["label", "create"]:
        s["labels"].append({"name": a[2]})
        return "", 0
    if a[:2] == ["issue", "list"]:
        want = opt("--label")
        return json.dumps([{"number": i["number"], "title": i["title"]} for i in s["issues"]
                           if i["state"] == "OPEN" and (want is None or want in i["labels"])]), 0
    if a[:2] == ["issue", "view"]:
        i = issue()
        return json.dumps({"number": i["number"], "title": i["title"], "body": i["body"], "state": i["state"],
                           "author": {"login": "bench"}, "labels": [{"name": x} for x in i["labels"]],
                           "url": "https://bench.invalid/issues/%d" % i["number"],
                           "comments": [{"author": {"login": "bench"}, "body": c, "createdAt": AT} for c in i["comments"]]}), 0
    if a[:2] == ["issue", "edit"]:
        i = issue()
        add = set(filter(None, (opt("--add-label") or "").split(",")))
        drop = set(filter(None, (opt("--remove-label") or "").split(",")))
        i["labels"] = sorted((set(i["labels"]) | add) - drop)
        return "", 0
    if a[:2] == ["issue", "comment"]:
        issue()["comments"].append(opt("--body") or "")
        return "", 0
    if a[:2] == ["issue", "create"]:
        n = len(s["issues"]) + 1
        s["issues"].append({"number": n, "title": opt("--title") or "", "body": opt("--body") or "", "labels": [],
                            "state": "OPEN", "comments": []})
        return "https://bench.invalid/issues/%d" % n, 0
    if a[:2] == ["pr", "list"]:
        state = (opt("--state") or "open").upper()
        return json.dumps([{"number": p["number"], "url": p["url"], "headRefName": p["head"], "isDraft": p["isDraft"],
                            "isCrossRepository": False, "labels": [{"name": x} for x in p["labels"]],
                            "author": {"login": "bench"}, "headRefOid": head_sha(p["head"]), "title": p["title"],
                            "state": p["state"], "updatedAt": AT}
                           for p in s["prs"] if opt("--head") in {None, p["head"]} and state in {"ALL", p["state"]}]), 0
    if a[:2] == ["pr", "create"]:
        n = 100 + len(s["prs"])
        s["prs"].append({"number": n, "url": "https://bench.invalid/pull/%d" % n, "head": opt("--head"),
                         "title": opt("--title") or "", "body": opt("--body") or "", "isDraft": "--draft" in a,
                         "state": "OPEN", "labels": [], "comments": []})
        return s["prs"][-1]["url"], 0
    if a[:2] == ["pr", "view"]:
        p = pr()
        return json.dumps({"isDraft": p["isDraft"], "state": p["state"], "comments": p["comments"], "reviews": [],
                           "baseRefName": "main", "mergeable": "MERGEABLE", "headRefOid": head_sha(p["head"])}), 0
    if a[:2] == ["pr", "edit"]:
        p = pr()
        if opt("--add-label"):
            p["labels"] = sorted(set(p["labels"]) | {opt("--add-label")})
        return "", 0
    if a[:2] == ["pr", "ready"]:
        pr()["isDraft"] = False
        return "", 0
    if a[:2] == ["pr", "comment"]:
        pr()["comments"].append({"author": {"login": "bench"}, "body": opt("--body") or "", "createdAt": AT})
        return "", 0
    if a[:2] == ["pr", "checks"]:
        return "[]", 0  # ponytail: a bench run has no CI; the gate is the check
    return "bench_gh: unsupported call: %s" % " ".join(a), 2


def main(a):
    if not os.environ.get("BENCH_TASK") or not os.environ.get("BENCH_GH_STATE"):
        sys.exit("bench_gh: BENCH_TASK and BENCH_GH_STATE must be set")
    for stream in (sys.stdout, sys.stderr):  # Windows: the console code page can't print every brief
        stream.reconfigure(encoding="utf-8")
    path = Path(os.environ["BENCH_GH_STATE"])
    held = hold(path.with_name(path.name + ".lock"))
    s = json.loads(path.read_text(encoding="utf-8")) if path.exists() else \
        fresh(json.loads(Path(os.environ["BENCH_TASK"]).read_text(encoding="utf-8")))
    try:
        out, code = answer(s, a)
    except (StopIteration, ValueError, IndexError):
        out, code = "bench_gh: no such issue or PR: %s" % " ".join(a), 1
    if code == 2:
        s["unsupported"].append(out)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    held.close()
    print(out, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
