"""#480 (RM-109): `job superseded`, run on each loop pass, ends a waiting job whose issue was closed elsewhere through
the reject path (archive first, one stage row, one issue comment), and keeps a job whose own PR is open.

Run from anywhere: python factory/test_superseded.py
Needs git. No network, token, gh or claude: local mode, a local bare origin and a gh stand-in that records its calls.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-superseded-"))
HOME = TMP / "home"  # override any real home: the tests must not read or write it
(HOME / "projects" / "p").mkdir(parents=True)
(HOME / "projects" / "p" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
WORK = HOME / "work" / "p"
REPO, JOBS, AREA = WORK / "repo", WORK / "jobs", WORK / "worktrees"
GH_CALLS, STATE = TMP / "gh-calls.jsonl", TMP / "gh-state.json"  # STATE: {"issues": {n: [state, [pr]]}, "prs": {n: state}, "branches": {b: [state]}}
STUB = TMP / "gh_stub.py"
STUB.write_text(f"""import json, sys
a = sys.argv[1:]
open({GH_CALLS.as_posix()!r}, "a").write(json.dumps(a) + chr(10))
s = json.load(open({STATE.as_posix()!r}))
if a[:2] == ["api", "user"]:
    print("tester")
elif a[:2] == ["issue", "view"] and a[-1].startswith("state"):
    state, prs = s["issues"].get(a[2], ["OPEN", []])
    print(json.dumps({{"state": state, "closedByPullRequestsReferences": [{{"number": n}} for n in prs]}}))
elif a[:2] == ["pr", "view"] and a[-1] == "state":
    print(json.dumps({{"state": s["prs"].get(a[2], "MERGED")}}))
elif a[:2] == ["pr", "list"]:
    print(json.dumps([{{"state": x}} for x in s["branches"].get(a[a.index("--head") + 1], [])]))
elif "view" in a:
    print(json.dumps({{"comments": []}}))
""")
STATE.write_text(json.dumps({"issues": {}, "prs": {}, "branches": {}}))
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="p",
                  FACTORY_GH=f"{shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(STUB.as_posix())}",
                  GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
                  GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test")


def git(cwd, *args):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


BARE = TMP / "origin.git"
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(BARE)], check=True)
subprocess.run(["git", "clone", "-q", str(BARE), str(REPO)], check=True, stdout=subprocess.PIPE)
(REPO / "README.md").write_text("init\n")
git(REPO, "add", "README.md")
git(REPO, "commit", "-q", "-m", "init")
git(REPO, "push", "-q", "origin", "HEAD:main")
git(REPO, "fetch", "-q", "origin")
JOBS.mkdir(parents=True)
AREA.mkdir(parents=True)


def make_job(job_id, issue, closed_by=None, pr=None, pr_state=None, unpushed=False, unrecorded=None):
    """A needs-human job on a pushed branch off origin/main; `closed_by` (a list of PRs) closes its issue."""
    wt, branch = AREA / job_id, f"factory/{job_id}"
    git(REPO, "worktree", "add", "-q", "-b", branch, str(wt), "origin/main")
    git(wt, "push", "-q", "origin", branch)
    if unpushed:  # a commit only the job's copy holds
        (wt / "work.txt").write_text("built\n")
        git(wt, "add", "work.txt")
        git(wt, "commit", "-q", "-m", "built")
    d = JOBS / job_id
    d.mkdir()
    rec = {"id": job_id, "issue": issue, "title": "t", "pr": pr, "pr_url": None, "branch": branch,
           "worktree": wt.as_posix(), "stage": "needs-human", "round": 1, "round_limit": 3, "agents": None,
           "intake": None, "reviews": {}, "gate": None}
    (d / "job.json").write_text(json.dumps(rec))
    (d / "usage.jsonl").write_text("")
    s = json.loads(STATE.read_text())
    s["issues"][str(issue)] = ["CLOSED", closed_by] if closed_by is not None else ["OPEN", []]
    if pr:
        s["prs"][str(pr)] = pr_state
    if unrecorded:  # PRs on the branch that job.json never recorded
        s["branches"][branch] = unrecorded
    STATE.write_text(json.dumps(s))
    return d, git(wt, "rev-parse", "HEAD")


def superseded():
    GH_CALLS.write_text("")
    res = subprocess.run([sys.executable, str(BIN / "job"), "superseded"], capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    return res


def calls(issue, kind=("issue", "comment")):
    return [c for c in (json.loads(x) for x in GH_CALLS.read_text().splitlines())
            if tuple(c[:2]) == kind and c[2] == str(issue)]


def rows(job_id):
    f = JOBS / "events.jsonl"
    return [r for r in (json.loads(x) for x in f.read_text().splitlines()) if r["job"] == job_id] if f.exists() else []


def record(d):
    return json.loads((d / "job.json").read_text())


def test_an_open_issue_is_untouched():
    d, _ = make_job("001-open", 50)
    superseded()
    assert record(d)["stage"] == "needs-human" and not rows(d.name) and not calls(50)
    assert not (d / "decision.md").exists() and not (d / "rejection.md").exists()


def test_a_closed_issue_with_no_pr_is_rejected_naming_the_closing_pr():
    d, _ = make_job("002-closed", 51, closed_by=[99])
    res = superseded()
    assert record(d)["stage"] == "rejected", res.stdout + res.stderr
    assert "rejected, issue #51 was closed by PR #99" in res.stdout, res.stdout
    assert "closed by PR #99" in (d / "rejection.md").read_text()
    assert "disposition" not in (d / "rejection.md").read_text()  # nothing was archived, so no disposition claimed
    assert [r["to"] for r in rows(d.name)] == ["rejected"], rows(d.name)  # nothing to save: no disposition row
    comments = calls(51)
    assert len(comments) == 1 and "closed by PR #99" in " ".join(comments[0]), comments
    superseded()  # a second pass changes nothing
    assert len(rows(d.name)) == 1 and not calls(51)


def test_a_closed_issue_with_an_open_pr_is_kept_with_a_note():
    d, _ = make_job("003-openpr", 52, closed_by=[], pr=7, pr_state="OPEN")
    for _ in range(2):
        superseded()
    assert record(d)["stage"] == "needs-human" and not rows(d.name) and not calls(52)
    note = (d / "decision.md").read_text()
    assert note.count("Issue #52 was closed (GitHub reports no closing PR)") == 1, note
    assert not calls(7, ("pr", "close"))


def test_unpushed_commits_are_archived_before_the_reject():
    d, head = make_job("004-unpushed", 53, closed_by=[98], unpushed=True)
    superseded()
    j = record(d)
    assert j["stage"] == "rejected" and j["disposition"] == {"kind": "archived", "sha": head, "by": "factory"}, j
    assert json.loads((d / "archive" / "manifest.json").read_text())["head_sha"] == head
    kinds = [r.get("type") or r["to"] for r in rows(d.name)]
    assert kinds == ["disposition", "rejected"], kinds
    comments = calls(53)
    assert len(comments) == 1 and f"archived at {head[:7]}" in " ".join(comments[0]), comments


def test_a_closed_own_pr_is_rejected_with_its_archive_as_the_disposition():
    d, head = make_job("005-closedpr", 54, closed_by=[97], pr=8, pr_state="CLOSED", unpushed=True)
    superseded()
    j = record(d)
    assert j["stage"] == "rejected" and j["disposition"] == {"kind": "archived", "sha": head, "by": "factory"}, j
    assert [r["by"] for r in rows(d.name) if r.get("type") == "disposition"] == ["factory"]
    assert len(calls(54)) == 1


def test_a_merged_own_pr_is_left_to_the_queue():
    d, _ = make_job("006-mergedpr", 55, closed_by=[9], pr=9, pr_state="MERGED")
    superseded()
    assert record(d)["stage"] == "needs-human" and not rows(d.name) and not (d / "decision.md").exists()


def test_an_unrecorded_open_or_merged_pr_keeps_the_job():
    for job_id, issue, st in (("007-unrec-open", 56, "OPEN"), ("008-unrec-merged", 57, "MERGED")):
        d, _ = make_job(job_id, issue, closed_by=[95], unrecorded=[st])
        superseded()
        assert record(d)["stage"] == "needs-human" and not rows(d.name) and not calls(issue), job_id
        assert "kept for a person" in (d / "decision.md").read_text()


def test_a_closed_own_pr_whose_work_landed_is_rejected_as_ported():
    d, head = make_job("009-landed", 58, closed_by=[94], pr=10, pr_state="CLOSED")
    superseded()
    j = record(d)
    assert j["stage"] == "rejected" and j["disposition"] == {"kind": "ported", "sha": head, "by": "factory"}, j


def test_a_commit_pushed_from_elsewhere_keeps_the_job_and_its_branch():
    d, head = make_job("010-pushed", 59, closed_by=[93], pr=11, pr_state="CLOSED", unpushed=True)
    other = git(REPO, "commit-tree", "origin/main^{tree}", "-p", "origin/main", "-m", "fix from elsewhere")
    git(REPO, "push", "-q", "origin", f"{other}:refs/heads/factory/010-pushed")
    superseded()
    assert record(d)["stage"] == "needs-human" and not calls(59) and not calls(11, ("pr", "close"))
    assert other in (d / "decision.md").read_text() and head in (d / "decision.md").read_text()
    assert git(REPO, "ls-remote", "origin", "refs/heads/factory/010-pushed").startswith(other)


def test_an_open_pr_referencing_the_issue_is_not_named_as_its_closer():
    d, _ = make_job("011-openref", 60, closed_by=[12])
    s = json.loads(STATE.read_text())
    s["prs"]["12"] = "OPEN"
    STATE.write_text(json.dumps(s))
    res = superseded()
    assert "issue #60 was closed (GitHub reports no closing PR)" in res.stdout, res.stdout


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print(f"ok  {name}")
        print("all passed")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
