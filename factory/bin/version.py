"""HSF's version, build identity, and changelog.d/ fragment fold (RM-108).

Usage:
  python factory/bin/version.py check [--dir changelog.d]
  python factory/bin/version.py fold [--dir changelog.d] [--changelog CHANGELOG.md]

factory/VERSION is the one version, SemVer 2.0.0. The build identity adds the commit
as SemVer build metadata: 0.1.0+abc1234, plus .dirty when tracked files have local
changes. Without git (a container with no .git) the commit comes from HSF_REVISION,
else it is "unknown"; reading the commit never raises. A VERSION that is not valid
SemVer raises ValueError: a broken install stops instead of stamping a wrong version.

Each PR adds one .md fragment under changelog.d/ instead of editing CHANGELOG.md.
`check` fails closed on empty, malformed, non-.md, symlinked, or missing-RM fragments.
`fold` validates all fragments, inserts them into CHANGELOG.md's `## [Unreleased]`
section, and deletes the folded fragments; running it twice changes nothing.
"""

import argparse
import contextlib
import errno
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

FACTORY = Path(__file__).resolve().parent.parent  # factory/, which holds VERSION
REPO = FACTORY.parent

# The regular expression semver.org gives for SemVer 2.0.0 (ASCII digits only).
SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                    r"(?:-((?:0|[1-9][0-9]*|[0-9]*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
                    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?", re.ASCII)
BUILD = re.compile(r"[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*")  # SemVer build metadata

CHANGELOG_CATEGORIES = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
CHANGELOG_IGNORE = frozenset({"README.md", ".gitkeep"})
_CATEGORY_HEADING = re.compile(r"^### (" + "|".join(CHANGELOG_CATEGORIES) + r")$")
_UNRELEASED_HEADING = re.compile(r"^## \[Unreleased\]\s*$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
RM_REF = re.compile(r"\bRM-\d{3,}\b")


def is_semver(text):
    return bool(SEMVER.fullmatch(text))


def read_version(factory=FACTORY):
    """factory/VERSION, validated. A version with its own build metadata is refused: the identity adds it."""
    text = (Path(factory) / "VERSION").read_text(encoding="utf-8").strip()
    if not is_semver(text) or "+" in text:
        raise ValueError(f"{Path(factory) / 'VERSION'} is not a SemVer 2.0.0 version without build metadata: {text!r}")
    return text


def _git(root, *args):
    # --no-optional-locks: `git status` would otherwise refresh the index and briefly take
    # .git/index.lock, and every factory process reads the identity in the operator's checkout.
    return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True, text=True,
                          timeout=10, stdin=subprocess.DEVNULL, check=True).stdout.strip()


def revision(factory=FACTORY):
    """The commit as build metadata: abc1234 or abc1234.dirty, else HSF_REVISION, else unknown."""
    root = Path(factory).resolve().parent
    try:
        # Only the checkout factory/ itself sits in: a copy inside some other repo is not that repo's commit.
        if Path(_git(root, "rev-parse", "--show-toplevel")).resolve() == root:
            sha = _git(root, "rev-parse", "--short=7", "HEAD")
            # ponytail: tracked files only; an untracked file does not make the build dirty
            dirty = _git(root, "status", "--porcelain", "--untracked-files=no")
            if re.fullmatch(r"[0-9a-f]{7,40}", sha):
                return sha + (".dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    env = os.environ.get("HSF_REVISION", "").strip()
    return env if BUILD.fullmatch(env) else "unknown"


def identity(factory=FACTORY):
    """The build identity, e.g. 0.1.0+abc1234 or 0.1.0+abc1234.dirty."""
    return f"{read_version(factory)}+{revision(factory)}"


def parse_fragment(text, name="<fragment>"):
    """Parse and validate one changelog.d/ fragment. Fails closed with ValueError."""
    if not text.strip():
        raise ValueError(f"{name}: fragment is empty")
    entries = []
    cat = None
    sec_count = 0
    in_bullet = False
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line:
            in_bullet = False
            continue
        if line.startswith("#"):
            if cat is not None and sec_count == 0:
                raise ValueError(f"{name}: empty section '### {cat}'")
            m = _CATEGORY_HEADING.fullmatch(line)
            if not m:
                allowed = ", ".join(f"### {c}" for c in CHANGELOG_CATEGORIES)
                raise ValueError(f"{name}: invalid heading {line!r}; expected one of: {allowed}")
            cat = m.group(1)
            sec_count = 0
            in_bullet = False
        elif line.startswith("-"):
            if cat is None:
                raise ValueError(f"{name}: entry before any ### <Category> heading")
            if not line.startswith("- ") or not line[2:].strip():
                raise ValueError(f"{name}: empty or malformed bullet {line!r}")
            entries.append([cat, [line]])
            sec_count += 1
            in_bullet = True
        elif line.startswith("  ") and in_bullet:
            entries[-1][1].append(line)
        else:
            raise ValueError(f"{name}: unexpected line {line!r}; expected '### <Category>' or '- <entry>'")
    if cat is not None and sec_count == 0:
        raise ValueError(f"{name}: empty section '### {cat}'")
    if not entries:
        raise ValueError(f"{name}: fragment has no changelog entries")
    result = []
    for entry_cat, entry_lines in entries:
        bullet = "\n".join(entry_lines)
        if not RM_REF.search(bullet):
            raise ValueError(f"{name}: entry missing RM-NNN reference: {bullet!r}")
        result.append((entry_cat, bullet))
    return result


def list_fragments(fragments_dir=None):
    """Sorted fragment paths in changelog.d/. Fails closed on symlinks, subdirectories, or non-.md files."""
    folder = Path(fragments_dir) if fragments_dir is not None else REPO / "changelog.d"
    if folder.is_symlink():
        raise ValueError(f"{folder}: must not be a symlink")
    if not folder.exists():
        return []
    if not folder.is_dir():
        raise ValueError(f"{folder}: is not a directory")
    paths = []
    for path in sorted(folder.iterdir(), key=lambda p: p.name):
        if path.is_symlink():
            raise ValueError(f"{path}: must not be a symlink")
        if not path.is_file():
            raise ValueError(f"{path}: is not a regular file")
        if path.name in CHANGELOG_IGNORE:
            continue
        if path.suffix != ".md":
            raise ValueError(f"{path}: fragment must be a .md file")
        paths.append(path)
    return paths


def check_fragments(fragments_dir=None):
    """Validate every fragment in changelog.d/ and return [(Path, [(category, bullet), ...]), ...]."""
    out = []
    for path in list_fragments(fragments_dir):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise ValueError(f"{path.name}: cannot read UTF-8 ({e})") from e
        out.append((path, parse_fragment(text, name=path.name)))
    return out


def _iter_outside_fences(lines):
    """Yield (index, line) for lines outside Markdown fenced code blocks (``` or ~~~)."""
    fence_char, fence_len = None, 0
    for i, line in enumerate(lines):
        if fence_char is None:
            m = _FENCE_OPEN.match(line)
            if m and (m.group(1)[0] == "~" or "`" not in m.group(2)):
                fence_char, fence_len = m.group(1)[0], len(m.group(1))
                continue
            yield i, line
        else:
            if re.fullmatch(rf" {{0,3}}{re.escape(fence_char)}{{{fence_len},}}", line.rstrip()):
                fence_char, fence_len = None, 0


def _split_unreleased_sections(body):
    """Split [Unreleased] body into (preamble, [[heading, lines], ...]), ignoring fenced code blocks."""
    headings = [i for i, line in _iter_outside_fences(body) if line.startswith("### ")]
    preamble = body[:headings[0]] if headings else list(body)
    sections = []
    seen_headings = set()
    for idx, h_pos in enumerate(headings):
        h_end = headings[idx + 1] if idx + 1 < len(headings) else len(body)
        h_name = body[h_pos][4:].strip()
        if h_name in seen_headings:
            raise ValueError(f"CHANGELOG.md: duplicate '### {h_name}' section under [Unreleased]")
        seen_headings.add(h_name)
        sections.append([h_name, list(body[h_pos:h_end])])
    return preamble, sections


def _read_changelog(changelog_path):
    path = Path(changelog_path)
    if path.is_symlink():
        raise ValueError(f"{path}: must not be a symlink")
    if not path.is_file():
        raise ValueError(f"{path}: changelog file not found")
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"{path}: cannot read UTF-8 ({e})") from e
    eol = "\r\n" if "\r\n" in text else "\n"
    trailing_nl = text.endswith("\n")
    lines = text.splitlines()
    unreleased = [i for i, line in _iter_outside_fences(lines) if _UNRELEASED_HEADING.fullmatch(line)]
    if len(unreleased) != 1:
        raise ValueError(f"{path}: expected exactly one '## [Unreleased]' section, found {len(unreleased)}")
    start = unreleased[0]
    end = next((i for i, line in _iter_outside_fences(lines) if i > start and line.startswith("## ")), len(lines))
    # Validate section structure even on no-op folds so broken changelogs always fail closed.
    _split_unreleased_sections(lines[start + 1:end])
    return text, eol, trailing_nl, lines, start, end


def _existing_bullets(sec_lines):
    bullets = set()
    current = None
    for _, line in _iter_outside_fences(sec_lines[1:]):
        if line.startswith("- "):
            if current is not None:
                bullets.add("\n".join(current))
            current = [line.rstrip()]
        elif current is not None and line.startswith("  ") and line.strip():
            current.append(line.rstrip())
        else:
            if current is not None:
                bullets.add("\n".join(current))
                current = None
    if current is not None:
        bullets.add("\n".join(current))
    return bullets


def _merge_unreleased(body, by_cat, has_after):
    preamble, sections = _split_unreleased_sections(body)

    for cat in CHANGELOG_CATEGORIES:
        bullets = by_cat.get(cat)
        if not bullets:
            continue
        existing = next((sec for sec in sections if sec[0] == cat), None)
        if existing is not None:
            sec_lines = existing[1]
            present = _existing_bullets(sec_lines)
            fresh = []
            for b in bullets:
                if b not in present:
                    present.add(b)
                    fresh.append(b)
            if not fresh:
                continue
            last_non_blank = max(i for i, l in enumerate(sec_lines) if l.strip())
            to_insert = [""] if last_non_blank == 0 else []
            for b in fresh:
                to_insert.extend(b.splitlines())
            sec_lines[last_non_blank + 1 : last_non_blank + 1] = to_insert
        else:
            deduped = list(dict.fromkeys(bullets))
            new_sec = [f"### {cat}", ""]
            for b in deduped:
                new_sec.extend(b.splitlines())
            new_sec.append("")
            cat_rank = CHANGELOG_CATEGORIES.index(cat)
            insert_at = len(sections)
            for i, (existing_name, _) in enumerate(sections):
                if existing_name in CHANGELOG_CATEGORIES and CHANGELOG_CATEGORIES.index(existing_name) > cat_rank:
                    insert_at = i
                    break
            if insert_at > 0 and sections[insert_at - 1][1] and sections[insert_at - 1][1][-1].strip():
                sections[insert_at - 1][1].append("")
            if insert_at == 0:
                if not any(l.strip() for l in preamble):
                    preamble = [""]
                elif preamble[-1].strip():
                    preamble.append("")
            sections.insert(insert_at, [cat, new_sec])

    merged = list(preamble)
    for _, sec_lines in sections:
        merged.extend(sec_lines)
    while merged and not merged[-1].strip():
        merged.pop()
    if has_after:
        merged.append("")
    return merged


def _fsync_dir(directory):
    """Best-effort directory fsync on POSIX after atomic rename; Windows directories cannot be fsync'd."""
    if sys.platform == "win32" or not hasattr(os, "O_DIRECTORY"):
        return
    fd = os.open(str(directory), os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    except OSError as e:
        if e.errno not in (errno.EINVAL, errno.EBADF, errno.EROFS):
            raise
    finally:
        os.close(fd)


BUSY_SECONDS = 2


def _when_free(call, *paths):
    """call(*paths), tried again for a moment while another program holds a file.

    Windows: a virus scanner opens a file just after it is written, and until it lets go a move or delete fails with
    winerror 5 or 32. Any other refusal is raised at once, and one that lasts is raised after BUSY_SECONDS.
    """
    end = time.monotonic() + BUSY_SECONDS
    while True:
        try:
            return call(*paths)
        except PermissionError as e:
            if getattr(e, "winerror", None) not in (5, 32) or time.monotonic() >= end:
                raise
        time.sleep(0.02)


def _atomic_write_bytes(path, data):
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        try:
            fh = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        _when_free(os.replace, tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


_FOLD_THREAD_LOCKS = {}
_FOLD_THREAD_LOCKS_GUARD = threading.Lock()


def _git_dir_for(directory):
    """Return the resolved git dir for directory, or None when not inside a git repo."""
    if not directory.is_dir():
        return None
    try:
        raw = _git(directory, "rev-parse", "--git-dir")
    except (OSError, subprocess.SubprocessError):
        return None
    if not raw:
        return None
    gdir = Path(raw)
    if not gdir.is_absolute():
        gdir = directory / gdir
    gdir = gdir.resolve()
    return gdir if gdir.is_dir() and not gdir.is_symlink() else None


def fold_lock_path(target_path=None):
    """Stable lockfile path shared across processes regardless of TMPDIR and outside world-writable /tmp.

    Inside a git repo, placed in the checkout's private .git dir (zero untracked working-tree files).
    Outside git, placed beside target_path in its parent directory (never inside changelog.d/).
    """
    tpath = Path(target_path) if target_path is not None else REPO / "CHANGELOG.md"
    if tpath.is_symlink():
        raise ValueError(f"{tpath}: must not be a symlink")
    parent = tpath.parent.resolve()
    if not parent.is_dir():
        raise ValueError(f"{tpath}: parent directory not found")
    canonical = os.path.normcase(str(parent / tpath.name))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    gdir = _git_dir_for(parent)
    if gdir is not None:
        return gdir / f"hsf-changelog-fold-{digest}.lock"
    return parent / f".hsf-changelog-fold-{digest}.lock"


def _staging_dir_for(fragments_dir):
    parent = fragments_dir.parent.resolve()
    canonical = os.path.normcase(str(parent / fragments_dir.name))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return parent / f".hsf-changelog-staging-{digest}"


def _move_no_clobber(src, dst):
    """Move src to dst without overwriting an existing dst created by a concurrent writer."""
    try:
        os.link(src, dst)
    except FileExistsError:
        return False
    except OSError:
        if dst.exists() or dst.is_symlink():
            return False
        os.replace(src, dst)
        return True
    src.unlink()
    return True


@contextlib.contextmanager
def _acquire_one_lock(lock_path):
    key = os.path.normcase(str(lock_path))
    with _FOLD_THREAD_LOCKS_GUARD:
        tlock = _FOLD_THREAD_LOCKS.setdefault(key, threading.Lock())
    with tlock:
        if lock_path.is_symlink():
            raise ValueError(f"{lock_path}: lockfile must not be a symlink")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(lock_path), flags, 0o600)
        except OSError as e:
            if e.errno == getattr(errno, "ELOOP", None):
                raise ValueError(f"{lock_path}: lockfile must not be a symlink") from e
            raise
        locked = False
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f"{lock_path}: lockfile is not a regular file")
            if hasattr(os, "getuid") and st.st_uid != os.getuid():
                raise ValueError(f"{lock_path}: lockfile is not owned by the current user")
            if sys.platform == "win32":
                import msvcrt
                while True:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError as e:
                        if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise
                        time.sleep(0.05)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX)
                locked = True
            yield lock_path
        finally:
            if locked:
                try:
                    if sys.platform == "win32":
                        import msvcrt
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)


@contextlib.contextmanager
def _fold_lock(changelog_path, fragments_dir=None):
    """Hold exclusive cross-process/thread locks on both changelog and fragments dir in sorted order."""
    targets = [fold_lock_path(changelog_path)]
    if fragments_dir is not None:
        targets.append(fold_lock_path(fragments_dir))
    unique = sorted({os.path.normcase(str(p)): p for p in targets}.items())
    with contextlib.ExitStack() as stack:
        for _, lp in unique:
            stack.enter_context(_acquire_one_lock(lp))
        yield [lp for _, lp in unique]


def _unique_stage_dest(staging_dir, name):
    dst = staging_dir / name
    if not dst.exists() and not dst.is_symlink():
        return dst
    stem = Path(name).stem
    suffix = Path(name).suffix
    n = 1
    while True:
        cand = staging_dir / f"{stem}.{n}{suffix}"
        if not cand.exists() and not cand.is_symlink():
            return cand
        n += 1


def fold_changelog(changelog_path=None, fragments_dir=None):
    """Validate and fold all changelog.d/ fragments into CHANGELOG.md [Unreleased], then delete them.

    Idempotent: running again with no fragments leaves CHANGELOG.md untouched and returns [].
    Fails closed: if any fragment or CHANGELOG.md is invalid, nothing is modified or lost.
    Serialized across processes and threads via exclusive locks on both changelog and fragments dir,
    and claims fragments atomically into a private same-filesystem staging dir before reading so a
    concurrent writer replacing a fragment filename is never deleted.
    """
    cpath = Path(changelog_path) if changelog_path is not None else REPO / "CHANGELOG.md"
    fdir = Path(fragments_dir) if fragments_dir is not None else REPO / "changelog.d"
    with _fold_lock(cpath, fdir):
        staging = _staging_dir_for(fdir)
        if staging.is_symlink():
            raise ValueError(f"{staging}: staging path must not be a symlink")
        if staging.exists() and not staging.is_dir():
            raise ValueError(f"{staging}: staging path is not a directory")
        recovered = []
        if staging.is_dir():
            for p in sorted(staging.iterdir(), key=lambda x: x.name):
                if p.is_symlink() or not p.is_file() or p.suffix != ".md":
                    raise ValueError(f"{p}: unexpected entry in staging directory")
                recovered.append((p, None, fdir / p.name))

        live = list_fragments(fdir)
        if not live and not recovered:
            _read_changelog(cpath)
            if staging.is_dir():
                try:
                    staging.rmdir()
                except OSError:
                    pass
            return []

        claimed = []
        try:
            if live:
                staging.mkdir(mode=0o700, exist_ok=True)
                if staging.is_symlink() or not staging.is_dir():
                    raise ValueError(f"{staging}: staging path must be a regular directory")
                for src in live:
                    dst = _unique_stage_dest(staging, src.name)
                    _when_free(os.rename, src, dst)
                    claimed.append((dst, src, src))

            all_staged = sorted(recovered + claimed, key=lambda item: (item[2].name, item[0].name))
            parsed = []
            for staged_path, _, orig_path in all_staged:
                if staged_path.is_symlink() or not staged_path.is_file():
                    raise ValueError(f"{orig_path.name}: must be a regular file, not a symlink")
                try:
                    frag_text = staged_path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as e:
                    raise ValueError(f"{orig_path.name}: cannot read UTF-8 ({e})") from e
                parsed.append((staged_path, orig_path, parse_fragment(frag_text, name=orig_path.name)))

            text, eol, trailing_nl, lines, start, end = _read_changelog(cpath)
        except BaseException:
            for dst, src, _ in reversed(claimed):
                if dst.exists():
                    _move_no_clobber(dst, src)
            if staging.is_dir():
                try:
                    staging.rmdir()
                except OSError:
                    pass
            raise

        by_cat = {}
        for _, _, entries in parsed:
            for cat, bullet in entries:
                by_cat.setdefault(cat, []).append(bullet)
        before = lines[:start + 1]
        body = lines[start + 1:end]
        after = lines[end:]
        new_body = _merge_unreleased(body, by_cat, has_after=bool(after))
        out_lines = before + new_body + after
        new_text = eol.join(out_lines) + (eol if trailing_nl else "")
        if new_text != text:
            _atomic_write_bytes(cpath, new_text.encode("utf-8"))
        folded = []
        for staged_path, orig_path, _ in parsed:
            _when_free(staged_path.unlink)
            folded.append(orig_path)
        if staging.is_dir():
            try:
                staging.rmdir()
            except OSError:
                pass
        return folded


def main(argv=None):
    ap = argparse.ArgumentParser(prog="version.py", description="Validate or fold changelog.d/ fragments.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_check = sub.add_parser("check", help="validate all fragments in changelog.d/")
    p_check.add_argument("--dir", default=str(REPO / "changelog.d"), help="fragments directory")
    p_fold = sub.add_parser("fold", help="fold changelog.d/ fragments into CHANGELOG.md [Unreleased] and delete them")
    p_fold.add_argument("--dir", default=str(REPO / "changelog.d"), help="fragments directory")
    p_fold.add_argument("--changelog", default=str(REPO / "CHANGELOG.md"), help="changelog file")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "check":
            found = check_fragments(args.dir)
            print(f"checked {len(found)} fragment(s): ok")
        else:
            folded = fold_changelog(args.changelog, args.dir)
            if folded:
                print(f"folded {len(folded)} fragment(s) into {args.changelog}")
            else:
                print("no fragments to fold")
        return 0
    except (OSError, ValueError) as e:
        print(f"version.py: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
