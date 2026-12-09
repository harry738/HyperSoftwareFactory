"""Zero-Lost-Work archival for unmerged job branches and dirty worktrees (RM-109)."""

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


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


def archive_unmerged(job_dir, repo, worktree, branch, base=None):
    """Atomically archive unmerged commits, dirty binary/text diffs, and untracked files under `<job_dir>/archive/`
    before cleanup. Returns the archive Path when anything was archived, or None when already clean and merged.
    Fails closed (raises ValueError/RuntimeError) on symlinked paths or any git/copy failure."""
    job_dir = Path(job_dir)
    if _link(job_dir):
        raise ValueError(f"{job_dir} is a symlink")
    archive_dir = job_dir / "archive"
    if _link(archive_dir) or (archive_dir.exists() and not archive_dir.is_dir()):
        raise ValueError(f"{archive_dir} is a link or not a directory")
    if branch and str(branch).startswith("-"):
        raise ValueError(f"invalid branch name: {branch!r}")

    wt = Path(worktree) if worktree else None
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

        if not archive_dir.exists():
            os.replace(tmp_dir, archive_dir)
        else:
            if (archive_dir / "untracked").exists():
                shutil.rmtree(archive_dir / "untracked")
            for item in tmp_dir.iterdir():
                if item.name != "manifest.json":
                    os.replace(item, archive_dir / item.name)
            os.replace(tmp_dir / "manifest.json", archive_dir / "manifest.json")
            shutil.rmtree(tmp_dir, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    return archive_dir
