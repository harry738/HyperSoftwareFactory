"""Remove merged jobs' working copies in the background (RM-083).

`job advance <id> merged` leaves the job's working copy (its git worktree, or in docker mode its own clone) on disk,
so the merge does not wait on a large delete. `factory run` calls start() first, which deletes them in a thread
while the run goes on. Only a job whose job.json says `merged` is touched, and only a folder strictly inside the
project's worktrees area: a path outside it, the area itself, or a path with a link (symlink or junction) on the
way is refused, never followed. A refusal or a failed delete is a row in the jobs folder's events.jsonl and never
fails the run. The job folder (job.json, logs, evidence) is never touched. Before a delete, archive.archive_unmerged
saves the copy's unmerged commits and uncommitted files under jobs/<job>/archive/ (RM-109); if that fails, nothing is
deleted. In docker mode no copy is deleted until that archive is built for a clone.
"""

import json
import os
import subprocess
import threading
import time
from pathlib import Path

import archive
import proc

SWEPT = "archive.swept"  # in jobs/<job>/: the copy was archived and its delete began
DOCKER_REFUSAL = "docker archive not built"  # ponytail: slice 4 of RM-109 archives a docker clone; until then, refuse


def _link(p):
    return os.path.islink(p) or getattr(os.path, "isjunction", lambda _: False)(p)


def refusal(path, area):
    """Why `path` may not be deleted as a working copy in `area`, or None when it may."""
    if ".." in Path(path).parts:  # abspath folds `link/..` away, but the delete would follow the link: refuse
        return "a '..' in the path"
    path, area = Path(os.path.abspath(path)), Path(os.path.abspath(area))
    norm = lambda p: os.path.normcase(str(p))
    if norm(area) not in {norm(p) for p in path.parents}:
        return "outside the worktrees area"
    p = path
    while norm(p) != norm(area):  # every step from the copy up to the area, the copy itself first
        if _link(p):
            return f"a link on the way: {p}"
        p = p.parent
    if _link(area):
        return "the worktrees area is a link"
    real, real_area = Path(os.path.realpath(path)), Path(os.path.realpath(area))
    if norm(real_area) not in {norm(p) for p in real.parents}:
        return "resolves outside the worktrees area"
    return None


def _event(jobs, job, result, path, why):
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "job": job.get("id"), "issue": job.get("issue"),
           "type": "cleanup", "result": result, "path": str(path), "why": why,
           "policy_id": os.environ.get("FACTORY_POLICY"), "hsf": proc.hsf()}  # the run's policy id, as on every row
    with (jobs / "events.lock").open("w") as held:  # the lock factory/bin/job takes for the same file
        proc.lock(held)
        with (jobs / "events.jsonl").open("a") as f:
            f.write(json.dumps(row) + "\n")


def _has_branch(repo, branch):
    return subprocess.run(["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
                          cwd=repo, capture_output=True).returncode == 0


def _has_worktree(repo, path):
    r = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=repo, capture_output=True, text=True)
    if r.returncode != 0:
        return False
    target = os.path.normcase(os.path.realpath(path))
    return any(
        line == "prunable" or line.startswith("prunable ")
        or (line.startswith("worktree ") and os.path.normcase(os.path.realpath(line[9:])) == target)
        for line in r.stdout.splitlines()
    )


def _git_cleanup(jobs, job, path, repo):
    branch = job.get("branch") or ""
    if not (repo and branch and not branch.startswith("-")):
        return
    need_prune = _has_worktree(repo, path)
    need_branch = _has_branch(repo, branch)
    if not (need_prune or need_branch):
        return
    cmds = (["worktree", "prune"],) if need_prune else ()
    if need_branch:
        cmds = (*cmds, ["branch", "-D", branch])
    for cmd in cmds:
        r = subprocess.run(["git", *cmd], cwd=repo, capture_output=True, text=True)
        if r.returncode != 0:
            msg = (r.stderr or r.stdout or f"git {cmd[0]} exited {r.returncode}").strip()
            _event(jobs, job, "failed", path, f"git {' '.join(cmd)}: {msg}")
            return


def _docker():
    """True in docker mode, or when the mode cannot be read: fail closed, delete nothing."""
    try:
        return proc.runner() == "docker"
    except (Exception, SystemExit):  # proc.runner() exits on a bad config.json; sweep never raises
        return True


def _archived(jobs, job, job_dir, path, repo):
    """Archive the job's unsaved work before anything is deleted (RM-109). False, with a refused row, if it failed."""
    try:
        archive.archive_unmerged(job_dir, repo, path, job.get("branch") or "")
        return True
    except Exception as e:  # fail closed: the copy and the branch stay
        _event(jobs, job, "refused", path, f"archive failed: {e}")
        return False


def sweep(jobs, area, repo=None):
    """Delete the working copy of every merged job in `jobs` whose copy is still there. Returns the ids removed.
    With `repo` (local mode), git's record of the worktree and the job's branch go too. Each copy (or, with the copy
    gone, the branch) is archived first; a failed archive keeps both. Docker mode deletes no copy yet. Never raises."""
    jobs, removed = Path(jobs), []
    for f in sorted(jobs.glob("*/job.json")) if jobs.is_dir() else []:
        try:
            job = json.loads(f.read_text(encoding="utf-8"))
            if job.get("stage") != "merged" or not job.get("worktree"):
                continue
            path = Path(job["worktree"])
            gone = not (path.exists() or _link(path))
            if not gone and _docker():  # no git in an agent-written clone until slice 4 (RM-109)
                _event(jobs, job, "refused", path, f"archive failed: {DOCKER_REFUSAL}")
                continue
            if gone:
                if _archived(jobs, job, f.parent, path, repo):  # the branch alone, from repo
                    _git_cleanup(jobs, job, path, repo)
                continue
            why = refusal(path, area)
            if why:
                _event(jobs, job, "refused", path, why)
                continue
            swept = f.parent / SWEPT
            # a delete cut short (a held file, or the run ending) can leave the copy without its .git: the marker,
            # written only after a good archive, lets this sweep finish that delete instead of refusing it forever
            resume = swept.is_file() and not _link(swept) and not (path / ".git").exists()
            if not resume and not _archived(jobs, job, f.parent, path, repo):
                continue
            swept.write_text(str(path), encoding="utf-8")
            proc.remove_tree(path)
            if path.exists():
                _event(jobs, job, "failed", path, "the folder is still there (a file may be held open)")
                continue
            removed.append(job["id"])
            _git_cleanup(jobs, job, path, repo)
        except Exception as e:  # a removal problem is logged, never fails the run
            try:
                _event(jobs, {"id": f.parent.name}, "failed", f.parent, f"{type(e).__name__}: {e}")
            except Exception:
                pass
    return removed


def start(jobs, area, repo=None):
    """Run sweep in a background thread and return it. ponytail: a daemon thread, so a run that ends first cuts the
    delete short; the next run's sweep finishes it."""
    t = threading.Thread(target=sweep, args=(jobs, area, repo), name="cleanup", daemon=True)
    t.start()
    return t
