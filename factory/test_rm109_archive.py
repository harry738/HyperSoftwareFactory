"""RM-109: Zero-Lost-Work archival saves unmerged commits and dirty changes under <job_dir>/archive/
before a job worktree, clone, or branch is removed, and fails closed on symlinked archive paths.

Run from anywhere: python factory/test_rm109_archive.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import archive


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res


def init_repo(tmp):
    bare, repo = tmp / "origin.git", tmp / "repo"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(repo)], check=True, stdout=subprocess.PIPE)
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "push", "-q", "origin", "HEAD:main")
    return bare, repo


def test_clean_merged_branch_needs_no_archive():
    with tempfile.TemporaryDirectory(prefix="rm109-clean-") as d:
        tmp = Path(d)
        _, repo = init_repo(tmp)
        wt = tmp / "wt"
        git(repo, "worktree", "add", "-b", "job-clean", str(wt), "origin/main")
        job_dir = tmp / "jobs" / "001-clean"
        job_dir.mkdir(parents=True)
        assert archive.archive_unmerged(job_dir, repo, wt, "job-clean", base="origin/main") is None
        assert not (job_dir / "archive").exists()


def test_unmerged_commits_and_dirty_changes_archive_and_restore():
    with tempfile.TemporaryDirectory(prefix="rm109-unmerged-") as d:
        tmp = Path(d)
        _, repo = init_repo(tmp)
        wt = tmp / "wt"
        git(repo, "worktree", "add", "-b", "job-lost", str(wt), "origin/main")
        (wt / "feature.txt").write_text("committed work\n", encoding="utf-8")
        (wt / "data.bin").write_bytes(b"\x00\x01\x02\x03")
        git(wt, "add", "feature.txt", "data.bin")
        git(wt, "commit", "-q", "-m", "unmerged work")
        head_sha = git(wt, "rev-parse", "HEAD").stdout.strip()
        (wt / "feature.txt").write_text("committed work\ndirty edit\n", encoding="utf-8")
        (wt / "data.bin").write_bytes(b"\x00\xff\xfe\x04\x05")
        (wt / "notes").mkdir()
        (wt / "notes" / "scratch.txt").write_text("untracked research\n", encoding="utf-8")

        job_dir = tmp / "jobs" / "002-lost"
        job_dir.mkdir(parents=True)
        out = archive.archive_unmerged(job_dir, repo, wt, "job-lost", base="origin/main")
        assert out == job_dir / "archive"
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["job"] == "002-lost"
        assert manifest["branch"] == "job-lost"
        assert manifest["head_sha"] == head_sha
        assert manifest["unmerged_commits"] == 1
        assert manifest["dirty"] is True
        assert manifest["untracked"] == ["notes/scratch.txt"], manifest
        assert (out / "bundle.bundle").is_file()
        assert (out / "untracked" / "notes" / "scratch.txt").read_text(encoding="utf-8") == "untracked research\n"
        patch_bytes = (out / "changes.patch").read_bytes()
        assert b"dirty edit" in patch_bytes and b"GIT binary patch" in patch_bytes

        # Remove the worktree and branch, then prove we can restore commits, binary diff, and untracked files
        git(repo, "worktree", "remove", "--force", str(wt))
        git(repo, "branch", "-D", "job-lost")
        restored = tmp / "restored"
        subprocess.run(["git", "clone", "-q", str(out / "bundle.bundle"), str(restored)], check=True, stdout=subprocess.PIPE)
        assert git(restored, "rev-parse", "HEAD").stdout.strip() == head_sha
        git(restored, "apply", str(out / "changes.patch"))
        assert "dirty edit" in (restored / "feature.txt").read_text(encoding="utf-8")
        assert (restored / "data.bin").read_bytes() == b"\x00\xff\xfe\x04\x05"
        assert (out / "untracked" / "notes" / "scratch.txt").is_file()


def test_archive_failure_aborts_without_deleting_worktree_or_branch():
    with tempfile.TemporaryDirectory(prefix="rm109-fail-") as d:
        tmp = Path(d)
        _, repo = init_repo(tmp)
        wt = tmp / "wt"
        git(repo, "worktree", "add", "-b", "job-fail", str(wt), "origin/main")
        (wt / "work.txt").write_text("precious\n", encoding="utf-8")
        git(wt, "add", "work.txt")
        git(wt, "commit", "-q", "-m", "precious")
        job_dir = tmp / "jobs" / "004-fail"
        job_dir.mkdir(parents=True)

        orig_git = archive._git
        def failing_bundle(cwd, *args):
            if args and args[0] == "bundle":
                return subprocess.CompletedProcess(args, 1, b"", b"bundle failed")
            return orig_git(cwd, *args)

        archive._git = failing_bundle
        try:
            try:
                archive.archive_unmerged(job_dir, repo, wt, "job-fail", base="origin/main")
                raise AssertionError("expected RuntimeError when git bundle fails")
            except RuntimeError as e:
                assert "bundle create failed" in str(e)
        finally:
            archive._git = orig_git

        # Worktree, branch, and uncommitted/unmerged work are untouched; no partial archive dir left
        assert wt.is_dir() and (wt / "work.txt").is_file()
        assert git(repo, "rev-parse", "--verify", "job-fail").returncode == 0
        assert not (job_dir / "archive").exists()


def test_symlinked_archive_dir_fails_closed():
    with tempfile.TemporaryDirectory(prefix="rm109-sym-") as d:
        tmp = Path(d)
        _, repo = init_repo(tmp)
        wt = tmp / "wt"
        git(repo, "worktree", "add", "-b", "job-sym", str(wt), "origin/main")
        (wt / "x.txt").write_text("x\n", encoding="utf-8")
        git(wt, "add", "x.txt")
        git(wt, "commit", "-q", "-m", "x")
        job_dir = tmp / "jobs" / "003-sym"
        job_dir.mkdir(parents=True)
        target = tmp / "outside"
        target.mkdir()
        try:
            os.symlink(target, job_dir / "archive", target_is_directory=True)
        except OSError:
            return  # Windows without Developer Mode / admin cannot create symlinks
        try:
            archive.archive_unmerged(job_dir, repo, wt, "job-sym", base="origin/main")
            raise AssertionError("expected ValueError for symlinked archive dir")
        except ValueError:
            pass


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
