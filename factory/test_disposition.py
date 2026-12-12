"""RM-109 slice 3: rejecting a job with a PR records where its work went (a disposition), after the archive and
before any GitHub call, and fails closed: a missing or bad disposition changes nothing.

Run from anywhere: python factory/test_disposition.py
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
sys.path.insert(0, str(ROOT / "factory"))
from test_contracts import contract, problems  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-disposition-"))
HOME = TMP / "home"  # override any real home: the tests must not read or write it
(HOME / "projects" / "p").mkdir(parents=True)
(HOME / "projects" / "p" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
WORK = HOME / "work" / "p"
REPO, JOBS, AREA = WORK / "repo", WORK / "jobs", WORK / "worktrees"
GH_CALLS = TMP / "gh-calls.jsonl"
FAIL_CLOSE = TMP / "fail-pr-close-once"
STUB = TMP / "gh_stub.py"
STUB.write_text(f"""import json, os, sys
a = sys.argv[1:]
open({GH_CALLS.as_posix()!r}, "a").write(json.dumps(a) + chr(10))
if a[:2] == ["pr", "close"] and os.path.exists({FAIL_CLOSE.as_posix()!r}):
    os.remove({FAIL_CLOSE.as_posix()!r})
    sys.exit("gh: could not close the PR")
print("tester" if a[:2] == ["api", "user"] else json.dumps({{"comments": []}}) if "view" in a else "")
""")
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="p",
                  FACTORY_GH=f"{shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(STUB.as_posix())}",
                  GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
                  GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test")
GH_SIDE_EFFECTS = (["issue", "comment"], ["issue", "edit"], ["pr", "close"])


def git(cwd, *args, check=True):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert res.returncode == 0 or not check, f"git {args} failed: {res.stderr}"
    return res


BARE = TMP / "origin.git"
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(BARE)], check=True)
subprocess.run(["git", "clone", "-q", str(BARE), str(REPO)], check=True, stdout=subprocess.PIPE)
(REPO / "README.md").write_text("init\n")
git(REPO, "add", "README.md")
git(REPO, "commit", "-q", "-m", "init")
git(REPO, "push", "-q", "origin", "HEAD:main")
git(REPO, "fetch", "-q", "origin")
BASE_SHA = git(REPO, "rev-parse", "origin/main").stdout.strip()
JOBS.mkdir(parents=True)
AREA.mkdir(parents=True)


def make_job(job_id, stage="needs-human", pr=None, commit=True, untracked=True):
    """A job on its own pushed branch off origin/main, with a commit and an untracked file unless told otherwise."""
    wt, branch = AREA / job_id, f"factory/{job_id}"
    git(REPO, "worktree", "add", "-q", "-b", branch, str(wt), "origin/main")
    if commit:
        (wt / "work.txt").write_text("built\n")
        git(wt, "add", "work.txt")
        git(wt, "commit", "-q", "-m", "built")
    git(wt, "push", "-q", "origin", branch)
    if untracked:
        (wt / "notes.txt").write_text("unsaved\n")
    d = JOBS / job_id
    d.mkdir()
    rec = {"id": job_id, "issue": 42, "title": "t", "pr": pr, "pr_url": None, "branch": branch,
           "worktree": wt.as_posix(), "stage": stage, "round": 1, "round_limit": 3, "agents": None,
           "intake": None, "reviews": {}, "gate": None}
    (d / "job.json").write_text(json.dumps(rec))
    (d / "usage.jsonl").write_text("")
    return rec, wt, d, git(wt, "rev-parse", "HEAD").stdout.strip()


def job(*args, stdin="not needed"):
    GH_CALLS.write_text("")
    return subprocess.run([sys.executable, str(BIN / "job"), *args], input=stdin, capture_output=True, text=True)


def reject(job_id, *flags):
    return job("reject", job_id, *flags)


def calls():
    return [json.loads(x) for x in GH_CALLS.read_text().splitlines()]


def side_effects():
    return [c for c in calls() if c[:2] in GH_SIDE_EFFECTS]


def rows(job_id):
    f = JOBS / "events.jsonl"
    return [r for r in (json.loads(x) for x in f.read_text().splitlines()) if r["job"] == job_id] if f.exists() else []


def dispositions(job_id):
    return [r for r in rows(job_id) if r.get("type") == "disposition"]


def record(d):
    return json.loads((d / "job.json").read_text())


def assert_unchanged(res, d, stage="needs-human", archive=None):
    """Refused: non-zero, no disposition row or field, no GitHub side effect, the job still waiting."""
    assert res.returncode != 0, res.stdout + res.stderr
    assert not dispositions(d.name) and "disposition" not in record(d), (rows(d.name), record(d))
    assert not side_effects(), calls()
    assert record(d)["stage"] == stage
    if archive is not None:
        assert (d / "archive" / "manifest.json").exists() == archive


def test_a_job_with_a_pr_and_no_flags_is_refused_before_anything():
    rec, wt, d, _ = make_job("001-noflags", pr=7)
    res = reject(rec["id"])
    assert_unchanged(res, d, archive=False)
    assert "--disposition" in res.stderr, res.stderr
    assert not (d / "rejection.md").exists() and not (d / "archive").exists()
    assert not [c for c in calls() if c[:2] == ["pr", "close"]]


def test_cmd_reject_refuses_a_bad_disposition_and_a_non_hex_sha():
    rec, wt, d, head = make_job("002-badform", pr=8)
    res = reject(rec["id"], "--disposition", "lost", "--sha", head)
    assert_unchanged(res, d, archive=False)
    assert "--disposition must be one of" in res.stderr, res.stderr
    res = reject(rec["id"], "--disposition", "harvested", "--sha", "xyz1234")
    assert_unchanged(res, d, archive=False)
    assert "--sha must be 7 to 40 hex" in res.stderr, res.stderr
    res = reject(rec["id"], "--disposition", "harvested", "--sha", head[:6])
    assert_unchanged(res, d, archive=False)
    assert not (d / "rejection.md").exists()


def test_an_unknown_sha_is_refused_in_advance_after_the_archive():
    rec, wt, d, _ = make_job("003-unknown", pr=9)
    res = reject(rec["id"], "--disposition", "harvested", "--sha", "deadbeef1234")
    assert_unchanged(res, d, archive=True)
    assert "not a commit in the engine's repo" in res.stderr, res.stderr
    # a well-formed made-up 40-hex sha: plain rev-parse --verify accepts it, the ^{commit} peel does not
    res = reject(rec["id"], "--disposition", "harvested", "--sha", "deadbeef" * 5)
    assert_unchanged(res, d, archive=True)
    assert "not a commit in the engine's repo" in res.stderr, res.stderr


def test_an_archived_sha_other_than_the_manifest_head_is_refused():
    rec, wt, d, head = make_job("004-otherhead", pr=10)
    res = reject(rec["id"], "--disposition", "archived", "--sha", BASE_SHA[:12])
    assert_unchanged(res, d, archive=True)
    assert json.loads((d / "archive" / "manifest.json").read_text())["head_sha"] == head
    assert "head_sha" in res.stderr, res.stderr


def test_archived_is_refused_when_nothing_was_archived():
    rec, wt, d, _ = make_job("005-clean", pr=11, commit=False, untracked=False)
    res = reject(rec["id"], "--disposition", "archived", "--sha", BASE_SHA)
    assert_unchanged(res, d, archive=False)
    assert "nothing was archived" in res.stderr, res.stderr


def test_a_failed_archive_with_valid_flags_records_nothing():
    rec, wt, d, head = make_job("006-archivefail", pr=12)
    (d / "archive").write_text("not a folder")  # archive_unmerged refuses this: a forced failure
    res = reject(rec["id"], "--disposition", "harvested", "--sha", head)
    assert_unchanged(res, d)
    assert "archive failed" in res.stderr, res.stderr
    assert [r["result"] for r in rows(rec["id"]) if r.get("type") == "cleanup"] == ["refused"]


def test_advance_to_rejected_without_a_disposition_is_refused():
    rec, wt, d, _ = make_job("007-advance", pr=13)
    (d / "rejection.md").write_text("REJECTED\n\nBy @tester while the job was needs-human.\n\nno\n")
    res = job("advance", rec["id"], "rejected")
    assert_unchanged(res, d, archive=False)
    assert "--disposition" in res.stderr, res.stderr


def test_a_harvested_reject_records_the_field_and_the_row_before_the_stage_change():
    rec, wt, d, head = make_job("008-harvested", pr=14)
    reason = "superseded by a hand-written fix " + "x" * 600
    res = job("reject", rec["id"], "--disposition", "harvested", "--sha", head[:7], stdin=reason)
    assert res.returncode == 0, res.stdout + res.stderr
    j = record(d)
    assert j["stage"] == "rejected" and j["disposition"] == {"kind": "harvested", "sha": head, "by": "tester"}, j
    r = rows(rec["id"])
    kinds = [x.get("type") or ("stage:" + x["to"]) for x in r]
    assert kinds.index("disposition") < kinds.index("stage:rejected"), kinds
    row = dispositions(rec["id"])[0]
    assert (row["disposition"], row["sha"], row["by"], row["pr"], row["issue"]) == ("harvested", head, "tester", 14, 42)
    assert row["why"] == reason[:500], row["why"]
    assert problems(row, contract("events-v1.md"), "disposition") == [], row
    comments = [c for c in calls() if c[:2] == ["issue", "comment"]]
    assert comments and f"harvested at {head[:7]}" in " ".join(comments[0]), comments
    assert [c for c in calls() if c[:2] == ["pr", "close"]]


def test_an_archived_reject_uses_the_manifest_head():
    rec, wt, d, head = make_job("009-archived", pr=15)
    res = reject(rec["id"], "--disposition", "archived", "--sha", head[:10])
    assert res.returncode == 0, res.stdout + res.stderr
    manifest = json.loads((d / "archive" / "manifest.json").read_text())
    assert manifest["head_sha"] == head
    assert record(d)["disposition"] == {"kind": "archived", "sha": head, "by": "tester"}
    assert [r["sha"] for r in dispositions(rec["id"])] == [head]


def test_a_retry_after_a_failed_pr_close_writes_no_second_row():
    rec, wt, d, head = make_job("010-retry", pr=16)
    FAIL_CLOSE.write_text("")
    res = reject(rec["id"], "--disposition", "ported", "--sha", BASE_SHA[:8])
    assert res.returncode != 0 and "could not close" in res.stderr, res.stdout + res.stderr
    assert record(d)["stage"] == "needs-human" and record(d)["disposition"]["kind"] == "ported"
    assert len(dispositions(rec["id"])) == 1
    res = job("advance", rec["id"], "rejected")
    assert res.returncode == 0, res.stdout + res.stderr
    assert record(d)["stage"] == "rejected"
    assert [(r["disposition"], r["sha"]) for r in dispositions(rec["id"])] == [("ported", BASE_SHA)]


def test_a_no_pr_job_with_work_gets_an_automatic_archived_row():
    rec, wt, d, head = make_job("011-needsinfo", stage="needs-info", commit=False)
    res = reject(rec["id"])
    assert res.returncode == 0, res.stdout + res.stderr
    manifest = json.loads((d / "archive" / "manifest.json").read_text())
    assert manifest["untracked"] == ["notes.txt"] and manifest["head_sha"] == head
    assert record(d)["disposition"] == {"kind": "archived", "sha": head, "by": "factory"}
    row = dispositions(rec["id"])
    assert len(row) == 1 and row[0]["by"] == "factory" and row[0]["pr"] is None, row
    assert problems(row[0], contract("events-v1.md"), "disposition") == [], row


def test_a_clean_no_pr_job_gets_no_row():
    rec, wt, d, _ = make_job("012-cleannopr", commit=False, untracked=False)
    res = reject(rec["id"])
    assert res.returncode == 0, res.stdout + res.stderr
    assert record(d)["stage"] == "rejected" and "disposition" not in record(d)
    assert not dispositions(rec["id"]) and not (d / "archive").exists()


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print(f"ok  {name}")
        print("all passed")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
