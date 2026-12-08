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
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env, check=True)


def init_repo(tmp):
    bare, repo = tmp / "origin.git", tmp / "repo"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(repo)], check=True, capture_output=True)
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
        git(wt, "add", "feature.txt")
        git(wt, "commit", "-q", "-m", "unmerged work")
        head_sha = git(wt, "rev-parse", "HEAD").stdout.strip()
        (wt / "feature.txt").write_text("committed work\ndirty edit\n", encoding="utf-8")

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
        assert (out / "bundle.bundle").is_file()
        assert "dirty edit" in (out / "changes.patch").read_text(encoding="utf-8")

        # Remove the worktree and branch, then prove we can restore from the bundle + patch
        git(repo, "worktree", "remove", "--force", str(wt))
        git(repo, "branch", "-D", "job-lost")
        restored = tmp / "restored"
        subprocess.run(["git", "clone", "-q", str(out / "bundle.bundle"), str(restored)], check=True, capture_output=True)
        assert git(restored, "rev-parse", "HEAD").stdout.strip() == head_sha
        git(restored, "apply", str(out / "changes.patch"))
        assert "dirty edit" in (restored / "feature.txt").read_text(encoding="utf-8")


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
