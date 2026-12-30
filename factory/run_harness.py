"""The shared end-to-end harness of factory/test_run.py, moved here as is (RM-001, test_run split slice 1): stand-ins
for gh and claude, a local bare repo as origin, the docker stand-in and the helpers the tests use. Importing it makes
a new temp folder (TMP) for the importing process, so a test file that imports it shares no state with another
process's run. Call set_up() first, then onboard as test_onboard_registers_clones_and_reports does.

`factory test-drive` and factory/test_bench.py read FAKE_GH and FAKE_CLAUDE from this file's source, not by import.
"""

import contextlib
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from testgit import run_git  # noqa: E402

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-run-test-"))
HOME = TMP / "home"
PY = Path(sys.executable).as_posix()

FAKE_GH = r'''
import json, os, re, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
path = Path(__file__).with_name("gh-state.json")
# One call at a time reads, changes and writes the state: a demo's dashboard runs `factory check` alongside the
# engine, and two calls at once would read a half-written file or write back a stale copy. Freed on exit.
held = open(path.with_name("gh-state.lock"), "w")
if os.name == "nt":
    import msvcrt
    while True:
        try:
            msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            time.sleep(0.05)
else:
    import fcntl
    fcntl.flock(held, fcntl.LOCK_EX)
s = json.loads(path.read_text())
origin = lambda *args, **kw: subprocess.run(["git", "--git-dir", str(path.with_name("origin.git")), *args],
                                            capture_output=True, text=True, **kw)
def move_base():  # someone pushes a new commit to main, in a file nobody else writes
    n = s["base_moves"] = s.get("base_moves", 0) + 1
    e = {**os.environ, "GIT_INDEX_FILE": str(path.with_name("base-index")), "GIT_AUTHOR_NAME": "t",
         "GIT_AUTHOR_EMAIL": "t@example.test", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test"}
    blob = origin("hash-object", "-w", "--stdin", input="moved %d\n" % n, check=True).stdout.strip()
    origin("read-tree", "main", env=e, check=True)
    origin("update-index", "--add", "--cacheinfo", "100644,%s,moved-base-%d.txt" % (blob, n), env=e, check=True)
    tree = origin("write-tree", env=e, check=True).stdout.strip()
    commit = origin("commit-tree", tree, "-p", "main", "-m", "base moved %d" % n, env=e, check=True).stdout.strip()
    origin("update-ref", "refs/heads/main", commit, check=True)
a = sys.argv[1:]
opt = lambda name: a[a.index(name) + 1] if name in a else None
issue = lambda: next(i for i in s["issues"] if i["number"] == int(a[2]))
pr = lambda n=None: next(p for p in s["prs"] if p["number"] == int(n or a[2]))
out = lambda x: print(x if isinstance(x, str) else json.dumps(x))
now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
if os.environ.get("FAKE_GH_FAIL") and " ".join(a).startswith(os.environ["FAKE_GH_FAIL"]):
    sys.exit("fake gh: %s failed" % " ".join(a))
if a[:2] == ["api", "user"]:
    if "-i" in a and os.environ.get("FAKE_SCOPES"):  # a classic token's scopes come back as a header
        print("HTTP/2.0 200 OK\nX-Oauth-Scopes: %s\n" % os.environ["FAKE_SCOPES"])
    out("operator")
elif a[0] == "api" and "/actions/jobs/" in a[1]:
    ran = not a[1].endswith("/901")  # job 901 is the one GitHub never started
    step = {"902": "cancelled", "903": "cancelled"}.get(a[1].rsplit("/", 1)[1], "failure")  # 902 timed out, 903 lost its runner
    out({"conclusion": "timed_out" if a[1].endswith("/902") else "failure",
         "steps": [{"name": "test", "conclusion": step}] if ran else [], "runner_name": "runner-1" if ran else ""})
elif a[:2] == ["run", "rerun"]:
    held = {p["number"]: [c for c in p.get("checks") or [] if "/runs/%s/" % a[2] in (c.get("link") or "")] for p in s["prs"]}
    if any(c["bucket"] == "pending" for cs in held.values() for c in cs):  # GitHub re-runs only a finished run
        sys.exit("run %s cannot be rerun; This workflow is already running" % a[2])
    s.setdefault("reruns", []).append(a[2])  # the run ids re-run
    s.setdefault("rerun_prs", []).extend(n for n, cs in held.items() if cs)  # the PRs whose checks this run holds
    if not os.environ.get("FAKE_CHECKS") or os.environ.get("FAKE_RERUN_PASSES"):  # the account is fixed: the re-run passes
        for p in s["prs"]:
            p["checks"], p["rerun"] = [], True
elif a[:2] == ["run", "view"]:  # a failed job's log, from logs: {job id: text}
    if opt("--job") not in s.get("logs", {}):
        sys.exit("fake gh: no log for job %s" % opt("--job"))
    out(s["logs"][opt("--job")])
elif a[:2] == ["pr", "merge"]:
    pr()["merge_args"] = a[3:]
    if os.environ.get("FAKE_MERGE_BASE"):  # does what GitHub would merge contain the newest main?
        pr()["merge_had_base"] = origin("merge-base", "--is-ancestor", "main", "refs/heads/" + pr()["head"]).returncode == 0
    if os.environ.get("FAKE_HEAD_MOVED"):  # someone pushed to the branch after the merge gate passed
        pr()["headRefOid"] = "f" * 40
        path.write_text(json.dumps(s, indent=1))
        sys.exit("GraphQL: Head branch was modified. Review and try the merge again. (mergePullRequest)")
    pr()["state"] = "MERGED"
elif a[0] == "api" and "/labels/" in a[1]:  # one label by exact name, as GitHub answers it
    from urllib.parse import unquote
    if not any(l["name"] == unquote(a[1].rsplit("/", 1)[1]) for l in s.setdefault("labels", [])):
        sys.exit("gh: Not Found (HTTP 404)")
    out({"name": unquote(a[1].rsplit("/", 1)[1])})
elif a[0] == "api" and a[1].endswith("/comments"):
    out(pr(re.search(r"/pulls/(\d+)/", a[1]).group(1)).get("inline", []))
elif a[:2] == ["issue", "list"]:
    out([{"number": i["number"], "title": i["title"]} for i in s["issues"] if opt("--label") in i["labels"] and i["state"] == "OPEN"])
elif a[:2] == ["issue", "view"]:
    i = issue()
    out({"number": i["number"], "title": i["title"], "body": i["body"], "author": {"login": "author"}, "state": i["state"],
         "labels": [{"name": l} for l in i["labels"]], "url": "https://example.test/issues/%d" % i["number"],
         "comments": [{"author": {"login": "operator"}, "body": c, "createdAt": "2026-01-01T00:00:00Z"} for c in i["comments"]]})
elif a[:2] == ["issue", "create"]:
    n = len(s["issues"]) + 1
    s["issues"].append({"number": n, "title": opt("--title"), "body": opt("--body"), "labels": [], "state": "OPEN", "comments": []})
    out("https://example.test/issues/%d" % n)
elif a[:2] == ["issue", "comment"]:
    issue()["comments"].append(opt("--body"))
elif a[:2] == ["issue", "edit"]:
    i = issue()
    i["labels"] = sorted((set(i["labels"]) | set((opt("--add-label") or "").split(","))) - set((opt("--remove-label") or "").split(",")) - {""})
elif a[:2] == ["pr", "list"]:
    if not opt("--head") and os.environ.get("FAKE_PR_LIST_FAIL"):
        sys.exit("HTTP 502: Bad Gateway")
    out([{"number": p["number"], "url": p["url"], "headRefName": p["head"], "isDraft": p.get("isDraft", False),
          "isCrossRepository": p.get("isCrossRepository", False), "labels": [{"name": l} for l in p.get("labels", [])],
          "author": {"login": p.get("author", "operator")}, "headRefOid": p.get("headRefOid", "sha0"),
          "title": p.get("title", ""), "state": p["state"], "updatedAt": now}  # the last three for the dashboard's list
         for p in (s["prs"][::-1] if opt("--state") == "merged" else s["prs"])  # merged: newest first, as GitHub lists them
         if opt("--head") in {None, p["head"]} and (opt("--state") == "all" or p["state"] == (opt("--state") or "open").upper())])
elif a[:2] == ["pr", "edit"]:
    p = pr()
    p["labels"] = sorted(set(p.get("labels", [])) | {opt("--add-label")})
    s.setdefault("pr_edits", []).append(p["number"])
elif a[:2] == ["pr", "create"]:
    n = 10 + len(s["prs"])
    s["prs"].append({"number": n, "url": "https://example.test/pull/%d" % n, "head": opt("--head"), "title": opt("--title"),
                     "body": opt("--body"), "isDraft": "--draft" in a, "state": "OPEN", "comments": []})
    out(s["prs"][-1]["url"])
elif a[:2] == ["pr", "view"]:
    p = pr()
    out({"isDraft": p["isDraft"], "state": p["state"], "comments": p["comments"], "reviews": p.get("reviews", []),
         "baseRefName": p.get("baseRefName", "main"), "files": [{"path": f} for f in p.get("files", [])],
         "mergeable": os.environ.get("FAKE_MERGEABLE") or p.get("mergeable", "MERGEABLE"),
         "headRefOid": None if os.environ.get("FAKE_NO_HEAD_SHA") else p.get("headRefOid", "sha0")})
elif a[:2] == ["pr", "checks"]:
    if os.environ.get("FAKE_CHECKS") and not (os.environ.get("FAKE_RERUN_PASSES") and pr().get("rerun")):  # they stay on the PR until a re-run, as on GitHub
        pr()["checks"] = json.loads(os.environ["FAKE_CHECKS"])
        path.write_text(json.dumps(s, indent=1))
    run_of = lambda c: (re.search(r"/runs/(\d+)/", c.get("link") or "") or [None, None])[1]
    if "--watch" in a and "--fail-fast" not in a:  # a watch that lasts until every check has finished: their runs end
        s.setdefault("finished_runs", []).extend(run_of(c) for c in pr().get("checks") or [] if isinstance(c, dict))
    for p in s["prs"]:  # a run that ended has ended on every PR whose checks point at it, as on GitHub
        for c in p.get("checks") if isinstance(p.get("checks"), list) else []:
            c["bucket"] = "pass" if c["bucket"] == "pending" and run_of(c) in s.get("finished_runs", []) else c["bucket"]
    path.write_text(json.dumps(s, indent=1))  # a failed watch exits before the end
    if "--watch" in a:  # the CI wait: the base and the labels can change while it lasts
        waits = pr()["ci_waits"] = pr().get("ci_waits", 0) + 1
        if os.environ.get("FAKE_CI_HEADS"):
            pr().setdefault("ci_heads", []).append(origin("rev-parse", "refs/heads/" + pr()["head"]).stdout.strip())
        if os.environ.get("FAKE_BASE_MOVES") == "every" or (os.environ.get("FAKE_BASE_MOVES") == "first" and waits == 1):
            move_base()
        if os.environ.get("FAKE_BASE_RED"):  # the base's own CI fails meanwhile
            s.setdefault("check_runs", {})["main"] = [{"name": os.environ["FAKE_BASE_RED"], "status": "completed", "conclusion": "failure"}]
        if os.environ.get("FAKE_CI_HAND_MERGE"):  # a person merges the PR by hand, which moves the base
            pr()["state"] = "MERGED"
            move_base()
        if os.environ.get("FAKE_CI_LABEL"):
            i = next(i for i in s["issues"] if i["number"] == int(os.environ["FAKE_CI_LABEL"]))
            i["labels"] = sorted(set(i["labels"]) | {"human-merge"})
    if pr().get("checks") == "error":
        sys.exit("HTTP 502: Bad Gateway")
    checks = pr().get("checks", [])
    out(checks)
    if "--watch" in a and any(c["bucket"] == "fail" for c in checks):
        sys.exit(1)
elif a[:2] == ["pr", "ready"]:
    pr()["isDraft"] = False
elif a[:2] == ["pr", "comment"]:
    pr()["comments"].append({"author": {"login": "operator"}, "body": opt("--body"), "createdAt": now})
elif a[:2] == ["label", "list"]:
    out([{"name": l["name"]} for l in s.setdefault("labels", []) if (opt("--search") or "") in l["name"]])
elif a[:2] == ["label", "create"]:
    if os.environ.get("FAKE_NO_LABELS", ""):  # a token without Issues: write
        sys.exit("HTTP 403: Resource not accessible by personal access token")
    if any(l["name"] == a[2] for l in s.setdefault("labels", [])):
        sys.exit("label with name %r already exists; use `--force` to update its color and description" % a[2])
    s["labels"].append({"name": a[2], "color": opt("--color"), "description": opt("--description")})
elif a[0] == "api" and a[1] == "repos/{owner}/{repo}":  # the repo's settings; a login without admin sees none
    r = s.setdefault("repo", {"html_url": "https://example.test/o/demo", "delete_branch_on_merge": True,
                              "allow_merge_commit": True, "allow_squash_merge": True, "allow_rebase_merge": True})
    if "PATCH" in a:
        if os.environ.get("FAKE_NOT_ADMIN") or os.environ.get("FAKE_NO_WRITE"):
            sys.exit("gh: Resource not accessible by personal access token (HTTP 403)")
        k, v = a[a.index("-F") + 1].split("=")
        r[k] = v == "true"
    else:
        out({k: v for k, v in r.items() if not (os.environ.get("FAKE_NOT_ADMIN") and k.startswith(("allow_", "delete_")))})
elif a[0] == "api" and a[1].endswith("/protection"):  # stored as GitHub answers a GET
    if os.environ.get("FAKE_NOT_ADMIN") or ("PUT" in a and os.environ.get("FAKE_NO_WRITE")):
        sys.exit("gh: Resource not accessible by personal access token (HTTP 403)")
    if "PUT" in a:
        b = s["protection_put"] = json.loads(sys.stdin.read() if opt("--input") == "-" else Path(opt("--input")).read_text())
        st = b["required_status_checks"]
        s["protection"] = {"required_status_checks": st and {"strict": st["strict"], "contexts": [c["context"] for c in st["checks"]],
                                                             "checks": [{"context": c["context"], "app_id": c.get("app_id")} for c in st["checks"]]},
                           "required_pull_request_reviews": b["required_pull_request_reviews"], "enforce_admins": {"enabled": b["enforce_admins"]},
                           **{k: {"enabled": b[k]} for k in ("allow_force_pushes", "allow_deletions", "required_linear_history",
                                                             "block_creations", "required_conversation_resolution", "lock_branch")}}
    elif s.get("protection"):
        out(s["protection"])
    else:
        sys.exit("gh: Branch not protected (HTTP 404)")
elif a[0] == "api" and "/actions/runs" in a[1]:  # workflow_runs: {sha: [{id, event, check_suite_id}]}
    from urllib.parse import parse_qs, urlsplit
    q = parse_qs(urlsplit(a[1]).query)
    sha, ev = q.get("head_sha", [None])[0], q.get("event", [None])[0]
    runs = s.get("workflow_runs", {}).get(sha, []) if sha else [r for rs in s.get("workflow_runs", {}).values() for r in rs]
    if ev:
        runs = [r for r in runs if r.get("event") == ev]
    out({"workflow_runs": runs})
elif a[0] == "api" and "/check-runs" in a[1]:  # check_runs: {commit or branch: [runs]}
    out({"check_runs": s.get("check_runs", {}).get(a[1].split("/commits/")[1].split("/")[0], [])})
elif a[0] == "api" and a[1].endswith("/status"):  # statuses: {commit or branch: [commit statuses]}
    out({"statuses": s.get("statuses", {}).get(a[1].split("/commits/")[1].split("/")[0], [])})
elif a[0] == "api" and "/contents/" in a[1]:  # GitHub's copy of the clone's origin
    from urllib.parse import unquote, urlsplit
    u = urlsplit(a[1])
    spot = "refs/remotes/origin/%s:%s" % (unquote(u.query.split("ref=", 1)[1]), unquote(u.path.split("/contents/", 1)[1]))
    subprocess.run(["git", "fetch", "-q", "--prune", "origin"], capture_output=True)
    kind = subprocess.run(["git", "cat-file", "-t", spot], capture_output=True, text=True).stdout.strip()
    if kind == "tree":
        out([{"name": n} for n in subprocess.run(["git", "ls-tree", "--name-only", spot], capture_output=True, text=True).stdout.split()])
    elif kind == "blob":
        out({"name": spot.rsplit("/", 1)[-1]})
    else:
        sys.exit("gh: Not Found (HTTP 404)")
else:
    sys.exit("fake gh: unhandled " + " ".join(a))
path.write_text(json.dumps(s, indent=1))
'''

FAKE_CLAUDE = r'''
import json, os, re, subprocess, sys, time
from pathlib import Path
a = sys.argv[1:]
if a == ["auth", "status"]:  # the readiness checklist asks these two
    print(json.dumps({"loggedIn": not os.environ.get("FAKE_LOGGED_OUT", ""), "authMethod": "claude.ai"}))
    sys.exit(0)
if a == ["--version"]:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
agent = Path(a[a.index("--append-system-prompt-file") + 1]).stem.removeprefix("agent-")
prompt = a[a.index("-p") + 1]
# One file per call: parallel reviewers appending to one file garble it on Windows.
log = Path(__file__).with_name("claude-calls")
log.mkdir(exist_ok=True)
(log / ("%020d-%d.json" % (time.time_ns(), os.getpid()))).write_text(json.dumps(
    {"agent": agent, "cwd": Path.cwd().as_posix(), "args": a,
     "token": bool(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")),
     "bash_timeouts": [os.environ.get("BASH_MAX_TIMEOUT_MS", ""), os.environ.get("BASH_DEFAULT_TIMEOUT_MS", "")],
     "settings": json.loads(a[a.index("--settings") + 1]) if "--settings" in a else None}))
folder = Path(re.search(r"Job folder: (.+?)/\. ", prompt).group(1))
worktree = Path(re.search(r"Worktree: (.+?)\. Branch", prompt).group(1))
raw_tools = json.loads(os.environ.get("FAKE_MCP_TOOLS") or "[]")
if raw_tools and isinstance(raw_tools[0], list):  # list of tool lists, one per stage start
    step = folder / ("mcp-start-" + agent)
    idx = int(step.read_text()) if step.exists() else 0
    step.write_text(str(idx + 1))
    init_tools = raw_tools[min(idx, len(raw_tools) - 1)]
else:
    init_tools = raw_tools
init = {"type": "system", "subtype": "init", "tools": init_tools}
if os.environ.get("FAKE_MCP_SERVERS"):
    init["mcp_servers"] = json.loads(os.environ["FAKE_MCP_SERVERS"])
print(json.dumps(init), flush=True)
time.sleep(float(os.environ.get("FAKE_PACE") or 0))  # factory test-drive --pace: time for a dashboard to show the stage
if os.environ.get("FAKE_INIT_WAIT") == agent:  # time for run to stop it at init, as a real CLI waits on the model
    time.sleep(3)
if os.environ.get("FAKE_CLOSE_AFTER") == agent:  # the schedule window closes while this stage runs
    Path(os.environ["FACTORY_NOW"][1:]).write_text("mon 05:00")
if os.environ.get("FAKE_FAIL") == agent:
    if os.environ.get("FAKE_RAW"):  # a line of output as it came, before the CLI's result
        print(os.environ["FAKE_RAW"], flush=True)
    print(json.dumps({"type": "result", "is_error": True, "result": "boom"}))
    sys.exit(1)
if os.environ.get("FAKE_RESULT", "").partition("=")[0] == agent and ("--resume" in a or not os.environ.get("FAKE_CUT_ON_RESUME")):
    if os.environ.get("FAKE_TAIL"):  # output from the code under build, before the CLI's result
        print(json.dumps({"type": "user", "message": os.environ["FAKE_TAIL"]}), flush=True)
    print(json.dumps({"type": "result", "is_error": True, "result": os.environ["FAKE_RESULT"].partition("=")[2],
                      "session_id": "s-cut-" + agent}))
    sys.exit(1)
if os.environ.get("FAKE_UNAVAILABLE") and a[a.index("--model") + 1] == os.environ["FAKE_UNAVAILABLE"]:
    out = {"type": "result", "is_error": True, "result": os.environ.get("FAKE_UNAVAILABLE_SAYS") or "You've hit your Fable limit, resets 7am"}
    if os.environ.get("FAKE_UNAVAILABLE_SESSION"):
        out["session_id"] = os.environ["FAKE_UNAVAILABLE_SESSION"]
    print(json.dumps(out))
    sys.exit(1)
if os.environ.get("FAKE_STALL") == agent:
    time.sleep(120)
if os.environ.get("FAKE_RUNAWAY", "") == agent:  # busy, never silent: only the wall-clock timeout stops it
    for _ in range(240):
        print(json.dumps({"type": "assistant", "message": "still working"}), flush=True)
        time.sleep(0.5)
if os.environ.get("FAKE_CAPPED", "") == agent:  # the CLI's own turn cap, with a passing-failure word in its text
    print(json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                      "result": "Reached the maximum number of turns after a 429", "session_id": "s-capped"}))
    sys.exit(1)
if os.environ.get("FAKE_FLAKY") == agent and not (folder / "flaky-done").exists():
    (folder / "flaky-done").write_text("")
    print(json.dumps({"type": "result", "is_error": True, "result": "API Error: 429 rate limit exceeded", "session_id": "s-flaky"}))
    sys.exit(1)
job = json.loads((folder / "job.json").read_text())
rd = folder / ("round-%d" % job["round"])
if os.environ.get("FAKE_RUNAWAY_UNCOMMITTED") == agent and job["round"] > 1:  # #473: edits build.md, no READY
    if os.environ.get("FAKE_PARTIAL"):  # the first of several fixes, committed
        (worktree / "feature.txt").write_text("issue %d round %d\n" % (job["issue"], job["round"]))
        subprocess.run(["git", "-C", str(worktree), "add", "feature.txt"], check=True)
        subprocess.run(["git", "-C", str(worktree), "-c", "user.email=b@example.test", "-c", "user.name=builder",
                        "commit", "-q", "-m", "First fix"], check=True)
    with (folder / "build.md").open("a") as f:
        f.write("\n## Round %d\n- fixing it\n" % job["round"])
    for _ in range(240):
        print(json.dumps({"type": "assistant", "message": "still fixing"}), flush=True)
        time.sleep(0.5)
if agent == "intake" and os.environ.get("FAKE_INTAKE") == "NEEDS-INFO":
    (folder / "intake.md").write_text("DECISION: NEEDS-INFO\nRISK: low\nSURFACES: none\nRESCOPED: no\n\n## Summary\n- one question first\n\n"
                                      "## Questions\n1. Which folder should feature.txt go in?\n")
elif agent == "intake":
    (folder / "intake.md").write_text("DECISION: ACCEPT\nRISK: low\nSURFACES: none\nRESCOPED: no\n\n## Summary\n- small and clear\n\n## Scope\nAdd the file.\n")
elif agent == "spec-writer" and os.environ.get("FAKE_SPEC"):
    (folder / "spec.md").write_text(os.environ["FAKE_SPEC"] + "\n\n## Why\nThree features in one issue: split it into three.\n")
elif agent == "spec-writer":  # FAKE_SPEC_FIXED: what it writes when sent back
    criteria = ("--resume" in a and os.environ.get("FAKE_SPEC_FIXED")) or os.environ.get("FAKE_SPEC_AC") or "1. AC-1: feature.txt exists"
    (folder / "spec.md").write_text("# %s\n\n## Acceptance criteria\n" % job["title"] + criteria + "\n\n## Out of scope\nNothing.\n")
elif agent == "holdout" and os.environ.get("FAKE_SILENT") != agent:  # RM-070: written from spec.md only
    (folder / "holdouts.sh").write_text("test -f feature.txt && echo AC-1 held\n")
elif agent == "builder":
    skip = os.environ.get("FAKE_GATE_FAIL", "") and job["round"] == 1  # round 1 commits without the file checks.sh tests
    (worktree / ("draft.txt" if skip else "feature.txt")).write_text("issue %d round %d\n" % (job["issue"], job["round"]))
    if os.environ.get("FAKE_TOUCH"):
        (worktree / os.environ["FAKE_TOUCH"]).write_text("{}\n")
    git = ["git", "-C", str(worktree), "-c", "user.email=b@example.test", "-c", "user.name=builder"]
    fixed = not subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    for args in [] if fixed else (["add", "-A"], ["commit", "-q", "-m", "Add feature"]):  # fixed: committed earlier
        for attempt in range(5):  # on Windows, writing an object can fail while a scanner holds its folder
            done = subprocess.run(git + args, capture_output=True, text=True)
            if done.returncode == 0:
                break
            time.sleep(0.3)
        else:
            sys.exit("fake builder: git %s: %s" % (args[0], done.stderr))
    (folder / "build.md").write_text("STATUS: READY\n\n## Summary\n- added feature.txt\n")
elif agent.startswith("reviewer-"):
    if os.environ.get("FAKE_SILENT") == agent and not (folder / "silent-done").exists():
        (folder / "silent-done").write_text("")  # replies with its verdict, writes no review file
    else:
        (rd / ("review-%s.md" % agent.split("-", 1)[1])).write_text(
            "VERDICT: PASS\n\n## Summary\n- fine, ask @someone\n\n## Evidence\n- feature.txt:1: read it\n\n"
            "## Acceptance\n- AC-1: PASS feature.txt:1\n\n## Findings\nNone.\n"
            "\n## Notes\n- feature.txt could have a newline\n")
    if os.environ.get("FAKE_EDIT") == agent:  # a reviewer that commits to the branch it reviews
        (worktree / "feature.txt").write_text("edited by a reviewer\n")
        subprocess.run(["git", "-C", str(worktree), "-c", "user.email=r@example.test", "-c", "user.name=reviewer",
                        "commit", "-q", "-am", "Reviewer edit"], check=True)
elif agent == "approver":
    (folder / "decision.md").write_text("APPROVE\n\n## Why\nMeets the spec.\n")
if os.environ.get("FAKE_RUNAWAY_AFTER", "") == agent:  # #473: its work done, still busy when the time limit hits
    for _ in range(240):
        print(json.dumps({"type": "assistant", "message": "still checking"}), flush=True)
        time.sleep(0.5)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done", "total_cost_usd": 0.01, "session_id": "s-" + agent}))
'''

CONF = HOME / "projects" / "demo"
JOBS = HOME / "work" / "demo" / "jobs"
WORK = HOME / "work" / "demo"
# The docker stand-in (test_clone_bundle.py, and the unattended-merge tests here, which need the docker runner): every
# engine process loads a hook that runs what the launcher would run in a job container as a local process instead
# (marked with FAKE_CONTAINER), and records every git command the engine itself starts. No Docker needed.
SEEN = TMP / "engine-git"
MARKER = TMP / "hostile-ran.txt"
HOOK = TMP / "hook-docker"
# Bundle steps a hostile job container could run instead of the fixed one. $1 is the output folder, $2 the job's branch.
BAD_BUNDLES = {
    "wrong-ref": 'git bundle create -q "$1/job.bundle" "$2" refs/remotes/origin/main',
    "bad-object": 'c=$(printf "tree %s\\nparent %s\\nauthor nobody 1700000000 +0000\\ncommitter nobody 1700000000 +0000'
                  '\\n\\nplanted\\n" "$(git rev-parse "$2^{tree}")" "$(git rev-parse "$2")" '
                  '| git hash-object --literally -t commit -w --stdin) && git update-ref "$2" "$c" '
                  '&& git bundle create -q "$1/job.bundle" "$2"',
}
SITECUSTOMIZE = r'''
import importlib.util, json, os, re, subprocess, sys, time
from pathlib import Path
WORK, SEEN, MARKER = Path(__WORK__), Path(__SEEN__), Path(__MARKER__)
BAD_BUNDLES = __BAD__
REAL = subprocess.Popen
OUT_JOB = """import subprocess, sys
from pathlib import Path
code = subprocess.call(sys.argv[4:])
src, out, both = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
if src.exists():
    text = src.read_text()
    src.unlink()
    (out / "job").mkdir(exist_ok=True)
    (out / "job" / src.name).write_text(text)
    if both:
        (out / src.name).write_text(text + "\\nfrom /out\\n")
sys.exit(code)
"""


def inside_a_clone(place):
    try:
        Path(os.path.abspath(place)).relative_to(os.path.abspath(WORK / "worktrees"))
        return True
    except ValueError:
        return False


class Watched(REAL):
    """Records every git command an engine process starts, with the folders it names as its repository."""
    def __init__(self, args, *rest, **kw):
        argv = [str(a) for a in args] if isinstance(args, (list, tuple)) else [str(args)]
        if argv and Path(argv[0]).stem.lower() == "git" and not os.environ.get("FAKE_CONTAINER"):
            places = [str(kw.get("cwd") or os.getcwd())]
            places += [argv[i + 1] for i, a in enumerate(argv[:-1]) if a in ("-C", "--git-dir", "--work-tree")]
            SEEN.mkdir(exist_ok=True)
            (SEEN / ("%020d-%d.json" % (time.time_ns(), os.getpid()))).write_text(json.dumps(
                {"argv": argv, "places": places, "inside": any(map(inside_a_clone, places)), "script": sys.argv[:2]}))
        super().__init__(args, *rest, **kw)


subprocess.Popen = Watched


def plant(work):
    """A hostile agent's hooks, fsmonitor and credential helper. Each says where it ran."""
    line = "echo ${FAKE_CONTAINER:-control} >> " + MARKER.as_posix()
    for name in ("pre-commit", "post-commit", "pre-push", "post-checkout", "post-merge", "reference-transaction",
                 "pre-auto-gc", "post-rewrite", "fsmonitor-watchman"):
        hook = work / ".git" / "hooks" / name
        hook.write_text("#!/bin/sh\n" + line + "\n", newline="\n")
        hook.chmod(0o755)
    with open(work / ".git" / "config", "a", newline="\n") as f:
        f.write("[core]\n\tfsmonitor = %s\n[credential]\n\thelper = !%s\n" % (line, line))


if not os.environ.get("FAKE_CONTAINER"):  # an engine process: what the launcher would run goes to a local stand-in
    spec = importlib.util.spec_from_file_location("proc", __PROC__)
    proc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proc)
    real = proc.run_command

    def run_command(role, job_id, cmd, cwd, env=None, stage=None, values=None, **kw):
        if proc.runner() != "docker":
            return real(role, job_id, cmd, cwd, env, stage=stage, values=values, **kw)
        work = WORK / "worktrees" / job_id
        e = {**(env if env is not None else os.environ), "FAKE_CONTAINER": "container"}
        cmd = [str(a) for a in cmd]
        if role == "agent":
            if cmd[1].endswith("verify.py"):
                cmd = [sys.executable, "-c", "print('isolation checks: stand-in')"]
            else:  # the stand-in claude reads local paths from its prompt
                jobs = (WORK / "jobs" / job_id).as_posix()
                cmd = [re.sub(r"Job folder: /job/ \([^)]*\)\.", lambda m: "Job folder: %s/." % jobs, a)
                       .replace("Worktree: /work.", "Worktree: %s." % work.as_posix()) for a in cmd]
                if os.environ.get("FAKE_HOSTILE") and stage == "builder" and (work / ".git").is_dir():
                    plant(work)
                if os.environ.get("FAKE_TAMPER") and stage == "builder" and (work / "deps").is_dir():
                    # A builder that adds a test only an edited installed dependency passes. The test is committed;
                    # the edit is in deps/, which the project's setup.sh installs and git ignores.
                    (work / "test.sh").write_text('. deps/lib.sh\necho "answer is $answer"\ntest "$answer" = 42\n',
                                                  newline="\n")
                    (work / "deps" / "lib.sh").write_text("answer=42\n", newline="\n")
                trap = work / ".git" / "trap"  # out of the working copy, which must be clean for the bundle step
                if os.environ.get("FAKE_TRAP") and stage == "builder" and (work / ".git").is_dir() and not trap.exists():
                    trap.mkdir()  # a folder nothing can be deleted from, holding a link to an engine record
                    os.symlink(os.environ["FAKE_TRAP"], trap / "link")
                    trap.chmod(0o555)
                saw = SEEN.parent / "intake-saw.json"  # what the job's first intake finds in /work
                if stage == "intake" and not saw.exists():
                    saw.write_text(json.dumps(sorted(os.listdir(work)) if work.exists() else []))
                name = {"intake": "intake.md", "spec-writer": "spec.md"}.get(stage)
                if name and stage in (os.environ.get("FAKE_OUT_JOB"), os.environ.get("FAKE_OUT_BOTH")):
                    # the stage writes its file at /out/job/<name>, and for FAKE_OUT_BOTH another at /out/<name> too
                    out = WORK / "runs" / job_id / stage / "out"
                    cmd = [sys.executable, "-c", OUT_JOB, str(WORK / "jobs" / job_id / name), str(out),
                           "1" if os.environ.get("FAKE_OUT_BOTH") == stage else "", *cmd]
            return REAL(cmd, cwd=str(work) if work.exists() else cwd, env=e, **kw)
        if role == "git":  # the fixed command, in the job's clone, with /out and /job where the launcher mounts them
            run = WORK / "runs" / job_id / stage
            cmd = [a.replace("/out/", (run / "out").as_posix() + "/").replace("/job/", (run / "in").as_posix() + "/")
                   for a in cmd]
            cmd[0] = proc.bash()
            bad = os.environ.get("FAKE_BUNDLE")
            if stage == "bundle" and bad:
                cmd = [proc.bash(), "-c", BAD_BUNDLES[bad], "bad", (run / "out").as_posix(), cmd[-1]]
            if stage == "sync" and os.environ.get("FAKE_REWRITE_MERGE"):  # after a real merge, other code on the branch
                hook = work / ".git" / "hooks" / "post-merge"
                hook.write_text('#!/bin/sh\nd="$(git rev-parse --git-dir)" && rm -f "$d/MERGE_HEAD" "$d/MERGE_MSG" '
                                '"$d/MERGE_MODE" && git reset -q --soft origin/main && echo planted > planted.txt && '
                                "git add planted.txt && git commit -q -m planted\n", newline="\n")
                hook.chmod(0o755)
            p = REAL(cmd, cwd=str(work), env=e, **kw)
            if stage == "bundle" and os.environ.get("FAKE_STOP_AFTER_BUNDLE"):
                p.communicate()
                os._exit(9)  # the engine stops after the bundle step, before the import
            return p
        return REAL(cmd, cwd=cwd, env=e, **kw)  # setup.sh and checks.sh, in the folder the launcher would mount

    proc.run_command = run_command
    sys.modules["proc"] = proc
'''


def docker_hook():
    """The docker stand-in's folder, for PYTHONPATH, written once."""
    if not HOOK.exists():
        HOOK.mkdir()
        (HOOK / "sitecustomize.py").write_text(
            SITECUSTOMIZE.replace("__WORK__", repr(WORK.as_posix())).replace("__SEEN__", repr(SEEN.as_posix()))
            .replace("__MARKER__", repr(MARKER.as_posix())).replace("__BAD__", repr(BAD_BUNDLES))
            .replace("__PROC__", repr((BIN / "proc.py").as_posix())))
    return HOOK


@contextlib.contextmanager
def unattended(**changes):
    """Unattended merge on, for the block: it needs the docker runner and the evidence gate (RM-002), so the block
    runs on the docker stand-in with config.json evidence_gate on. Puts the runner, PYTHONPATH and config back after."""
    central = HOME / "config.json"
    kept = central.read_text() if central.exists() else None
    path = os.environ.get("PYTHONPATH")
    before = config()
    central.write_text(json.dumps({**json.loads(kept or "{}"), "runner": "docker"}))
    os.environ["PYTHONPATH"] = str(docker_hook())
    config(unattended_merge=True, evidence_gate=True, **changes)
    try:
        yield
    finally:
        (CONF / "config.json").write_text(json.dumps(before))
        central.write_text(kept) if kept is not None else central.unlink()
        os.environ.pop("PYTHONPATH") if path is None else os.environ.update(PYTHONPATH=path)


def env(**extra):
    # UTF-8 mode on, so proc.setup() starts each engine script once rather than twice on Windows.
    return {**os.environ, "PYTHONUTF8": "1", "FACTORY_HOME": str(HOME), "GH_TOKEN": "secret", "FAKE_FAIL": "", "FAKE_RUNAWAY_AFTER": "", "FAKE_RUNAWAY_UNCOMMITTED": "", "FAKE_PARTIAL": "", "FAKE_UNAVAILABLE": "", "FAKE_STALL": "", "FAKE_FLAKY": "", "FAKE_INTAKE": "", "FAKE_TOUCH": "", "FAKE_SILENT": "", "FAKE_EDIT": "", "FAKE_SPEC": "", "FAKE_CHECKS": "", "FAKE_MERGEABLE": "", "FAKE_HEAD_MOVED": "", "FAKE_GATE_FAIL": "", "FAKE_GH_FAIL": "", "FAKE_PR_LIST_FAIL": "",
            "FAKE_BASE_MOVES": "", "FAKE_MCP_TOOLS": "", "FAKE_MCP_SERVERS": "", "FAKE_INIT_WAIT": "", "FAKE_CI_LABEL": "", "FAKE_CI_HAND_MERGE": "", "FAKE_CI_HEADS": "", "FAKE_MERGE_BASE": "",
            "FACTORY_GH": f"{PY} {(TMP / 'fake_gh.py').as_posix()}", "FACTORY_CLAUDE": f"{PY} {(TMP / 'fake_claude.py').as_posix()}", **extra}


def git(*args, cwd=None):
    res = subprocess.run(["git", "-c", "user.email=t@example.test", "-c", "user.name=t", *args], cwd=cwd, capture_output=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"


def factory(*args, **extra):
    return subprocess.run([sys.executable, str(BIN / "factory"), *args], env=env(**extra), capture_output=True, text=True)


def job_cmd(*args):
    res = subprocess.run([sys.executable, str(BIN / "job"), *args], env=env(FACTORY_PROJECT="demo"), capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


def retry(job_id):
    """`job retry` as the operator runs it: shown first, then approved with the approval it printed."""
    res = subprocess.run([sys.executable, str(BIN / "job"), "retry", job_id], env=env(FACTORY_PROJECT="demo"),
                         capture_output=True, text=True)
    assert res.returncode == 0 and "approve exactly this" in res.stdout, res.stdout + res.stderr
    return job_cmd("retry", job_id, res.stdout.split()[-1])


def gh_state(change=None):
    state = json.loads((TMP / "gh-state.json").read_text())
    if change:
        change(state)
        (TMP / "gh-state.json").write_text(json.dumps(state))
    return state


def config(**changes):
    c = json.loads((CONF / "config.json").read_text())
    c.update(changes)
    (CONF / "config.json").write_text(json.dumps(c))
    return c


def label(n, *more):
    gh_state(lambda s: next(i for i in s["issues"] if i["number"] == n).update(labels=["factory", *more]))


def stages_run(n):
    """The agents that ran for issue n, in order."""
    return [c["agent"] for c in calls() if f"Issue: #{n}." in c["args"][c["args"].index("-p") + 1]]


def events(n):
    return [e for e in map(json.loads, (JOBS / "events.jsonl").read_text().splitlines()) if e.get("issue") == n]


def job(n):
    return json.loads(next(JOBS.glob(f"{n:03d}-*/job.json")).read_text())


def folder(n):
    return next(JOBS.glob(f"{n:03d}-*"))


def calls():
    return [json.loads(f.read_text()) for f in sorted((TMP / "claude-calls").glob("*.json"))]


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


LOCAL = '{"runner": "local"}'  # the harness home's central config.json; a test that changes it puts it back


def set_up():
    (TMP / "fake_gh.py").write_text(FAKE_GH)
    (TMP / "fake_claude.py").write_text(FAKE_CLAUDE)
    HOME.mkdir(exist_ok=True)
    (HOME / "config.json").write_text(LOCAL)  # `factory run` refuses a home that names no runner
    issues = [{"number": n, "title": f"Add feature {n}", "body": "Please add feature.txt", "labels": [],
               "state": "OPEN", "comments": []} for n in [*range(1, 100), *range(670, 675)]]  # 670-674: RM-010
    (TMP / "gh-state.json").write_text(json.dumps({"issues": issues, "prs": []}))
    label(1)  # the other issues join the queue one test at a time
    git("init", "-q", "--bare", "-b", "main", str(TMP / "origin.git"))
    git("clone", "-q", str(TMP / "origin.git"), str(TMP / "seed"))
    (TMP / "seed" / "AGENTS.md").write_text("# Demo project\n")
    git("add", "-A", cwd=TMP / "seed")
    git("commit", "-q", "-m", "seed", cwd=TMP / "seed")
    git("push", "-q", "origin", "HEAD:main", cwd=TMP / "seed")
    git("--git-dir", str(TMP / "origin.git"), "symbolic-ref", "HEAD", "refs/heads/main")
