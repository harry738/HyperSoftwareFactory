"""Zero-Lost-Work archival for unmerged job branches and dirty worktrees (RM-109)."""

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path

import proc

ARCHIVE_TIMEOUT = 600  # seconds: an agent-written fsmonitor or diff driver runs in the archive run and may hang it
# One copy of the token pattern: factory/bin/job binds both names to these for publishable() (RM-109 slice 5).
SECRET_ENV = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")
SECRET = re.compile(r"(gh[pousr]_|github_pat_|sk-ant-)[A-Za-z0-9_-]{8,}")
SECRET_BYTES = re.compile(SECRET.pattern.encode())
CHUNK = 1 << 20
# Every setting that changes a patch's form is fixed here, so git config or attributes cannot empty or break it.
UNTRACKED = ("-c", "status.showUntrackedFiles=normal")  # -c, not an option of status: only -c reaches submodules
DIFF = (*UNTRACKED, "diff", "--binary", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/",
        "--dst-prefix=b/", "--unified=3", "--submodule=short", "--ignore-submodules=none")
DIRTY_SUBMODULE = re.compile(rb"\+Subproject commit [0-9a-f]+-dirty\s*")  # git's mark for files a patch cannot hold
NEW_BLOB = re.compile(rb"index [0-9a-f]+\.\.([0-9a-f]+)( \d+)?\s*")  # a patch's own record of a file's new contents


def _stamp():
    """The previous/<stamp> name: UTC, no colons. A seam so a test can force two archives into one second."""
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def _link(p):
    return os.path.islink(p) or getattr(os.path, "isjunction", lambda _: False)(p)


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True)


def _check_patch(repo, head_sha, status, patch, docker=False):
    """Raise unless `patch` (a path; missing or empty: no changes) can stand in for the copy's uncommitted changes: not
    empty while `status` lists a tracked change, no uncommitted files inside a submodule, and it applies to head_sha and
    gives the contents it records. Checked with a temporary index and object folder, so `repo` gains nothing. With
    `docker` the message never sends a person to run git in the clone."""
    unsafe = ("The copy's git config is written by the job's agent and can run its code, so do not run git in the copy on "
              "this machine. Read the files without git and copy out what you need. Undo the change only after that, "
              "with git inside a job container, then retry")
    if not (patch.is_file() and patch.stat().st_size):
        if all(line.startswith("?? ") for line in status):
            return
        why = ("git status lists changed tracked files but their patch is empty. The change is only in line endings, or was "
               "staged and then undone")
        if docker:
            raise RuntimeError(f"{why}, or is inside a submodule, or a git diff setting in the copy hides it. {unsafe}")
        raise RuntimeError(
            f"{why}. In the copy, run git diff --no-ext-diff --no-textconv HEAD, then the same with --cached (what is "
            "staged), and commit what you need. Only when neither diff shows anything worth keeping, run git restore "
            "--staged --worktree . there and retry")
    name, expected = b"", []
    with patch.open("rb") as f:
        for line in f:
            if line.startswith(b"+++ "):
                name = line[4:].strip()
            elif blob := NEW_BLOB.fullmatch(line):
                expected.append(blob[1])
            elif DIRTY_SUBMODULE.fullmatch(line):
                raise RuntimeError(
                    f"submodule {name.decode('utf-8', 'replace').removeprefix('b/')} has uncommitted or untracked files, "
                    "which a patch cannot hold. " + (unsafe if docker else "In the submodule, commit and push them, or move "
                                                     "them out of the copy, then retry"))
    with tempfile.TemporaryDirectory(prefix="factory-index-") as d:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}
        for args in (["rev-parse", "--path-format=absolute", "--git-path", "objects"], ["read-tree", head_sha],
                     ["apply", "--cached", "--whitespace=nowarn", str(patch.resolve())],
                     ["diff-index", "--cached", "--no-renames", "--no-abbrev", "--ignore-submodules=none", head_sha]):
            r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=env)
            if r.returncode != 0:
                raise RuntimeError(f"changes.patch does not apply to {head_sha}: git {args[0]}: "
                                   + r.stderr.decode("utf-8", errors="replace").strip()[-2000:])
            if args[0] == "rev-parse":
                env |= {"GIT_ALTERNATE_OBJECT_DIRECTORIES": os.fsdecode(r.stdout).strip(), "GIT_OBJECT_DIRECTORY": d}
    # git apply can put a hunk with too little context in the wrong place and still exit 0, so compare the results.
    blobs = [line.split()[3] for line in r.stdout.splitlines()]
    for want in expected:
        if not want.strip(b"0"):  # a deleted file
            continue
        got = next((b for b in blobs if b.startswith(want)), None)
        if got is None:
            raise RuntimeError(f"changes.patch applies to {head_sha} but gives other contents than the copy's: a git diff "
                               "setting, such as diff.context=0, changed it. " + (unsafe if docker else "Commit the work "
                                                                                  "in the copy, then retry"))
        blobs.remove(got)


def _check_submodule_folders(wt):
    """Raise if a submodule's folder holds files but is not a checkout: git status and git diff never look in it."""
    ls = _git(wt, "ls-files", "--stage", "-z")
    if ls.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {ls.stderr.decode('utf-8', errors='replace').strip()}")
    for entry in ls.stdout.split(b"\0"):
        if entry.startswith(b"160000 "):
            name = os.fsdecode(entry.split(b"\t", 1)[1])
            sub = wt / name
            if sub.is_dir() and any(sub.iterdir()) and not (sub / ".git").exists():  # git status fails on a broken .git
                raise RuntimeError(f"submodule {name} is not checked out but its folder holds files, which git does not "
                                   "see. Move them out of the copy, then retry")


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
    before cleanup. Returns the archive Path when one is there after the call (just written, or an identical one left
    alone), or None when the copy is clean and its commits landed. Fails closed (raises ValueError/RuntimeError) on
    symlinked paths, a likely secret, a branch with unlanded commits the copy's HEAD lacks, or any git/copy failure.
    With `docker` and the copy there, the copy is a job's clone: it is read only through the fixed archive run
    (_docker_archive). The whole call holds jobs/<job>/archive.lock.
    An earlier archive is never overwritten: a different one moves it to archive/previous/<stamp>/ (manifest v2, 4.2)."""
    job_dir = Path(job_dir)
    if _link(job_dir):
        raise ValueError(f"{job_dir} is a symlink")
    if branch and str(branch).startswith("-"):
        raise ValueError(f"invalid branch name: {branch!r}")
    job_dir.mkdir(parents=True, exist_ok=True)
    with _locked(job_dir):
        return _archive(job_dir, repo, worktree, branch, base, docker)


@contextlib.contextmanager
def _locked(job_dir):
    """Hold jobs/<job>/archive.lock (one rule for archive_unmerged and remove): refused if it is a link or not a
    regular file, opened with O_NOFOLLOW where there is one, never truncated, closed on every exit."""
    lock_path = Path(job_dir) / "archive.lock"
    if _link(lock_path) or (os.path.lexists(lock_path) and not lock_path.is_file()):
        raise ValueError(f"{lock_path} is a link or not a regular file")
    fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0))  # never truncates
    with os.fdopen(fd, "w") as held:
        proc.lock(held)
        yield


def _archive(job_dir, repo, worktree, branch, base, docker):
    archive_dir = job_dir / "archive"
    if _link(archive_dir) or (archive_dir.exists() and not archive_dir.is_dir()):
        raise ValueError(f"{archive_dir} is a link or not a directory")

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

    target = "HEAD" if wt_git else branch and f"refs/heads/{branch}"  # in full: a tag can have the same name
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
        # Only HEAD is archived, and the caller deletes the job's branch: refuse when the branch holds commits HEAD
        # does not, unless they landed.
        ref, holder = f"refs/heads/{branch}", repo_path if repo_git else wt
        if (branch and _git(holder, "show-ref", "--verify", "--quiet", ref).returncode == 0
                and _git(holder, "merge-base", "--is-ancestor", ref, head_sha).returncode != 0
                and not _landed(holder, _resolve_base(holder, base), ref)[1]):
            raise RuntimeError(f"branch {branch} has commits this copy's HEAD does not. In {wt}, run "
                               f"`git merge {ref}`, which keeps both, then retry")

    base_ref = _resolve_base(cwd, base)
    unmerged, landed = _landed(cwd, base_ref, target) if head_sha else (0, True)

    status_out, untracked = "", []
    if wt_git:
        _check_submodule_folders(wt)
        st_res = _git(wt, *UNTRACKED, "status", "--porcelain", "--ignore-submodules=none")
        if st_res.returncode != 0:
            raise RuntimeError(f"git status failed: {st_res.stderr.decode('utf-8', errors='replace').strip()}")
        status_out = st_res.stdout.decode("utf-8", errors="replace").strip()
        ls_res = _git(wt, "ls-files", "--others", "--exclude-standard", "-z")
        if ls_res.returncode != 0:
            raise RuntimeError(f"git ls-files failed: {ls_res.stderr.decode('utf-8', errors='replace').strip()}")
        untracked = [p for p in ls_res.stdout.decode("utf-8", errors="surrogateescape").split("\0") if p]

    dirty = bool(status_out or untracked)
    if landed and not dirty:
        return None

    job_bytes, record = _job_json(job_dir)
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
            d_res = _git(wt, *DIFF, head_sha)  # head_sha is set: a copy whose HEAD does not resolve raised above
        elif head_sha and base_ref:
            d_res = _git(cwd, *DIFF, f"{base_ref}...{target}")
        else:
            d_res = None
        if d_res is not None:
            if d_res.returncode != 0:
                raise RuntimeError(f"git diff failed: {d_res.stderr.decode('utf-8', errors='replace').strip()}")
            if d_res.stdout:
                patch_path = tmp_dir / "changes.patch"
                patch_path.write_bytes(d_res.stdout)
                patch_name = patch_path.name
        if status_out:
            _check_patch(repo_path if repo_git else wt, head_sha, status_out.splitlines(), tmp_dir / "changes.patch")

        for rel in untracked:
            src = _safe_untracked_src(wt, rel)
            dst = tmp_dir / "untracked" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

        manifest = {
            "job": job_dir.name,
            "issue": record.get("issue"),
            "pr": record.get("pr"),
            "stage": record.get("stage"),
            "branch": branch or "",
            "head_sha": head_sha,
            "base": base_ref or "",
            "unmerged_commits": unmerged,
            "verdict": _verdict(dirty, record),
            "dirty": dirty,
            "status": status_out.splitlines() if status_out else [],
            "untracked": untracked,
            "bundle": bundle_name,
            "patch": patch_name,
            "archived_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        return _store(archive_dir, tmp_dir, manifest, job_bytes, cwd)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _landed(cwd, base_ref, target):
    """(commits past base, whether they landed). Landed: none past base, or `git cherry` finds each one's patch on base
    (a rebase merge). No base: not landed (slice 1's rule). A failed rev-list or cherry raises. `git cherry` skips merge
    commits, so a branch with one (an evil merge can carry its own edits) never counts as landed."""
    if not base_ref:
        return 1, False
    cnt = _git(cwd, "rev-list", "--count", f"{base_ref}..{target}")
    if cnt.returncode != 0:
        raise RuntimeError(f"git rev-list failed: {cnt.stderr.decode('utf-8', errors='replace').strip()}")
    unmerged = int(cnt.stdout.decode("utf-8", errors="replace").strip() or "0")
    if unmerged == 0:
        return 0, True
    ch = _git(cwd, "cherry", base_ref, target)
    if ch.returncode != 0:
        raise RuntimeError(f"git cherry failed: {ch.stderr.decode('utf-8', errors='replace').strip()}")
    lines = ch.stdout.splitlines()
    return unmerged, len(lines) == unmerged and not any(line.startswith(b"+") for line in lines)


def _verdict(dirty, record):
    if dirty:
        return "dirty"
    return "superseded" if record.get("stage") == "merged" and record.get("pr") else "unmerged"


def _job_json(job_dir):
    """(job.json's bytes or None, its record or {}): one read, so the archive's copy and the manifest agree."""
    path = job_dir / "job.json"
    try:
        data = None if _link(path) else path.read_bytes()
    except OSError:
        data = None
    try:
        record = json.loads(data.decode("utf-8")) if data is not None else {}
    except ValueError:
        record = {}
    return data, record if isinstance(record, dict) else {}


def _store(archive_dir, tmp_dir, manifest, job_bytes, verify_cwd):
    """Finish the temp folder and move it into place, or leave an identical archive alone. In order: the job.json copy,
    `git bundle verify` (in verify_cwd, never a job's clone), the secret check, the compare, the move. The caller
    removes tmp_dir on every exit."""
    if job_bytes is not None:
        (tmp_dir / "job.json").write_bytes(job_bytes)
    bundle = tmp_dir / "bundle.bundle"
    if bundle.is_file():
        v = _git(verify_cwd, "bundle", "verify", "-q", str(bundle))
        if v.returncode != 0:
            raise RuntimeError(f"git bundle verify failed: {v.stderr.decode('utf-8', errors='replace').strip()}")
    if _holds_secret(tmp_dir, manifest):
        raise RuntimeError("archive holds a likely secret")  # never the value: it would land in events.jsonl
    files = _hashes(tmp_dir)
    if _same(archive_dir, manifest["head_sha"], files, bundle, verify_cwd):
        return archive_dir
    manifest = {"version": 2, **manifest, "files": files}
    (tmp_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    _publish(tmp_dir, archive_dir)
    return archive_dir


def _holds_secret(tmp_dir, manifest):
    """True if changes.patch, a file under untracked/, a member of untracked.tar (read with tarfile, never extracted)
    or a stored name matches SECRET or holds a non-empty SECRET_ENV value. Bytes throughout; a bad tar raises, and so
    does a sparse member or members that claim more bytes than the tar holds (a docker run writes the tar: unbounded
    reads would hold archive.lock for days)."""
    needles = [v.encode("utf-8", "surrogateescape") for v in (os.environ.get(n) for n in SECRET_ENV) if v]
    overlap = max([64, *map(len, needles)])

    def hit(stream):
        tail = b""
        while chunk := stream.read(CHUNK):
            window = tail + chunk
            if SECRET_BYTES.search(window) or any(n in window for n in needles):
                return True
            tail = window[-overlap:]
        return False

    names = json.dumps([manifest.get("status"), manifest.get("untracked")], ensure_ascii=False)
    if hit(io.BytesIO(names.encode("utf-8", "surrogateescape"))):
        return True
    for path in [tmp_dir / "changes.patch", *sorted((tmp_dir / "untracked").rglob("*"))]:
        if path.is_file() and not _link(path):
            with path.open("rb") as f:
                if hit(f):
                    return True
    tar = tmp_dir / "untracked.tar"
    if tar.is_file() and tar.stat().st_size:  # zero bytes holds nothing; anything else must parse as a tar
        limit, total = tar.stat().st_size, 0
        with tarfile.open(tar, "r:") as tf:
            for m in tf:
                total += max(m.size, 0)
                if m.issparse():
                    raise RuntimeError("untracked.tar holds a sparse member")
                if total > limit:
                    raise RuntimeError("untracked.tar members claim more bytes than the tar holds")
                if hit(io.BytesIO(f"{m.name}\0{m.linkname}".encode("utf-8", "surrogateescape"))):
                    return True
                f = tf.extractfile(m) if m.isfile() else None
                if f and hit(f):
                    return True
    return False


def _hashes(folder):
    """{POSIX path inside the folder: sha256 hex} for every file, without manifest.json and previous/. A link is
    recorded as "link", never followed, so it never matches a stored file."""
    out = {}
    for root, dirs, names in os.walk(folder, followlinks=False):
        rel_root = Path(root).relative_to(folder)
        if rel_root == Path("."):
            dirs[:] = [d for d in dirs if d != "previous"]
            names = [n for n in names if n != "manifest.json"]
        for d in dirs:
            if _link(Path(root) / d):
                out[(rel_root / d).as_posix()] = "link"
        for n in names:
            p = Path(root) / n
            if _link(p):
                out[(rel_root / n).as_posix()] = "link"
                continue
            out[(rel_root / n).as_posix()] = _sha256(p)
    return out


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _bundle_refs(path):
    """A bundle's header (version, prerequisites, refs) up to the blank line. `git bundle create` is not byte-for-byte
    repeatable, so two bundles of one head compare by this and head_sha, not their bytes."""
    with path.open("rb") as f:
        head = []
        for line in iter(lambda: f.readline(65536), b""):
            if line in (b"\n", b"\r\n") or len(head) > 100000:
                break
            head.append(line)
    return head


def _same(archive_dir, head_sha, files, bundle, verify_cwd):
    """True if archive/ holds a readable manifest with this head_sha and the same stored files, by sha256 (old ones
    hashed from disk, so a version 1 archive compares too; a version 2 one must also match its own `files`). Only in a
    version 2 archive may the bundle match by header instead (`git bundle create` is not byte-for-byte repeatable), and
    only if it also passes `git bundle verify` in verify_cwd. verify reads the header, not the pack, so a version 1
    bundle with no recorded digest must match by sha256: a corrupt old bundle never stands in for a good new one.
    job.json is ignored in the compare with the new files."""
    try:
        old = json.loads((archive_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(old, dict) or old.get("head_sha") != head_sha:
        return False
    on_disk = _hashes(archive_dir)
    if "files" in old and old["files"] != on_disk:
        return False
    new = {k: v for k, v in files.items() if k != "job.json"}
    had = {k: v for k, v in on_disk.items() if k != "job.json"}
    if new.keys() != had.keys():
        return False
    for key in new:
        if new[key] == had[key]:
            continue
        if key != "bundle.bundle" or "files" not in old or had[key] == "link":
            return False
        if _bundle_refs(archive_dir / key) != _bundle_refs(bundle):
            return False
        if _git(verify_cwd, "bundle", "verify", "-q", str(archive_dir / key)).returncode != 0:
            return False
    return True


def _publish(tmp_dir, archive_dir):
    """Move a finished temp folder into place as archive/. Every entry already there except previous/ first moves to
    previous/<stamp>[-n]/ (the old manifest first, so a crash leaves leftovers with no manifest: the next run counts
    them as different and moves them too). The new manifest goes in last. Nothing is deleted or overwritten."""
    if not os.path.lexists(archive_dir):
        os.replace(tmp_dir, archive_dir)
        return
    entries = sorted((e for e in archive_dir.iterdir() if e.name != "previous"), key=lambda e: e.name != "manifest.json")
    if entries:
        previous = archive_dir / "previous"
        if _link(previous) or (os.path.lexists(previous) and not previous.is_dir()):
            raise ValueError(f"{previous} is a link or not a directory")
        previous.mkdir(exist_ok=True)
        stamp = _stamp()
        target, n = previous / stamp, 0
        while os.path.lexists(target):
            n += 1
            target = previous / f"{stamp}-{n}"
        target.mkdir()
        if _link(target) or not target.is_dir():
            raise ValueError(f"{target} is a link or not a directory")
        for e in entries:
            os.replace(e, target / e.name)
    for item in tmp_dir.iterdir():
        if item.name != "manifest.json":
            os.replace(item, archive_dir / item.name)
    os.replace(tmp_dir / "manifest.json", archive_dir / "manifest.json")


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
            unmerged, landed = _landed(repo, base_ref, temp_ref)
            if landed and not lines:
                return None
            patch = read("changes.patch") if lines else b""
            if not lines:  # a clean copy: the commits' changes, from the engine's own clone
                patch = b""
                if base_ref:
                    d_res = _git(repo, *DIFF, f"{base_ref}...{sha}")
                    if d_res.returncode != 0:
                        raise RuntimeError(f"git diff failed: {d_res.stderr.decode('utf-8', errors='replace').strip()}")
                    patch = d_res.stdout
            job_bytes, record = _job_json(job_dir)
            tmp_dir = Path(tempfile.mkdtemp(prefix=".archive-", dir=str(job_dir)))
            try:
                (tmp_dir / "bundle.bundle").write_bytes(files.pop("bundle.bundle"))
                if patch:
                    (tmp_dir / "changes.patch").write_bytes(patch)
                patch_name, patch = ("changes.patch" if patch else None), None
                if lines:
                    _check_patch(repo, head_sha, lines, tmp_dir / "changes.patch", docker=True)
                (tmp_dir / "untracked.tar").write_bytes(read("untracked.tar"))  # stored as read, never extracted here
                manifest = {
                    "job": job, "issue": record.get("issue"), "pr": record.get("pr"), "stage": record.get("stage"),
                    "branch": branch or "", "head_sha": head_sha, "base": base_ref or "", "unmerged_commits": unmerged,
                    "verdict": _verdict(bool(lines), record), "dirty": bool(lines), "status": lines,
                    # ponytail: porcelain v1 C-quotes unusual names; slice 5's manifest v2 can normalise them
                    "untracked": [line[3:] for line in lines if line.startswith("?? ")],
                    "bundle": "bundle.bundle", "patch": patch_name,
                    "archived_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
                return _store(archive_dir, tmp_dir, manifest, job_bytes, repo)  # verify in the engine's clone
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        finally:
            _git(repo, "update-ref", "-d", temp_ref)
    finally:
        proc.remove_tree(out.parent)  # up to 1.5 GB of what the run wrote, already copied or refused


def status_lines(jobs_dir, jobs):
    """The two lines `job summary` prints under its table (4.4): `cleanup refused: <job> <why>` for each of `jobs`
    whose latest cleanup row in events.jsonl is refused and whose copy is still there, then `archives: <n> jobs,
    <size> MB` for the whole project. Reads files only (no lock, gh or network); a bad row is skipped."""
    jobs_dir, latest, out = Path(jobs_dir), {}, []
    events = jobs_dir / "events.jsonl"
    try:
        text = events.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") == "cleanup" and isinstance(row.get("job"), str):
            latest[row["job"]] = row
    for j in jobs:
        row, copy = latest.get(j.get("id")), j.get("worktree")
        if row and row.get("result") == "refused" and copy and (os.path.lexists(copy)):
            out.append(f"cleanup refused: {j['id']} {' '.join(str(row.get('why') or '').split())}")
    count = size = 0
    for d in sorted(jobs_dir.iterdir()) if jobs_dir.is_dir() else []:
        a = d / "archive"
        if _link(d) or _link(a) or not a.is_dir():  # a planted link is never followed or counted
            continue
        count += 1
        for root, _, names in os.walk(a, followlinks=False):
            for n in names:
                try:  # an archive being written can move a file to previous/ between the walk and the lstat
                    st = os.lstat(os.path.join(root, n))
                except OSError:
                    continue
                size += 0 if _link(os.path.join(root, n)) else st.st_size
    out.append(f"archives: {count} jobs, {size / 1048576:.1f} MB")
    return out


def _no_link(p):
    if _link(p):
        raise ValueError(f"archive holds a link at {p}; inspect it and remove the archive by hand")


def _archive_dir(job_dir):
    """jobs/<job>/archive after the folder checks: neither it nor the job folder is a link, and it is a folder."""
    archive_dir = job_dir / "archive"
    _no_link(job_dir)
    _no_link(archive_dir)
    if not archive_dir.is_dir():
        raise ValueError(f"no archive for {job_dir.name}")
    return archive_dir


def _verdict_of(copy):
    try:
        m = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return m.get("verdict") if isinstance(m, dict) else None


def removal(job_dir):
    """What `factory archive <project> rm <job>` shows and its approval hashes (RM-109, 4.6): {"project", "job",
    "files": {POSIX path under archive/: sha256}, "bytes", "verdicts": {"." or "previous/<stamp>": verdict or None}}.
    The project is the name of the folder above jobs/. Raises ValueError on any link (never followed or hashed) or a
    file that is not a regular one."""
    job_dir = Path(job_dir)
    archive_dir = _archive_dir(job_dir)
    _no_link(archive_dir / "previous")
    files, total = {}, 0
    def unreadable(e):  # a folder os.walk cannot list would be left out of the approval: refuse instead
        raise ValueError(f"{e.filename} cannot be read; inspect it and remove the archive by hand")
    for root, dirs, names in os.walk(archive_dir, onerror=unreadable, followlinks=False):
        for n in dirs + names:
            _no_link(Path(root) / n)  # before os.walk could step into a junction
        for n in names:
            p = Path(root) / n
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"{p} is not a regular file; inspect it and remove the archive by hand")
            files[p.relative_to(archive_dir).as_posix()] = _sha256(p)
            total += st.st_size
    verdicts = {".": _verdict_of(archive_dir)}
    previous = archive_dir / "previous"
    for copy in sorted(previous.iterdir()) if previous.is_dir() else []:
        if copy.is_dir():
            verdicts[f"previous/{copy.name}"] = _verdict_of(copy)
    return {"project": job_dir.parent.parent.name, "job": job_dir.name, "files": files, "bytes": total,
            "verdicts": verdicts}


def lost_work(shown):
    """True unless every copy's verdict is exactly the string "superseded" (an allowlist)."""
    return any(v != "superseded" for v in shown["verdicts"].values())


def remove(jobs_dir, project, job, given, lost_work_ok):
    """Delete jobs/<job>/archive/ on the operator's approval (RM-109, 4.6), holding archive.lock throughout: recompute
    removal(), refuse lost work without lost_work_ok, check `given` with proc.approved, then proc.remove_tree. Raises
    ValueError on a refusal (nothing deleted, no archive-rm row). Returns the archive-rm row it wrote to events.jsonl;
    archive.lock and the rest of the job folder stay."""
    jobs_dir = Path(jobs_dir)
    job_dir = jobs_dir / job
    archive_dir = _archive_dir(job_dir)  # before the lock: never create archive.lock through a link
    with _locked(job_dir):
        shown = removal(job_dir)
        if lost_work(shown) and not lost_work_ok:
            raise ValueError("holds lost work: add --lost-work to remove it")
        if not proc.approved(jobs_dir, "archive-rm", f"{project}/{job}", shown, given):
            raise ValueError(f"{job} is not what approval {given} was for; run factory archive {project} rm {job} again")
        proc.remove_tree(archive_dir)
        issue = _job_json(job_dir)[1].get("issue")
        row = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "job": job,
               "issue": issue if isinstance(issue, int) and not isinstance(issue, bool) else None,
               "type": "archive-rm", "result": "failed" if os.path.lexists(archive_dir) else "removed",
               "path": str(archive_dir), "bytes": shown["bytes"], "verdicts": shown["verdicts"], "hash": given,
               "policy_id": os.environ.get("FACTORY_POLICY"), "hsf": proc.hsf()}
        with (jobs_dir / "events.lock").open("w") as held:  # the lock cleanup._event and factory/bin/job take
            proc.lock(held)
            with (jobs_dir / "events.jsonl").open("a") as f:
                f.write(json.dumps(row) + "\n")
        return row
