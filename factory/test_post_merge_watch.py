"""Post-merge watch (RM-062, slice 1): `job watch` reads the base's CI on the merge commit of each job the factory
merged. Red opens a revert PR labelled human-merge, never merged, and logs a `post-merge-red` row; green ends the
watch; no CI or unfinished CI waits for a later run. A stand-in for `gh`, a real git origin.

Run from anywhere: python factory/test_post_merge_watch.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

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


def git(cwd, *args):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def watch(tmp, runs):
    """Run `job watch` with these check runs on the merge commit. (stdout, the stand-in's state, job.json)."""
    state = json.loads((tmp / "state.json").read_text())
    (tmp / "state.json").write_text(json.dumps({**state, "runs": runs}))
    env = dict(os.environ, FACTORY_HOME=str(tmp / "home"), FACTORY_PROJECT="demo", FAKE_STATE=str(tmp / "state.json"),
               FACTORY_GH=f'"{sys.executable}" "{tmp / "gh.py"}"', GIT_AUTHOR_NAME="t", GIT_COMMITTER_NAME="t",
               GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run([sys.executable, str(BIN / "job"), "watch"], capture_output=True, text=True, env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    job = tmp / "home" / "work" / "demo" / "jobs" / "001-demo" / "job.json"
    return res.stdout, json.loads((tmp / "state.json").read_text()), json.loads(job.read_text())


def setup(tmp):
    """Base `main` holds the merge commit of PR #7 (it adds b.txt), and a merged job waits for its CI."""
    conf, work, origin = tmp / "home" / "projects" / "demo", tmp / "home" / "work" / "demo", tmp / "origin.git"
    conf.mkdir(parents=True)
    shutil.copy(BIN.parent / "config.json", conf / "config.json")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(work / "repo")], check=True, stdout=subprocess.PIPE)
    for name in ("a.txt", "b.txt"):
        (work / "repo" / name).write_text(name)
        git(work / "repo", "-c", "user.name=t", "-c", "user.email=t@example.test", "add", name)
        git(work / "repo", "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "-m", name)
    git(work / "repo", "push", "-q", "origin", "HEAD:main")
    (work / "jobs" / "001-demo").mkdir(parents=True)
    (work / "jobs" / "001-demo" / "job.json").write_text(json.dumps(
        {"id": "001-demo", "issue": 5, "title": "demo", "stage": "merged", "round": 1, "pr": 7, "watch": "pending"}))
    (tmp / "gh.py").write_text(FAKE_GH)
    sha = git(work / "repo", "rev-parse", "HEAD")
    (tmp / "state.json").write_text(json.dumps({"sha": sha, "runs": [], "calls": []}))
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


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
