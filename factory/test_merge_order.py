"""RM-009 (#370): merges follow pr.rules order, and `job merge` asks GitHub for the PR's base and mergeability before
each sync. factory/bin/policy writes jobs/policy-order.json, `job queue` puts merging jobs first in that order, and a
re-targeted or CONFLICTING PR goes to needs-human before any gate runs.

Real git (a bare origin, the engine's clone, a job worktree), the real policy, job and gate; gh is a stand-in.
Run from anywhere: python factory/test_merge_order.py
Needs no network or model.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-merge-order-test-"))
HOME = TMP / "home"
CONF = HOME / "projects" / "demo"
WORK = HOME / "work" / "demo"
JOBS = WORK / "jobs"
STATE = TMP / "gh.json"
STUB = TMP / "gh_stub.py"
MARKER = TMP / "gate-ran"

STUB.write_text('''import json, sys
path = sys.argv[1]
s = json.load(open(path))
a = sys.argv[2:]
out = lambda x: print(json.dumps(x))
if a[:2] == ["api", "user"]:
    print("operator")
elif a[0] == "api":  # the base's checks: green
    out({"check_runs": [], "statuses": []})
elif a[:2] == ["pr", "list"]:
    out(s.get("prs", []))
elif a[:2] == ["issue", "list"]:
    out(s.get("issues", []))
elif a[:2] == ["issue", "view"]:
    out({"labels": [], "comments": []})
elif a[:2] == ["pr", "view"]:
    p = s["views"][a[2]]
    s.setdefault("asked", []).append(a[4])
    seq = p["mergeable"]  # each ask for mergeable takes the next value; the last one stays
    mergeable = seq.pop(0) if len(seq) > 1 and "mergeable" in a[4] else seq[0]
    json.dump(s, open(path, "w"))
    out({"state": "OPEN", "isDraft": False, "comments": [], "baseRefName": p["base"], "mergeable": mergeable,
         "headRefOid": "a" * 40})
else:  # comments, labels, edits: done
    print("")
''')


def git(cwd, *args):
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def setup_home(rules):
    config = json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8"))
    config.update(base_branch="main", pr={"rules": rules}, unattended_merge=True, concurrency=9)
    CONF.mkdir(parents=True, exist_ok=True)
    (CONF / "config.json").write_text(json.dumps(config))
    (WORK / "repo").mkdir(parents=True, exist_ok=True)  # gh runs in the engine's clone
    (CONF / "checks.sh").write_text(f'#!/usr/bin/env bash\necho ran >> "{MARKER.as_posix()}"\nexit 1\n')
    JOBS.mkdir(parents=True, exist_ok=True)


def setup_git():
    origin, repo = TMP / "origin.git", WORK / "repo"
    repo.rmdir()  # setup_home's empty folder: the engine's clone goes there
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(repo)], check=True, stdout=subprocess.PIPE)
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        git(repo, "config", k, v)
    git(repo, "checkout", "-qb", "main")
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "push", "-q", "origin", "main")
    return origin


def make_worktree(origin, job_id):
    wt = WORK / "worktrees" / job_id
    subprocess.run(["git", "clone", "-q", str(origin), str(wt)], check=True, stdout=subprocess.PIPE)
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("commit.gpgsign", "false")):
        git(wt, "config", k, v)
    git(wt, "checkout", "-qb", f"factory/{job_id}")
    (wt / "feature.py").write_text("y = 2\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "the change")
    return wt, git(wt, "rev-parse", "HEAD")


def make_job(job_id, issue, pr, stage="merging", worktree=None, reviewed=None):
    d = JOBS / job_id
    (d / "round-1").mkdir(parents=True, exist_ok=True)
    (d / "round-1" / "checks.md").write_text(f"GATE: PASS\nCOMMIT: {reviewed or 'a' * 40}\n")
    (d / "round-1" / "review-code.md").write_text(
        f"VERDICT: PASS\nCOMMIT: {reviewed or 'a' * 40}\n\n## Evidence\n- app.py:1: ok\n\n## Acceptance\n- AC-1: PASS\n")
    (d / "spec.md").write_text("## Acceptance criteria\n1. AC-1: works\n")
    (d / "decision.md").write_text("APPROVE\n\n## Why\nok\n")
    (d / "job.json").write_text(json.dumps({
        "id": job_id, "issue": issue, "title": "t", "stage": stage, "round": 1, "round_limit": 3, "pr": pr,
        "branch": f"factory/{job_id}", "worktree": str(worktree or WORK / "worktrees" / job_id), "intake": None,
        "gate": "PASS", "risk": "low", "agents": {"reviewers": {"code": "haiku"}}, "reviews": {"code": "PASS"},
        "always_stop": [], "reviewed_head": reviewed or "a" * 40}))


def gh_state(**fields):
    s = json.loads(STATE.read_text()) if STATE.exists() else {}
    s.update(fields)
    STATE.write_text(json.dumps(s))


def run(script, *args):
    gh = f'"{Path(sys.executable).as_posix()}" "{STUB.as_posix()}" "{STATE.as_posix()}"'
    env = {**os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "demo", "FACTORY_GH": gh,
           "CLAUDE_CONFIG_DIR": str(TMP / "claude")}
    return subprocess.run([sys.executable, str(BIN / script), *args], capture_output=True, text=True, env=env)


def fresh():
    def writable(func, path, _):  # Windows: git's object files are read-only
        os.chmod(path, 0o700)
        func(path)
    for d in (HOME, TMP / "origin.git"):
        if d.exists():
            shutil.rmtree(d, onerror=writable)
    STATE.unlink(missing_ok=True)
    MARKER.unlink(missing_ok=True)


def pr(n, branch, draft=False):
    return {"number": n, "headRefName": branch, "headRefOid": "a" * 40, "isDraft": draft, "isCrossRepository": False,
            "labels": [], "author": {"login": "operator"}, "statusCheckRollup": [], "mergeStateStatus": "CLEAN"}


RULES = [{"if": {"factory": True}, "then": "label", "label": "factory-pr", "why": "a job's PR"},
         {"if": {"draft": True}, "then": "label", "label": "draft", "why": "a draft"}]


def test_policy_writes_the_first_matched_rule_per_open_pr():
    fresh()
    setup_home(RULES)
    make_job("j1", 1, 10)
    (JOBS / "policy-order.json").write_text(json.dumps({"99": 1}))  # a PR closed since: dropped
    gh_state(prs=[pr(10, "factory/j1"), pr(20, "feature/x", draft=True), pr(30, "feature/y")])
    res = run("policy")
    assert res.returncode == 0, res.stdout + res.stderr
    assert json.loads((JOBS / "policy-order.json").read_text()) == {"10": 1, "20": 2, "30": None}
    assert not (JOBS / "policy-order.tmp").exists()  # written through tmp + replace


def queue_order():
    res = run("job", "queue")
    assert res.returncode == 0, res.stdout + res.stderr
    return [int(line.split("\t")[1]) for line in res.stdout.splitlines() if line.startswith("resume")]


def test_queue_puts_merging_jobs_first_in_rule_order():
    fresh()
    setup_home(RULES)
    make_job("j3", 3, 30, stage="build")  # running, not merging
    make_job("j4", 4, 40)  # merging, its PR matched no rule
    make_job("j5", 5, 50)  # merging, rule 2
    make_job("j6", 6, 60)  # merging, not listed
    make_job("j7", 7, 70)  # merging, rule 1
    gh_state(issues=[{"number": n, "title": f"issue {n}"} for n in (3, 4, 5, 6, 7)],
             views={str(n): {"base": "main", "mergeable": ["MERGEABLE"]} for n in (30, 40, 50, 60, 70)})
    assert queue_order() == [3, 4, 5, 6, 7]  # no policy-order.json: today's order
    (JOBS / "policy-order.json").write_text("{not json")
    assert queue_order() == [3, 4, 5, 6, 7]  # unreadable: today's order
    (JOBS / "policy-order.json").write_text(json.dumps({"40": None, "50": 2, "70": 1, "30": 1}))
    assert queue_order() == [7, 5, 4, 6, 3]  # rule 1 ahead of the lower-numbered issue on rule 2


def merge_case(base, mergeable):
    fresh()
    setup_home(RULES)
    origin = setup_git()
    wt, head = make_worktree(origin, "j1")
    make_job("j1", 1, 10, worktree=wt, reviewed=head)
    gh_state(views={"10": {"base": base, "mergeable": mergeable}})
    res = run("job", "merge", "j1")
    saved = json.loads((JOBS / "j1" / "job.json").read_text())
    decision = (JOBS / "j1" / "decision.md").read_text()
    return res, saved, decision, json.loads(STATE.read_text()).get("asked", [])


def test_retargeted_pr_goes_to_needs_human_without_a_gate_run():
    res, saved, decision, asked = merge_case("release", ["MERGEABLE"])
    assert saved["stage"] == "needs-human", res.stdout + res.stderr
    assert "release" in decision and "main" in decision and decision.startswith("ESCALATE"), decision
    assert not MARKER.exists(), "the gate ran"
    assert asked.count("state,baseRefName,mergeable,headRefOid") == 1, asked


def test_retargeted_conflicting_pr_starts_no_merge_main_round():
    merge_case("release", ["MERGEABLE"])
    gh_state(views={"10": {"base": "release", "mergeable": ["CONFLICTING"]}})
    res = run("job", "merge-main", "j1")
    saved = json.loads((JOBS / "j1" / "job.json").read_text())
    assert res.stdout.strip() == "j1: nothing" and saved["stage"] == "needs-human", res.stdout + res.stderr
    assert not list((JOBS / "j1").glob("feedback-*.md")), "a builder round was started against another base"


def test_conflicting_pr_goes_to_needs_human_without_a_gate_run():
    res, saved, decision, asked = merge_case("main", ["CONFLICTING"])
    assert saved["stage"] == "needs-human", res.stdout + res.stderr
    assert "The branch conflicts with main" in decision, decision
    assert not MARKER.exists(), "the gate ran"


def test_unknown_then_mergeable_goes_ahead():
    res, saved, decision, asked = merge_case("main", ["UNKNOWN", "MERGEABLE"])
    assert asked.count("state,baseRefName,mergeable,headRefOid") == 2, asked  # asked again while UNKNOWN
    assert MARKER.exists(), res.stdout + res.stderr  # it synced and the merge gate ran
    assert saved["stage"] == "needs-human" and "The gate failed after syncing" in decision, decision  # checks.sh exits 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
