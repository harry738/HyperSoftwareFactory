"""Zero-Lost-Work archival for unmerged job branches and dirty worktrees (RM-109)."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import proc

ARCHIVE_TIMEOUT = 600  # seconds: an agent-written fsmonitor or diff driver runs in the archive run and may hang it

def _link(p):
    return os.path.islink(p) or getattr(os.path, "isjunction", lambda _: False)(p)


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True)


def _resolve_base(cwd, base):
    candidates = [base] if base else ["origin/main", "main"]
    for ref in candidates:
        if ref and not ref.startswith("-") and _git(cwd, "rev-parse", "--verify", ref).returncode == 0:
            return ref
    return None


def _safe_untracked_src(wt, rel):
    rel_path = Path(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        raise ValueError(f"unsafe untracked path: {rel!r}")
    wt_abs = Path(os.path.abspath(wt))
    cur = wt_abs
    for part in rel_path.parts:
        cur = cur / part
        if _link(cur):
            raise ValueError(f"symlink in untracked path: {cur}")
    if os.path.normcase(str(wt_abs.resolve())) not in {
        os.path.normcase(str(p)) for p in cur.resolve().parents
    }:
        raise ValueError(f"untracked path escapes worktree: {rel!r}")
    if not cur.is_file():
        raise ValueError(f"untracked path is not a regular file: {cur}")
    return cur


def archive_unmerged(job_dir, repo, worktree, branch, base=None, docker=False):
    """Atomically archive unmerged commits, dirty binary/text diffs, and untracked files under `<job_dir>/archive/`
    before cleanup. Returns the archive Path when anything was archived, or None when already clean and merged.
    Fails closed (raises ValueError/RuntimeError) on symlinked paths or any git/copy failure. With `docker` and the
    copy there, the copy is a job's clone: it is read only through the fixed archive run (_docker_archive)."""
    job_dir = Path(job_dir)
    if _link(job_dir):
        raise ValueError(f"{job_dir} is a symlink")
    archive_dir = job_dir / "archive"
    if _link(archive_dir) or (archive_dir.exists() and not archive_dir.is_dir()):
        raise ValueError(f"{archive_dir} is a link or not a directory")
    if branch and str(branch).startswith("-"):
        raise ValueError(f"invalid branch name: {branch!r}")

    wt = Path(worktree) if worktree else None
    if docker and wt and (wt.exists() or _link(wt)):
        return _docker_archive(job_dir, archive_dir, repo, wt, branch, base)
    # None only after a full inspection (slice 2): an existing copy is a git checkout whose HEAD resolves, or this
    # raises; it never falls back to `repo` and the branch, which would ignore the folder's own files.
    wt_git = bool(wt and (wt.exists() or _link(wt)))
    if wt_git and not (wt.is_dir() and (wt / ".git").exists()):
        raise RuntimeError(f"{wt} is not a git checkout")
    repo_path = Path(repo) if repo else None
    repo_git = bool(repo_path and repo_path.is_dir() and (repo_path / ".git").exists())
    cwd = wt if wt_git else (repo_path if repo_git else None)
    if cwd is None:
        return None

    target = "HEAD" if wt_git else branch
    if not target:
        return None
    head_res = _git(cwd, "rev-parse", "--verify", target)
    head_sha = head_res.stdout.decode("utf-8", errors="replace").strip() if head_res.returncode == 0 else ""
    if wt_git and not head_sha:
        raise RuntimeError(f"git rev-parse HEAD failed in {wt}: {head_res.stderr.decode('utf-8', errors='replace').strip()}")
    if wt_git:  # an empty or broken .git sends git up to a parent repo: the copy must be its own top level
        top = _git(wt, "rev-parse", "--show-toplevel")
        real = lambda p: os.path.normcase(os.path.realpath(p))
        if top.returncode != 0 or real(top.stdout.decode("utf-8", errors="replace").strip()) != real(wt):
            raise RuntimeError(f"{wt} is not a git checkout")

    base_ref = _resolve_base(cwd, base)
    unmerged = 0
    if head_sha:
        if base_ref:
            cnt = _git(cwd, "rev-list", "--count", f"{base_ref}..{target}")
            if cnt.returncode != 0:
                raise RuntimeError(f"git rev-list failed: {cnt.stderr.decode('utf-8', errors='replace').strip()}")
            unmerged = int(cnt.stdout.decode("utf-8", errors="replace").strip() or "0")
        else:
            unmerged = 1

    status_out, untracked = "", []
    if wt_git:
        st_res = _git(wt, "status", "--porcelain")
        if st_res.returncode != 0:
            raise RuntimeError(f"git status failed: {st_res.stderr.decode('utf-8', errors='replace').strip()}")
        status_out = st_res.stdout.decode("utf-8", errors="replace").strip()
        ls_res = _git(wt, "ls-files", "--others", "--exclude-standard", "-z")
        if ls_res.returncode != 0:
            raise RuntimeError(f"git ls-files failed: {ls_res.stderr.decode('utf-8', errors='replace').strip()}")
        untracked = [p for p in ls_res.stdout.decode("utf-8", errors="surrogateescape").split("\0") if p]

    if unmerged == 0 and not status_out and not untracked:
        return None

    job_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=".archive-", dir=str(job_dir)))
    try:
        bundle_name = None
        if head_sha:
            bundle_path = tmp_dir / "bundle.bundle"
            b_res = _git(cwd, "bundle", "create", str(bundle_path), target)
            if b_res.returncode != 0 or not bundle_path.is_file():
                raise RuntimeError(f"git bundle create failed: {b_res.stderr.decode('utf-8', errors='replace').strip()}")
            bundle_name = bundle_path.name

        patch_name = None
        if wt_git and status_out:
            diff_args = ("diff", "--binary", "HEAD") if head_sha else ("diff", "--binary")
            d_res = _git(wt, *diff_args)
        elif head_sha and base_ref:
            d_res = _git(cwd, "diff", "--binary", f"{base_ref}...{target}")
        else:
            d_res = None
        if d_res is not None:
            if d_res.returncode != 0:
                raise RuntimeError(f"git diff failed: {d_res.stderr.decode('utf-8', errors='replace').strip()}")
            if d_res.stdout:
                patch_path = tmp_dir / "changes.patch"
                patch_path.write_bytes(d_res.stdout)
                patch_name = patch_path.name

        for rel in untracked:
            src = _safe_untracked_src(wt, rel)
            dst = tmp_dir / "untracked" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

        try:
            record = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
            record = record if isinstance(record, dict) else {}
        except (OSError, ValueError):
            record = {}
        manifest = {
            "job": job_dir.name,
            "issue": record.get("issue"),
            "pr": record.get("pr"),
            "stage": record.get("stage"),
            "branch": branch or "",
            "head_sha": head_sha,
            "base": base_ref or "",
            "unmerged_commits": unmerged,
            "dirty": bool(status_out or untracked),
            "status": status_out.splitlines() if status_out else [],
            "untracked": untracked,
            "bundle": bundle_name,
            "patch": patch_name,
            "archived_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (tmp_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        _publish(tmp_dir, archive_dir)
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    return archive_dir


def _publish(tmp_dir, archive_dir):
    """Move a finished temp folder into place as archive/, the manifest last."""
    if not archive_dir.exists():
        os.replace(tmp_dir, archive_dir)
        return
    if (archive_dir / "untracked").exists():
        shutil.rmtree(archive_dir / "untracked")
    for item in tmp_dir.iterdir():
        if item.name != "manifest.json":
            os.replace(item, archive_dir / item.name)
    os.replace(tmp_dir / "manifest.json", archive_dir / "manifest.json")
    shutil.rmtree(tmp_dir, ignore_errors=True)


def _docker_archive(job_dir, archive_dir, repo, wt, branch, base):
    """docker mode (RM-109 slice 4): archive a job's clone without running git in it. The launcher's fixed archive
    run (proc.git_command) writes five files to its /out; they are read with size limits and no links, the bundle is
    checked (proc.check_bundle, which stores its objects in the engine's clone) and set as refs/hsf-archive/<job>
    there, and "unmerged" is counted there, on control. Any failure raises RuntimeError; nothing is deleted here."""
    job = job_dir.name
    if wt.name != job:  # the launcher mounts worktrees/<job> as /work, whatever job.json says
        raise RuntimeError(f"{wt} is not the clone of job {job}")
    repo = Path(repo) if repo else None
    if not (repo and (repo / ".git").exists()):
        raise RuntimeError("no engine clone to check the archive in")
    try:  # layout() and run_command exit on a bad setup: a failure here is an archive failure, never a crash
        _, out = proc.git_run("archive", job)
        p = proc.run_command("git", job, proc.git_command("archive", job), str(repo), stage="archive",
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except SystemExit as e:
        raise RuntimeError(f"the archive run could not start: {e}") from None
    try:
        try:  # agent-written git config in the clone can print without limit: only the output's tail is kept
            said = proc.wait_tail(p, timeout=ARCHIVE_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"the archive run took over {ARCHIVE_TIMEOUT}s and was stopped") from None
        if p.returncode != 0:
            said = said.decode("utf-8", "replace").strip()[-2000:]
            raise RuntimeError(f"the archive run failed with exit {p.returncode}: {said}")
        def read(name, limit=proc.BUNDLE_LIMIT):  # one large file in memory at a time: each is read when it is used
            data = proc.read_output(out, name, limit)
            if data is None:
                raise RuntimeError(f"the archive run wrote no {name}, a link, or one over its size limit")
            return data
        files = {"bundle.bundle": read("bundle.bundle"), "status": read("status", proc.OUTPUT_LIMIT),
                 "head": read("head", proc.OUTPUT_LIMIT)}
        head_sha = files["head"].decode("utf-8", "replace").strip()
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head_sha):
            raise RuntimeError(f"the archive run's head is not a full SHA: {head_sha[:80]!r}")
        try:
            sha = proc.check_bundle(files["bundle.bundle"], f"refs/heads/factory/{job}", repo, name="bundle.bundle")
        except ValueError as e:
            raise RuntimeError(str(e)) from None
        if sha != head_sha:
            raise RuntimeError(f"bundle.bundle carries {sha}, not HEAD {head_sha}")
        status_out = files["status"].decode("utf-8", "replace").strip()
        lines = status_out.splitlines() if status_out else []
        temp_ref = f"refs/hsf-archive/{job}"
        if _git(repo, "update-ref", temp_ref, sha).returncode != 0:
            raise RuntimeError(f"git update-ref {temp_ref} failed")
        try:
            # The engine's branch (set by import_commits) may hold commits the clone has since dropped (a reset or
            # rewrite); the caller deletes that branch, so refuse unless the archived HEAD contains it.
            if branch and _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
                if _git(repo, "merge-base", "--is-ancestor", f"refs/heads/{branch}", sha).returncode != 0:
                    raise RuntimeError(f"the engine's branch {branch} has commits the clone does not")
            base_ref = _resolve_base(repo, base)
            unmerged = 1
            if base_ref:
                cnt = _git(repo, "rev-list", "--count", f"{base_ref}..{temp_ref}")
                if cnt.returncode != 0:
                    raise RuntimeError(f"git rev-list failed: {cnt.stderr.decode('utf-8', errors='replace').strip()}")
                unmerged = int(cnt.stdout.decode("utf-8", errors="replace").strip() or "0")
            if unmerged == 0 and not lines:
                return None
            patch = read("changes.patch") if lines else b""
            if not lines:  # a clean copy: the commits' changes, from the engine's own clone
                patch = b""
                if base_ref:
                    d_res = _git(repo, "diff", "--binary", f"{base_ref}...{sha}")
                    if d_res.returncode != 0:
                        raise RuntimeError(f"git diff failed: {d_res.stderr.decode('utf-8', errors='replace').strip()}")
                    patch = d_res.stdout
            job_dir.mkdir(parents=True, exist_ok=True)
            tmp_dir = Path(tempfile.mkdtemp(prefix=".archive-", dir=str(job_dir)))
            try:
                (tmp_dir / "bundle.bundle").write_bytes(files.pop("bundle.bundle"))
                if patch:
                    (tmp_dir / "changes.patch").write_bytes(patch)
                patch_name, patch = ("changes.patch" if patch else None), None
                (tmp_dir / "untracked.tar").write_bytes(read("untracked.tar"))  # stored as read, never opened here
                record = _record(job_dir)
                manifest = {
                    "job": job, "issue": record.get("issue"), "pr": record.get("pr"), "stage": record.get("stage"),
                    "branch": branch or "", "head_sha": head_sha, "base": base_ref or "", "unmerged_commits": unmerged,
                    "dirty": bool(lines), "status": lines,
                    # ponytail: porcelain v1 C-quotes unusual names; slice 5's manifest v2 can normalise them
                    "untracked": [line[3:] for line in lines if line.startswith("?? ")],
                    "bundle": "bundle.bundle", "patch": patch_name,
                    "archived_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
                (tmp_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
                _publish(tmp_dir, archive_dir)
            except BaseException:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                raise
            return archive_dir
        finally:
            _git(repo, "update-ref", "-d", temp_ref)
    finally:
        proc.remove_tree(out.parent)  # up to 1.5 GB of what the run wrote, already copied or refused


def _record(job_dir):
    try:
        record = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}
