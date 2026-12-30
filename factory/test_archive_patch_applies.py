"""RM-109: an archived patch is proven to apply before the job's copy may be deleted. Git settings cannot change what
changes.patch holds, and a patch that is empty for a changed copy, or does not apply to the archived HEAD, is refused.

Run from anywhere: python factory/test_archive_patch_applies.py
Needs git. No network, token, gh, claude or docker: docker mode uses a stand-in for the archive run's output.
"""

import itertools
import json
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import archive  # noqa: E402
from testgit import run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-archive-patch-"))
os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
                  GIT_COMMITTER_EMAIL="t@example.test", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
for name in archive.SECRET_ENV:  # a real token in the environment could make an archive look like a leak
    os.environ.pop(name, None)
BASE = {".gitattributes": b"conv.txt diff=conv\n", "a.txt": b"one\ntwo\nthree\nfour\nfive\nsix\nseven\neight\n",
        "conv.txt": b"abc\n", "crlf.txt": b"one\r\ntwo\r\n", "data.bin": b"\x00\x01\x02", "gone.txt": b"bye\n"}
EDIT = {"a.txt": b"one\ntwo\nthree\nfour\nnew\nfive\nsix\nseven\neight\n", "conv.txt": b"abd\n",
        "crlf.txt": b"one\r\nTWO\r\n", "data.bin": b"\x00\xff\x02\x03"}
COUNT = itertools.count()


def git(cwd, *args):
    return run_git(["git", "-C", cwd, *args]).stdout


def make(**config):
    """(job folder, engine repo, worktree) with BASE committed on main and `config` set after that."""
    tmp = TMP / str(next(COUNT))
    repo, wt = tmp / "repo", tmp / "001-job"
    run_git(["git", "init", "-q", "-b", "main", repo])
    for name, data in BASE.items():
        (repo / name).write_bytes(data)
    git(repo, "add", ".")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "worktree", "add", "-q", "-b", "factory/001-job", wt, "main")
    for key, value in config.items():
        git(repo, "config", key.replace("_", "."), value)
    return tmp / "jobs" / "001-job", repo, wt


def edit(wt):
    for name, data in EDIT.items():
        (wt / name).write_bytes(data)
    (wt / "gone.txt").unlink()
    git(wt, "update-index", "--cacheinfo", f"160000,{'2' * 40},sub")


def run(d, repo, wt, docker=False):
    return archive.archive_unmerged(d, repo, wt, "factory/001-job", base="main", docker=docker)


def refused(d, repo, wt, *words, docker=False, never="\0"):
    try:
        out = run(d, repo, wt, docker)
    except RuntimeError as e:
        assert all(w in str(e) for w in words) and never not in str(e), e
        assert not (d / "archive").exists() and wt.is_dir()
        return
    raise AssertionError(f"not refused: {out and (out / 'manifest.json').read_text()}")  # None: nothing to archive


def restores(d, out):
    """The patch applies to the archived HEAD in a fresh clone of the bundle and gives back the exact edits."""
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["patch"] == "changes.patch", manifest
    fresh = d.parent / "fresh"
    run_git(["git", "clone", "-q", out / "bundle.bundle", fresh])
    git(fresh, "checkout", "-q", "--detach", manifest["head_sha"])
    git(fresh, "apply", "--index", out / "changes.patch")
    for name, data in EDIT.items():
        assert (fresh / name).read_bytes() == data, name
    assert not (fresh / "gone.txt").exists()
    assert "2" * 40 in git(fresh, "ls-files", "-s", "sub")


def test_git_settings_do_not_change_the_patch():
    d, repo, wt = make()
    edit(wt)
    restores(d, run(d, repo, wt))
    failed = []
    for key, value in (("diff.external", "true"), ("diff.conv.textconv", "wc -c"), ("color.ui", "always"),
                       ("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.context", "0"),
                       ("diff.submodule", "log"), ("diff.ignoreSubmodules", "all")):
        d = d.parents[1] / key / "001-job"
        git(repo, "config", key, value)
        try:
            restores(d, run(d, repo, wt))
        except (AssertionError, RuntimeError) as e:  # every setting is tried, so one run shows them all
            failed.append(f"{key}={value}: {str(e)[-300:]}")
        git(repo, "config", "--unset", key)
    assert not failed, "\n".join(failed)


def test_a_clean_copys_commits_patch_ignores_git_settings():
    d, repo, wt = make(diff_external="true")
    edit(wt)
    git(wt, "commit", "-q", "-a", "-m", "work")
    patch = run(d, repo, wt) / "changes.patch"
    assert patch.is_file()
    git(repo, "apply", "--check", "--cached", patch)  # the engine repo is on main, the base


def test_a_tracked_change_with_an_empty_patch_is_refused_until_it_is_undone():
    def staged_then_undone(wt):
        (wt / "a.txt").write_bytes(EDIT["a.txt"])
        git(wt, "add", "a.txt")
        (wt / "a.txt").write_bytes(BASE["a.txt"])

    def line_endings_only(wt):
        (wt / "a.txt").write_bytes(BASE["a.txt"].replace(b"\n", b"\r\n"))

    for change, config in ((staged_then_undone, {}), (line_endings_only, {"core_autocrlf": "true"})):
        d, repo, wt = make(**config)
        change(wt)
        assert "a.txt" in git(wt, "status", "--porcelain"), change.__name__
        refused(d, repo, wt, "line endings", "staged and then undone", "git diff --no-ext-diff --no-textconv HEAD",
                "Only when neither diff shows anything worth keeping, run git restore --staged --worktree .")
        git(wt, "restore", "--staged", "--worktree", ".")  # what the message says to do
        assert run(d, repo, wt) is None, change.__name__


def test_work_inside_a_submodule_is_refused_until_it_is_moved_out():
    for config, also in (({}, None), ({}, "a.txt"), ({"diff_ignoreSubmodules": "all"}, None),
                         ({"status_showUntrackedFiles": "no"}, None)):
        d, repo, wt = make(**config)
        run_git(["git", "init", "-q", wt / "sub"])
        git(wt / "sub", "commit", "-q", "--allow-empty", "-m", "sub")
        for key, value in config.items():  # the submodule's own config is read too
            git(wt / "sub", "config", key.replace("_", "."), value)
        git(wt, "add", "sub")
        git(wt, "commit", "-q", "-m", "move sub")
        (wt / "sub" / "new.txt").write_bytes(b"work\n")
        if also:  # the patch is not empty, but it still cannot hold the submodule's own file
            (wt / also).write_bytes(EDIT[also])
        refused(d, repo, wt, "submodule sub ", "push", "move")
        (wt / "sub" / "new.txt").rename(d.parents[1] / "new.txt")  # what the message says to do
        assert run(d, repo, wt), (config, also)


def test_files_in_a_submodule_folder_that_is_not_a_checkout_are_refused():
    d, repo, wt = make()
    assert run(d, repo, wt) is None  # an empty folder holds nothing to lose
    (wt / "sub" / "new.txt").write_bytes(b"work\n")
    assert not git(wt, "status", "--porcelain"), "git shows the file now, so the check may not be needed"
    refused(d, repo, wt, "submodule sub ", "Move")
    for broken in (lambda p: p.write_bytes(b"gitdir: gone\n"), lambda p: (p.unlink(), p.mkdir())):
        broken(wt / "sub" / ".git")  # its repository is gone: git status itself fails
        refused(d, repo, wt, "git status failed")


def test_an_unstaged_submodule_move_is_seen_when_git_is_set_to_ignore_it():
    d, repo, wt = make(diff_ignoreSubmodules="all")
    run_git(["git", "init", "-q", wt / "sub"])
    git(wt / "sub", "commit", "-q", "--allow-empty", "-m", "sub")
    out = run(d, repo, wt)
    assert out and git(wt / "sub", "rev-parse", "HEAD").strip() in (out / "changes.patch").read_text()


def test_untracked_files_alone_still_archive():
    d, repo, wt = make()
    (wt / "notes.txt").write_bytes(b"research\n")
    out = run(d, repo, wt)
    assert json.loads((out / "manifest.json").read_text())["patch"] is None
    assert (out / "untracked" / "notes.txt").read_bytes() == b"research\n"


def docker(status, patch=None, **config):
    """archive_unmerged's arguments with a stand-in archive run: `status` and `patch` (None: a good one) are what the
    run wrote. The clone is a bare folder, so any git run in it would fail."""
    d, repo, wt = make(**config)
    edit(wt)
    out = d.parent / "run" / "out"
    out.mkdir(parents=True)
    git(wt, "bundle", "create", "-q", out / "bundle.bundle", "factory/001-job")
    git(wt, "diff", "--binary", f"--output={out / 'changes.patch'}", "HEAD")
    if patch is not None:
        (out / "changes.patch").write_bytes(patch)
    (out / "status").write_bytes(status)
    (out / "head").write_text(git(wt, "rev-parse", "HEAD"))
    (out / "untracked.tar").write_bytes(b"")
    git(repo, "worktree", "remove", "--force", wt)
    wt.mkdir()
    archive.proc.git_run = lambda role, job: (out.parent / "in", out)
    return d, repo, wt


def test_docker_mode_refuses_an_empty_or_broken_patch_and_keeps_a_good_one():
    proc = archive.proc
    saved = proc.git_run, proc.run_command, proc.wait_tail
    proc.run_command = lambda *a, **k: types.SimpleNamespace(returncode=0)
    proc.wait_tail = lambda p, timeout=None: b""
    try:
        # The clone's git config is agent-written, so no message may send a person to run git in it on the host.
        unsafe = "do not run git in the copy on this machine", "inside a job container"
        refused(*docker(b" M a.txt\n", b""), "line endings", "diff setting", *unsafe, docker=True, never="git restore")
        dirty = f"--- a/sub\n+++ b/sub\n@@ -1 +1 @@\n-Subproject commit {'1' * 40}\n+Subproject commit {'1' * 40}-dirty\n"
        refused(*docker(b" M sub\n", f"diff --git a/sub b/sub\n{dirty}".encode()), "submodule sub ", *unsafe,
                docker=True)
        refused(*docker(b" M a.txt\n", b"\x1b[1mdiff --git a/a.txt b/a.txt\x1b[m\n"), "does not apply", docker=True)
        # With no context lines git apply can put a line in the wrong place and still report success.
        refused(*docker(b" M a.txt\n", diff_context="0"), "other contents", *unsafe, docker=True)
        d, repo, wt = docker(b" M a.txt\n")
        objects = git(repo, "cat-file", "--batch-all-objects", "--batch-check")
        index = (repo / ".git" / "index").read_bytes()
        restores(d, run(d, repo, wt, docker=True))
        assert (repo / ".git" / "index").read_bytes() == index, "the check used the engine's own index"
        assert git(repo, "cat-file", "--batch-all-objects", "--batch-check") == objects, "the check left objects behind"
        d, repo, wt = docker(b"?? notes.txt\n", b"")
        assert json.loads((run(d, repo, wt, docker=True) / "manifest.json").read_text())["patch"] is None
    finally:
        proc.git_run, proc.run_command, proc.wait_tail = saved


if __name__ == "__main__":
    failures = 0
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                try:
                    fn()
                    print(f"ok  {name}")
                except (AssertionError, RuntimeError) as e:
                    failures += 1
                    print(f"FAIL {name}: {e}")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(f"{failures} failed" if failures else print("all passed"))
