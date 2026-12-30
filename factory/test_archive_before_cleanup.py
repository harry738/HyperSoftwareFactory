"""RM-109 slice 2: a job's work is archived before the reject path or the merged-copy sweep deletes anything, and a
failed archive deletes nothing.

Run from anywhere: python factory/test_archive_before_cleanup.py
Needs git. No network, token, gh or claude: a local bare origin and a gh stand-in that records its calls.
"""

import importlib.machinery
import importlib.util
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
sys.path.insert(0, str(BIN))
import cleanup  # noqa: E402
from testgit import run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-archive-first-"))
HOME = TMP / "home"  # override any real home: the tests must not read or write it
(HOME / "projects" / "p").mkdir(parents=True)
(HOME / "projects" / "p" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
WORK = HOME / "work" / "p"
REPO, JOBS, AREA = WORK / "repo", WORK / "jobs", WORK / "worktrees"
GH_CALLS = TMP / "gh-calls.jsonl"
STUB = TMP / "gh_stub.py"
STUB.write_text(f"""import json, sys
a = sys.argv[1:]
open({GH_CALLS.as_posix()!r}, "a").write(json.dumps(a) + chr(10))
print("tester" if a[:2] == ["api", "user"] else json.dumps({{"comments": []}}) if "view" in a else "")
""")
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="p",
                  FACTORY_GH=f"{shlex.quote(Path(sys.executable).as_posix())} {shlex.quote(STUB.as_posix())}",
                  GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
                  GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test")


def git(cwd, *args, check=True):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert res.returncode == 0 or not check, f"git {args} failed: {res.stderr}"
    return res


BARE = TMP / "origin.git"
run_git(["git", "init", "-q", "--bare", "-b", "main", str(BARE)])
run_git(["git", "clone", "-q", str(BARE), str(REPO)])
(REPO / "README.md").write_text("init\n")
git(REPO, "add", "README.md")
git(REPO, "commit", "-q", "-m", "init")
git(REPO, "push", "-q", "origin", "HEAD:main")
git(REPO, "fetch", "-q", "origin")
JOBS.mkdir(parents=True)
AREA.mkdir(parents=True)


def load_job():
    loader = importlib.machinery.SourceFileLoader("job", str(BIN / "job"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("job", loader))
    loader.exec_module(module)
    return module


job = load_job()  # local mode: no config.json in HOME yet


def make_job(job_id, stage, pr=None, push=False):
    """A job with a worktree on its own branch off origin/main, recorded in jobs/<id>/job.json."""
    wt, branch = AREA / job_id, f"factory/{job_id}"
    git(REPO, "worktree", "add", "-q", "-b", branch, str(wt), "origin/main")
    if push:
        git(wt, "push", "-q", "origin", branch)
    d = JOBS / job_id
    d.mkdir()
    rec = {"id": job_id, "issue": 42, "title": "t", "pr": pr, "pr_url": None, "branch": branch,
           "worktree": wt.as_posix(), "stage": stage, "round": 0, "round_limit": 3, "agents": None,
           "intake": None, "reviews": {}, "gate": None}
    (d / "job.json").write_text(json.dumps(rec))
    (d / "usage.jsonl").write_text("")
    return rec, wt, d


def rows(job_id):
    f = JOBS / "events.jsonl"
    return [r for r in (json.loads(x) for x in f.read_text().splitlines()) if r["job"] == job_id] if f.exists() else []


def has_branch(cwd, branch):
    return git(cwd, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0


def test_a_reject_with_a_failed_archive_calls_no_github_and_deletes_nothing():
    rec, wt, d = make_job("001-reject", "needs-human", pr=7, push=True)
    (wt / "work.txt").write_text("unsaved\n")
    (d / "archive").write_text("not a folder")  # archive_unmerged refuses this: a forced failure
    GH_CALLS.write_text("")
    head = git(wt, "rev-parse", "HEAD").stdout.strip()  # a job with a PR needs a disposition (RM-109 slice 3)
    res = subprocess.run([sys.executable, str(BIN / "job"), "reject", rec["id"], "--disposition", "harvested",
                          "--sha", head], input="no", capture_output=True, text=True)
    assert res.returncode != 0 and "archive failed" in res.stderr, res.stdout + res.stderr
    calls = [json.loads(x) for x in GH_CALLS.read_text().splitlines()]
    assert not [c for c in calls if c[:2] in (["issue", "comment"], ["issue", "edit"], ["pr", "close"])], calls
    assert has_branch(BARE, rec["branch"]), "the remote branch is still there"
    assert wt.exists() and (wt / "work.txt").exists() and has_branch(REPO, rec["branch"])
    assert json.loads((d / "job.json").read_text())["stage"] == "needs-human"
    refused = [r for r in rows(rec["id"]) if r["type"] == "cleanup"]
    assert len(refused) == 1 and refused[0]["result"] == "refused", refused
    assert refused[0]["why"].startswith("archive failed:"), refused


def test_a_sweep_with_a_failed_archive_keeps_the_copy_and_branch():
    rec, wt, d = make_job("002-sweep-fail", "merged", pr=8)
    (d / "archive").write_text("not a folder")
    assert cleanup.sweep(JOBS, AREA, REPO) == []
    assert wt.exists() and has_branch(REPO, rec["branch"])
    r = rows(rec["id"])
    assert len(r) == 1 and r[0]["result"] == "refused" and r[0]["why"].startswith("archive failed:"), r


def test_a_sweep_archives_an_untracked_file_then_deletes_the_copy():
    rec, wt, d = make_job("003-untracked", "merged", pr=9)
    (wt / "notes.txt").write_text("research\n")
    assert cleanup.sweep(JOBS, AREA, REPO) == ["003-untracked"]
    assert (d / "archive" / "untracked" / "notes.txt").read_text() == "research\n"
    manifest = json.loads((d / "archive" / "manifest.json").read_text())
    assert (manifest["issue"], manifest["pr"], manifest["stage"]) == (42, 9, "merged"), manifest
    assert not wt.exists() and not has_branch(REPO, rec["branch"])
    assert (d / "job.json").exists(), "the job folder is never deleted"


def test_a_clean_merged_copy_archives_nothing():
    rec, wt, d = make_job("004-clean", "merged", pr=10)
    assert cleanup.sweep(JOBS, AREA, REPO) == ["004-clean"]
    assert not (d / "archive").exists() and not wt.exists()


def commit(wt, name):
    (wt / name).write_text("paid-for work\n")
    git(wt, "add", name)
    git(wt, "commit", "-q", "-m", name)
    return git(wt, "rev-parse", "HEAD").stdout.strip()


def refused_for_the_branch(rec, wt, d, work):
    assert wt.exists() and not (d / "archive").exists()
    assert git(REPO, "rev-parse", f"refs/heads/{rec['branch']}").stdout.strip() == work, "the branch still holds the work"
    r = [x for x in rows(rec["id"]) if x["type"] == "cleanup"]
    assert len(r) == 1 and r[0]["result"] == "refused" and "has commits this copy's HEAD does not" in r[0]["why"], r


def test_a_sweep_keeps_a_branch_whose_commits_the_copys_head_lacks():
    """The copy's HEAD is archived but the job's branch is deleted: with HEAD elsewhere its commits were lost."""
    for job_id, move in (("015-detached", ["checkout", "-q", "--detach", "origin/main"]),
                         ("016-side", ["checkout", "-q", "-b", "side", "origin/main"])):
        rec, wt, d = make_job(job_id, "merged", pr=15)
        work = commit(wt, f"{job_id}.txt")
        git(wt, *move)
        git(REPO, "tag", rec["branch"], "origin/main")  # a tag of the same name must not stand in for the branch
        assert cleanup.sweep(JOBS, AREA, REPO) == []
        refused_for_the_branch(rec, wt, d, work)
        own = commit(wt, f"{job_id}-own.txt")  # HEAD has a commit of its own: the way out must keep both
        why = [r for r in rows(rec["id"]) if r["type"] == "cleanup"][0]["why"]
        assert f"git merge refs/heads/{rec['branch']}" in why, why
        git(wt, "merge", "-q", "--no-edit", f"refs/heads/{rec['branch']}")
        assert cleanup.sweep(JOBS, AREA, REPO) == [job_id]
        bundle = d / "archive" / "bundle.bundle"
        kept = TMP / f"restored-{job_id}"
        run_git(["git", "clone", "-q", "--no-checkout", str(bundle), str(kept)])
        assert all(git(kept, "cat-file", "-e", sha, check=False).returncode == 0 for sha in (work, own))
        assert not wt.exists() and not has_branch(REPO, rec["branch"])
        git(REPO, "tag", "-d", rec["branch"])


def test_a_branch_whose_copy_is_gone_is_archived_even_beside_a_tag_of_its_name():
    rec, wt, d = make_job("019-gone-tag", "merged", pr=19)
    work = commit(wt, "019.txt")
    git(REPO, "worktree", "remove", "--force", str(wt))
    git(REPO, "tag", rec["branch"], "origin/main")
    cleanup.sweep(JOBS, AREA, REPO)
    assert json.loads((d / "archive" / "manifest.json").read_text())["head_sha"] == work
    assert not has_branch(REPO, rec["branch"])
    git(REPO, "tag", "-d", rec["branch"])


def test_a_reject_keeps_a_branch_whose_commits_the_copys_head_lacks():
    rec, wt, d = make_job("017-reject-detached", "needs-human")
    work = commit(wt, "017.txt")
    git(wt, "checkout", "-q", "--detach", "origin/main")
    res = subprocess.run([sys.executable, str(BIN / "job"), "reject", rec["id"]], input="no", capture_output=True, text=True)
    assert res.returncode != 0 and "has commits this copy's HEAD does not" in res.stderr, res.stdout + res.stderr
    refused_for_the_branch(rec, wt, d, work)
    assert json.loads((d / "job.json").read_text())["stage"] == "needs-human"


def test_a_landed_branch_does_not_hold_up_a_copy_whose_head_is_elsewhere():
    rec, wt, d = make_job("018-landed", "merged", pr=18)
    base = git(wt, "rev-parse", "HEAD").stdout.strip()
    commit(wt, "018.txt")
    git(wt, "push", "-q", "origin", "HEAD:main")  # merged as it is
    git(REPO, "fetch", "-q", "origin")
    git(wt, "checkout", "-q", "--detach", base)
    assert cleanup.sweep(JOBS, AREA, REPO) == ["018-landed"]
    assert not wt.exists() and not has_branch(REPO, rec["branch"]) and not (d / "archive").exists()


def test_a_copy_without_git_is_refused_and_kept():
    rec, wt, d = make_job("005-nogit", "merged", pr=11)
    (wt / "notes.txt").write_text("research\n")
    (wt / ".git").unlink()  # a worktree's .git is a file
    assert cleanup.sweep(JOBS, AREA, REPO) == []
    assert (wt / "notes.txt").exists() and has_branch(REPO, rec["branch"])
    r = rows(rec["id"])
    assert len(r) == 1 and r[0]["result"] == "refused" and "not a git checkout" in r[0]["why"], r
    shutil.rmtree(wt)  # so later sweeps in this file see only their own jobs


def refused_without_a_launcher(rec, wt, d):
    """Docker mode reads a clone only through the launcher's archive run (RM-109 slice 4). With no launcher here
    that run fails: an archive failure, so a refused row and nothing deleted."""
    assert wt.exists() and has_branch(REPO, rec["branch"]), "nothing is deleted"
    assert not (d / "archive").exists()
    r = [x for x in rows(rec["id"]) if x["type"] == "cleanup"]
    assert len(r) == 1 and r[0]["result"] == "refused" and r[0]["why"].startswith("archive failed:"), r


def test_docker_mode_sweep_without_a_launcher_is_refused():
    rec, wt, d = make_job("006-docker", "merged", pr=12)
    (HOME / "config.json").write_text('{"runner": "docker"}')
    try:
        assert cleanup.sweep(JOBS, AREA, REPO) == []
    finally:
        (HOME / "config.json").unlink()
    refused_without_a_launcher(rec, wt, d)
    shutil.rmtree(wt)
    git(REPO, "worktree", "prune")


def docker_reject(job_id, rnd, ahead):
    """`job reject` in docker mode on a needs-human job at round `rnd`, its branch `ahead` of origin/main or not."""
    rec, wt, d = make_job(job_id, "needs-human")
    rec["round"] = rnd
    (d / "job.json").write_text(json.dumps(rec))
    (wt / "setup-output.txt").write_text("the clone always holds files in docker mode\n")
    if ahead:
        (wt / "work.txt").write_text("built\n")
        git(wt, "add", "work.txt")
        git(wt, "commit", "-q", "-m", "built")
    (HOME / "config.json").write_text('{"runner": "docker"}')
    try:
        res = subprocess.run([sys.executable, str(BIN / "job"), "reject", job_id], input="no", capture_output=True,
                             text=True)
    finally:
        (HOME / "config.json").unlink()
    assert res.returncode != 0 and "archive failed:" in res.stdout + res.stderr, res.stdout + res.stderr
    assert json.loads((d / "job.json").read_text())["stage"] == "needs-human"
    refused_without_a_launcher(rec, wt, d)


def test_docker_round_0_with_the_branch_at_base_goes_through_the_archive_run():
    docker_reject("011-docker-intake", 0, ahead=False)  # no round-0 shortcut: every docker reject archives first


def test_docker_round_0_with_the_branch_ahead_is_refused_without_a_launcher():
    docker_reject("012-docker-ahead", 0, ahead=True)


def test_docker_after_a_build_round_is_refused_without_a_launcher():
    docker_reject("013-docker-built", 1, ahead=False)


def test_keep_copy_leaves_the_branch():
    rec, wt, d = make_job("007-keep", "merged", pr=13)
    job.remove_worktree(dict(rec), keep_copy=True)
    assert wt.exists() and has_branch(REPO, rec["branch"]), "the branch stays for the sweep"


def test_a_reject_records_the_stage_it_leaves_in_the_manifest():
    rec, wt, d = make_job("008-manifest", "needs-human")
    (wt / "draft.txt").write_text("draft\n")
    GH_CALLS.write_text("")
    res = subprocess.run([sys.executable, str(BIN / "job"), "reject", rec["id"]], input="no", capture_output=True,
                         text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    manifest = json.loads((d / "archive" / "manifest.json").read_text())
    assert (manifest["issue"], manifest["pr"], manifest["stage"]) == (42, None, "needs-human"), manifest
    assert (d / "archive" / "untracked" / "draft.txt").exists()
    assert json.loads((d / "job.json").read_text())["stage"] == "rejected"
    assert not wt.exists() and not has_branch(REPO, rec["branch"]), "after the archive, the reject deletes as before"



def test_a_delete_cut_short_is_finished_by_the_next_sweep():
    rec, wt, d = make_job("009-resume", "merged", pr=14)
    (wt / "notes.txt").write_text("research\n")
    real_remove = cleanup.proc.remove_tree
    cut_short = lambda p: ((Path(p) / ".git").unlink(), (Path(p) / "README.md").unlink())
    cleanup.proc.remove_tree = lambda p: cut_short(p) if Path(p) == wt else real_remove(p)
    try:  # the first delete stops part-way: .git and one file gone, the rest still there
        assert "009-resume" not in cleanup.sweep(JOBS, AREA, REPO)
    finally:
        cleanup.proc.remove_tree = real_remove
    assert (d / "archive" / "untracked" / "notes.txt").exists() and (wt / "notes.txt").exists()
    assert cleanup.sweep(JOBS, AREA, REPO) == ["009-resume"], rows(rec["id"])
    assert not wt.exists() and not has_branch(REPO, rec["branch"])
    assert not [r for r in rows(rec["id"]) if r["result"] == "refused"], rows(rec["id"])


def test_an_empty_git_dir_inside_an_outer_repo_is_refused_and_kept():
    outer = TMP / "outer"
    run_git(["git", "init", "-q", str(outer)])
    (outer / ".gitignore").write_text("worktrees/\n")
    git(outer, "add", ".gitignore")
    git(outer, "commit", "-q", "-m", "outer")
    area, jobs = outer / "worktrees", outer / "jobs"
    wt = area / "010-emptygit"
    (wt / ".git").mkdir(parents=True)
    (wt / "work.txt").write_text("unsaved\n")
    d = jobs / "010-emptygit"
    d.mkdir(parents=True)
    rec = {"id": "010-emptygit", "issue": 42, "pr": 15, "branch": "factory/010-emptygit", "worktree": wt.as_posix(),
           "stage": "merged"}
    (d / "job.json").write_text(json.dumps(rec))
    assert cleanup.sweep(jobs, area, None) == []
    assert (wt / "work.txt").exists(), "the copy and its file are kept"
    r = [json.loads(x) for x in (jobs / "events.jsonl").read_text().splitlines()]
    assert len(r) == 1 and r[0]["result"] == "refused" and "not a git checkout" in r[0]["why"], r


def test_docker_archive_refuses_when_the_engine_branch_holds_commits_the_clone_dropped():
    """An agent resets its clone after an import: the archive run's HEAD lacks the engine branch's commits. The archive
    must refuse (the caller then deletes nothing), not report a clean copy."""
    import types
    import archive
    proc = archive.proc
    rec, wt, d = make_job("014-docker-dropped", "building", pr=None)
    (wt / "built.txt").write_text("imported work\n")
    git(wt, "add", "built.txt")
    git(wt, "commit", "-q", "-m", "imported")  # the engine's refs/heads/factory/014-docker-dropped
    scratch = TMP / "clone-014"  # the clone after `git reset --hard origin/main`
    run_git(["git", "clone", "-q", "-b", "main", str(BARE), str(scratch)])
    git(scratch, "branch", rec["branch"], "main")
    run_dir = TMP / "run-014"

    def fake_git_run(role, job_id):
        (run_dir / "out").mkdir(parents=True, exist_ok=True)
        out = run_dir / "out"
        git(scratch, "bundle", "create", str(out / "bundle.bundle"), rec["branch"])
        (out / "head").write_text(git(scratch, "rev-parse", "main").stdout)
        for name in ("changes.patch", "untracked.tar", "status"):
            (out / name).write_bytes(b"")
        return run_dir / "in", out

    saved = proc.git_run, proc.run_command, proc.wait_tail
    proc.git_run = fake_git_run
    proc.run_command = lambda *a, **k: types.SimpleNamespace(returncode=0)
    proc.wait_tail = lambda p, timeout=None: b""
    try:
        try:
            archive.archive_unmerged(d, REPO, wt, rec["branch"], base="origin/main", docker=True)
            raise AssertionError("the archive did not refuse")
        except RuntimeError as e:
            assert "has commits the clone does not" in str(e), e
        assert not (d / "archive").exists() and has_branch(REPO, rec["branch"])
        git(wt, "reset", "-q", "--hard", "origin/main")  # control: branch now inside the clone's HEAD
        assert archive.archive_unmerged(d, REPO, wt, rec["branch"], base="origin/main", docker=True) is None
    finally:
        proc.git_run, proc.run_command, proc.wait_tail = saved
    git(REPO, "worktree", "remove", "--force", str(wt))


def test_an_archive_run_that_prints_without_end_costs_only_its_tail():
    import proc
    script = "import sys; [sys.stdout.write('x' * 99 + chr(10)) for i in range(20000)]; sys.stdout.write('END')"
    p = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    said = proc.wait_tail(p, timeout=60, keep=131072)
    assert p.returncode == 0 and said.endswith(b"END") and len(said) <= 131072, len(said)  # 2 MB printed


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print(f"ok  {name}")
        print("all passed")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
