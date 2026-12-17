"""Post-merge watch (RM-062, slice 1): `job watch` reads the base's CI on the merge commit of each job the factory
merged. Red opens a revert PR labelled human-merge, never merged, and logs a `post-merge-red` row; green ends the
watch; no CI or unfinished CI waits for a later run. Slice 2: with config.json deploy.health_url set, green CI runs
the health probe once, and an unhealthy deploy takes the red path. Stand-ins for `gh` and the probe, a real git origin.

Run from anywhere: python factory/test_post_merge_watch.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from testgit import run_git  # noqa: E402

BIN = Path(__file__).resolve().parent / "bin"
FAKE_GH = r'''
import json, os, sys
from pathlib import Path
a, state = sys.argv[1:], Path(os.environ["FAKE_STATE"])
s = json.loads(state.read_text())
s["calls"].append(a)
if a[:2] == ["pr", "view"]:
    print(json.dumps({"mergeCommit": {"oid": s["sha"]}}))
elif a[0] == "api" and "/check-runs" in a[1]:
    print(json.dumps({"check_runs": s["runs"] if s["sha"] in a[1] else []}))
elif a[0] == "api" and a[1].endswith("/status"):
    print(json.dumps({"statuses": []}))
elif a[:2] == ["pr", "create"]:
    s["created"] = a
    print("https://example.test/your-org/project-alpha/pull/9")
else:
    sys.exit("fake gh: unhandled " + " ".join(a))
state.write_text(json.dumps(s))
'''
FAKE_HEALTH = r'''
import json, os, sys, time
from pathlib import Path
state = Path(os.environ["FAKE_STATE"])
s = json.loads(state.read_text())
s.setdefault("probes", []).append(sys.argv[1:])
state.write_text(json.dumps(s))
if s.get("hang"):  # a server that drips bytes: the probe never returns on its own
    time.sleep(60)
if s.get("land"):  # a newer merge lands on the base while the probe runs (cwd is the factory's checkout)
    import subprocess
    git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout.strip()
    git("push", "-q", "origin", git("commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "newer") + ":refs/heads/main")
print(json.dumps({"healthy": s["healthy"], "checks": [], "reason": "ok" if s["healthy"] else "status 503, expected 200"}))
sys.exit(0 if s["healthy"] else 1)
'''


def git(cwd, *args):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def watch(tmp, runs, **extra):
    """Run `job watch` with these check runs on the merge commit. (stdout, the stand-in's state, job.json)."""
    state = json.loads((tmp / "state.json").read_text())
    (tmp / "state.json").write_text(json.dumps({**state, "runs": runs}))
    env = dict(os.environ, FACTORY_HOME=str(tmp / "home"), FACTORY_PROJECT="demo", FAKE_STATE=str(tmp / "state.json"),
               FACTORY_GH=f'"{sys.executable}" "{tmp / "gh.py"}"',
               FACTORY_HEALTH=f'"{sys.executable}" "{tmp / "health.py"}"', GIT_AUTHOR_NAME="t", GIT_COMMITTER_NAME="t",
               GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_EMAIL="t@example.test", **extra)
    res = subprocess.run([sys.executable, str(BIN / "job"), "watch"], capture_output=True, text=True, env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    job = tmp / "home" / "work" / "demo" / "jobs" / "001-demo" / "job.json"
    return res.stdout, json.loads((tmp / "state.json").read_text()), json.loads(job.read_text())


def setup(tmp, deploy=None):
    """Base `main` holds the merge commit of PR #7 (it adds b.txt), and a merged job waits for its CI."""
    conf, work, origin = tmp / "home" / "projects" / "demo", tmp / "home" / "work" / "demo", tmp / "origin.git"
    conf.mkdir(parents=True)
    config = json.loads((BIN.parent / "config.json").read_text())
    (conf / "config.json").write_text(json.dumps({**config, **({"deploy": deploy} if deploy else {})}))
    run_git(["git", "init", "-q", "--bare", "-b", "main", str(origin)])
    run_git(["git", "clone", "-q", str(origin), str(work / "repo")])
    for name in ("a.txt", "b.txt"):
        (work / "repo" / name).write_text(name)
        git(work / "repo", "-c", "user.name=t", "-c", "user.email=t@example.test", "add", name)
        git(work / "repo", "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "-m", name)
    git(work / "repo", "push", "-q", "origin", "HEAD:main")
    (work / "jobs" / "001-demo").mkdir(parents=True)
    (work / "jobs" / "001-demo" / "job.json").write_text(json.dumps(
        {"id": "001-demo", "issue": 5, "title": "demo", "stage": "merged", "round": 1, "pr": 7, "watch": "pending"}))
    (tmp / "gh.py").write_text(FAKE_GH)
    (tmp / "health.py").write_text(FAKE_HEALTH)
    sha = git(work / "repo", "rev-parse", "HEAD")
    (tmp / "state.json").write_text(json.dumps({"sha": sha, "runs": [], "calls": [], "healthy": False}))
    return sha, origin, work / "jobs" / "events.jsonl"


def test_red_merge_commit_opens_a_revert_pr_and_logs_it():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        sha, origin, events = setup(tmp)
        out, s, j = watch(tmp, [{"name": "tests", "status": "in_progress", "conclusion": None}])
        assert out == "" and "created" not in s and j["watch"] == "pending", "unfinished CI waits"
        out, s, j = watch(tmp, [{"name": "tests", "status": "completed", "conclusion": "failure"}])
        assert "revert PR https://example.test/your-org/project-alpha/pull/9 waits for the operator" in out, out
        assert s["created"][s["created"].index("--label") + 1] == "human-merge"
        assert not any(c[:2] == ["pr", "merge"] for c in s["calls"]), "the factory never merges the revert"
        assert git(origin, "ls-tree", "--name-only", "factory/revert-001-demo") == "a.txt", "b.txt is reverted"
        assert j["watch"] == "red" and j["revert_pr"].endswith("/pull/9"), j
        rows = [json.loads(line) for line in events.read_text().splitlines()]
        assert [(r["type"], r["merge_sha"], r["red"]) for r in rows] == [("post-merge-red", sha, ["tests"])], rows
        out, again, _ = watch(tmp, [])
        assert out == "" and again["calls"] == s["calls"], "a finished watch is not read again"


def test_green_ends_the_watch_and_no_ci_waits():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        _, _, events = setup(tmp)
        out, _, j = watch(tmp, [])
        assert out == "" and j["watch"] == "pending", "no CI is not green"
        out, _, j = watch(tmp, [{"name": "tests", "status": "completed", "conclusion": "cancelled"}])
        assert out == "" and j["watch"] == "pending", "cancelled CI never tested the commit, so it is not green"
        out, s, j = watch(tmp, [{"name": "tests", "status": "completed", "conclusion": "success"}])
        assert out == "" and "created" not in s and j["watch"] == "green" and not events.exists()
        assert "probes" not in s, "without deploy.health_url no probe runs, as before"


GREEN = [{"name": "tests", "status": "completed", "conclusion": "success"}]
URL = "https://staging.example.test/health"


def test_unhealthy_deploy_after_green_ci_opens_a_revert_pr_once():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        sha, origin, events = setup(tmp, {"health_url": URL})
        out, s, j = watch(tmp, [{"name": "tests", "status": "in_progress", "conclusion": None}])
        assert out == "" and "probes" not in s, "no probe before base CI is green"
        out, s, j = watch(tmp, GREEN)
        assert s["probes"] == [[URL]], s.get("probes")
        assert "revert PR https://example.test/your-org/project-alpha/pull/9 waits for the operator" in out, out
        assert s["created"][s["created"].index("--label") + 1] == "human-merge"
        assert not any(c[:2] == ["pr", "merge"] for c in s["calls"]), "the factory never merges the revert"
        assert git(origin, "ls-tree", "--name-only", "factory/revert-001-demo") == "a.txt", "b.txt is reverted"
        assert j["watch"] == "red", j
        rows = [json.loads(line) for line in events.read_text().splitlines()]
        assert [(r["type"], r["merge_sha"], r["red"]) for r in rows] == [
            ("post-merge-red", sha, ["deploy health: status 503, expected 200"])], rows
        out, again, _ = watch(tmp, GREEN)
        assert out == "" and again["probes"] == s["probes"] and again["calls"] == s["calls"], "once per merge commit"


def test_healthy_deploy_after_green_ci_ends_the_watch_green():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        _, _, events = setup(tmp, {"health_url": URL})
        state = json.loads((tmp / "state.json").read_text())
        (tmp / "state.json").write_text(json.dumps({**state, "healthy": True}))
        out, s, j = watch(tmp, GREEN)
        assert out == "" and s["probes"] == [[URL]] and "created" not in s and j["watch"] == "green"
        assert not events.exists()


def test_a_probe_that_never_answers_is_unhealthy():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        sha, _, events = setup(tmp, {"health_url": URL})
        state = json.loads((tmp / "state.json").read_text())
        (tmp / "state.json").write_text(json.dumps({**state, "hang": True}))
        out, s, j = watch(tmp, GREEN, FACTORY_HEALTH_TIMEOUT="2")
        assert j["watch"] == "red" and "revert PR" in out, out
        rows = [json.loads(line) for line in events.read_text().splitlines()]
        assert [r["red"] for r in rows] == [["deploy health: no result within 2s"]], rows


def test_only_the_newest_merge_on_the_base_is_probed():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        _, origin, events = setup(tmp, {"health_url": URL})
        repo = tmp / "home" / "work" / "demo" / "repo"
        (repo / "c.txt").write_text("c")  # a later merge lands before this job's CI finishes
        git(repo, "-c", "user.name=t", "-c", "user.email=t@example.test", "add", "c.txt")
        git(repo, "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "-m", "c.txt")
        git(repo, "push", "-q", "origin", "HEAD:main")
        out, s, j = watch(tmp, GREEN)
        assert "probes" not in s and "created" not in s and j["watch"] == "green", (out, s.get("probes"))
        assert not events.exists(), "an unhealthy deploy is not blamed on an older merge"


def test_a_merge_that_lands_during_the_probe_takes_the_blame_off_this_one():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        sha, origin, events = setup(tmp, {"health_url": URL})
        state = json.loads((tmp / "state.json").read_text())
        (tmp / "state.json").write_text(json.dumps({**state, "land": True}))
        out, s, j = watch(tmp, GREEN)
        assert s["probes"] == [[URL]] and git(origin, "rev-parse", "main") != sha, "the tip moved during the probe"
        assert "created" not in s and j["watch"] == "green", (out, j)
        assert not events.exists(), "the unhealthy deploy may be the newer merge's: no revert of this one"


def test_the_deploy_block_is_validated():
    sys.path.insert(0, str(BIN))
    import proc
    assert proc.profile_problem({}) is None and proc.profile_problem({"deploy": {"health_url": URL}}) is None
    for bad in ("ftp://example.test/", "https://user:pw@example.test/", "https://", "", 7):
        assert (proc.profile_problem({"deploy": {"health_url": bad}}) or "").startswith("deploy.health_url: "), bad
    assert proc.profile_problem({"deploy": {"health": URL}}).startswith("deploy.health: unknown setting")


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
