"""Merged jobs' working copies are deleted in the background, and nothing else is (RM-083).

Run from anywhere: python factory/test_cleanup.py
Needs git. No network, token, gh or claude.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import cleanup  # noqa: E402
import proc  # noqa: E402
from testgit import run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-cleanup-test-"))


def git_in(cwd, *args):
    """git in cwd; a failed call fails with git's stderr."""
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout
os.environ["FACTORY_HOME"] = str(TMP / "home")  # no config.json there: proc.runner() says local


def area_for(name):
    """A fresh <work>/jobs and <work>/worktrees pair."""
    work = TMP / name
    (work / "jobs").mkdir(parents=True)
    (work / "worktrees").mkdir()
    return work / "jobs", work / "worktrees"


def add_job(jobs, job_id, stage, worktree, branch=None):
    d = jobs / job_id
    d.mkdir()
    (d / "job.json").write_text(json.dumps({"id": job_id, "issue": 1, "stage": stage, "worktree": str(worktree),
                                            "branch": branch or f"factory/{job_id}"}))
    (d / "build.log").write_text("log")
    (d / "round-1").mkdir()
    (d / "round-1" / "checks.md").write_text("evidence")
    return d


def copy(path):
    """A git checkout with one commit: the archiver refuses a copy it cannot fully inspect (RM-109)."""
    path.mkdir(parents=True)
    (path / "src").mkdir()
    (path / "src" / "a.txt").write_text("x")
    git = lambda *a: git_in(path, *a)
    git("init", "-q")
    git("add", "-A")
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "x")
    return path


def events(jobs):
    f = jobs / "events.jsonl"
    return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []


def test_a_merged_jobs_copy_is_removed_and_its_job_folder_kept():
    jobs, area = area_for("merged")
    wt = copy(area / "001-done")
    d = add_job(jobs, "001-done", "merged", wt)
    t = cleanup.start(jobs, area)  # in a thread: the caller goes on
    t.join(30)
    assert not t.is_alive() and not wt.exists(), "the merged job's working copy is deleted"
    assert (d / "job.json").exists() and (d / "build.log").exists() and (d / "round-1" / "checks.md").exists()
    assert events(jobs) == [], events(jobs)
    assert cleanup.sweep(jobs, area) == [], "a second sweep finds nothing to do"


def test_an_unmerged_jobs_copy_is_kept():
    jobs, area = area_for("unmerged")
    for stage in ("build", "needs-human", "merging", "rejected"):
        add_job(jobs, f"002-{stage}", stage, copy(area / f"002-{stage}"))
    assert cleanup.sweep(jobs, area) == []
    for stage in ("build", "needs-human", "merging", "rejected"):
        assert (area / f"002-{stage}" / "src" / "a.txt").exists(), stage


def test_a_path_outside_the_worktrees_area_is_refused():
    jobs, area = area_for("outside")
    outside = copy(TMP / "outside-copy")
    add_job(jobs, "003-out", "merged", outside)
    add_job(jobs, "004-dots", "merged", area / ".." / "outside-dots")
    copy(TMP / "outside" / "outside-dots")
    add_job(jobs, "005-area", "merged", area)  # the area itself is not a job's copy
    copy(area / "someone-else")
    assert cleanup.sweep(jobs, area) == []
    assert (outside / "src" / "a.txt").exists() and (TMP / "outside" / "outside-dots" / "src" / "a.txt").exists()
    assert (area / "someone-else" / "src" / "a.txt").exists()
    rows = {r["job"]: r for r in events(jobs)}
    assert set(rows) == {"003-out", "004-dots", "005-area"}, rows
    assert all(r["type"] == "cleanup" and r["result"] == "refused" for r in rows.values()), rows
    assert rows["003-out"]["why"] == "outside the worktrees area", rows


def test_a_link_out_of_the_area_is_refused_and_not_followed():
    jobs, area = area_for("link")
    target = copy(TMP / "link-target")
    link, via = area / "006-link", area / "via"
    for at, to in ((link, target), (via, TMP)):
        try:
            os.symlink(to, at, target_is_directory=True)
        except OSError:  # Windows without the symlink right: a junction, which needs none
            subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], capture_output=True, check=True)
    add_job(jobs, "006-link", "merged", link)
    add_job(jobs, "007-via", "merged", via / "link-target")
    assert cleanup.sweep(jobs, area) == []
    assert (target / "src" / "a.txt").exists(), "the link's target is untouched"
    assert [r["result"] for r in events(jobs)] == ["refused", "refused"], events(jobs)


def test_a_dotdot_after_a_link_is_refused_and_nothing_outside_is_deleted():
    """worktrees/hop -> outside/child: worktrees/hop/../victim checks as worktrees/victim but deletes outside/victim."""
    jobs, area = area_for("dotdot")
    outside = TMP / "dotdot-outside"
    (outside / "child").mkdir(parents=True)
    victim = copy(outside / "victim")
    hop = area / "hop"
    try:
        os.symlink(outside / "child", hop, target_is_directory=True)
    except OSError:  # Windows without the symlink right: a junction, which needs none
        subprocess.run(["cmd", "/c", "mklink", "/J", str(hop), str(outside / "child")], capture_output=True, check=True)
    (area / "victim").mkdir()  # so the folded path exists too
    add_job(jobs, "008-dotdot", "merged", f"{hop}{os.sep}..{os.sep}victim")
    assert cleanup.sweep(jobs, area) == []
    assert (victim / "src" / "a.txt").exists(), "the folder outside the area is untouched"
    assert [r["why"] for r in events(jobs)] == ["a '..' in the path"], events(jobs)


def test_a_failed_delete_is_logged_and_never_raises():
    jobs, area = area_for("failed")
    wt = copy(area / "008-held")
    add_job(jobs, "008-held", "merged", wt)
    (jobs / "009-bad").mkdir()
    (jobs / "009-bad" / "job.json").write_text("{not json")
    real = proc.remove_tree
    proc.remove_tree = lambda path: None  # a file held open: the delete does nothing
    try:
        assert cleanup.sweep(jobs, area) == []
    finally:
        proc.remove_tree = real
    rows = {r["job"]: r for r in events(jobs)}
    assert rows["008-held"]["result"] == "failed" and wt.exists(), rows
    assert rows["009-bad"]["result"] == "failed", rows


def test_local_mode_also_drops_git_s_worktree_and_the_branch():
    jobs, area = area_for("local")
    repo = TMP / "local" / "repo"
    git = lambda *a: git_in(repo, *a)
    run_git(["git", "init", "-q", str(repo)])
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x")
    wt = area / "010-local"
    git("worktree", "add", "-q", "-b", "factory/010-local", str(wt))
    add_job(jobs, "010-local", "merged", wt)
    assert cleanup.sweep(jobs, area, repo) == ["010-local"]
    assert not wt.exists() and not git("branch", "--list", "factory/*").strip()
    assert str(wt.name) not in git("worktree", "list"), git("worktree", "list")


def _init_repo_with_worktree(name, area, job_id):
    repo = TMP / name / "repo"
    git = lambda *a: git_in(repo, *a)
    run_git(["git", "init", "-q", str(repo)])
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x")
    wt = area / job_id
    git("worktree", "add", "-q", "-b", f"factory/{job_id}", str(wt))
    return repo, wt, git


def test_failed_worktree_prune_logs_and_retries():
    jobs, area = area_for("prune-fail")
    repo, wt, git = _init_repo_with_worktree("prune-fail", area, "011-prune")
    add_job(jobs, "011-prune", "merged", wt)
    real_run = cleanup.subprocess.run

    def fail_prune(cmd, *a, **kw):
        if cmd[:3] == ["git", "worktree", "prune"]:
            return subprocess.CompletedProcess(cmd, 1, "", "simulated prune lock")
        return real_run(cmd, *a, **kw)

    cleanup.subprocess.run = fail_prune
    try:
        cleanup.sweep(jobs, area, repo)
    finally:
        cleanup.subprocess.run = real_run

    assert not wt.exists(), "working copy was removed"
    rows = events(jobs)
    assert len(rows) == 1 and rows[0]["result"] == "failed" and "prune" in rows[0]["why"], rows
    assert git("branch", "--list", "factory/011-prune").strip(), "branch still exists before retry"
    cleanup.sweep(jobs, area, repo)
    assert not git("branch", "--list", "factory/011-prune").strip(), "retry deleted the branch"
    assert "011-prune" not in git("worktree", "list"), "retry pruned the worktree"


def test_failed_branch_delete_logs_and_retries():
    jobs, area = area_for("branch-fail")
    repo, wt, git = _init_repo_with_worktree("branch-fail", area, "012-branch")
    add_job(jobs, "012-branch", "merged", wt)
    real_run = cleanup.subprocess.run

    def fail_branch(cmd, *a, **kw):
        if cmd[:3] == ["git", "branch", "-D"]:
            return subprocess.CompletedProcess(cmd, 1, "", "cannot lock ref")
        return real_run(cmd, *a, **kw)

    cleanup.subprocess.run = fail_branch
    try:
        cleanup.sweep(jobs, area, repo)
    finally:
        cleanup.subprocess.run = real_run

    assert not wt.exists(), "working copy was removed"
    rows = events(jobs)
    assert len(rows) == 1 and rows[0]["result"] == "failed" and "cannot lock ref" in rows[0]["why"], rows
    assert git("branch", "--list", "factory/012-branch").strip(), "branch still exists before retry"
    cleanup.sweep(jobs, area, repo)
    assert not git("branch", "--list", "factory/012-branch").strip(), "retry deleted the branch"


def test_prunable_worktree_with_aliased_path_still_prunes_before_branch_delete():
    jobs, area = area_for("alias-prune")
    repo, wt, git = _init_repo_with_worktree("alias-prune", area, "013-alias")
    add_job(jobs, "013-alias", "merged", wt)
    real_run = cleanup.subprocess.run

    def aliased_list(cmd, *a, **kw):
        res = real_run(cmd, *a, **kw)
        if cmd[:3] == ["git", "worktree", "list"]:
            res = subprocess.CompletedProcess(
                cmd, res.returncode, res.stdout.replace(str(wt.name), "ALIAS~1"), res.stderr
            )
        return res

    cleanup.subprocess.run = aliased_list
    try:
        assert cleanup.sweep(jobs, area, repo) == ["013-alias"]
    finally:
        cleanup.subprocess.run = real_run

    assert events(jobs) == [], events(jobs)
    assert not git("branch", "--list", "factory/013-alias").strip(), "branch was deleted"
    assert "013-alias" not in git("worktree", "list"), "worktree was pruned"


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print(f"ok {name}")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("all cleanup tests passed")
