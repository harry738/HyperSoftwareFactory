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

# The regular expression semver.org gives for SemVer 2.0.0.
SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
                    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
                    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?")
BUILD = re.compile(r"[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*")  # SemVer build metadata

CHANGELOG_CATEGORIES = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
CHANGELOG_IGNORE = frozenset({"README.md", ".gitkeep"})
_CATEGORY_HEADING = re.compile(r"^### (" + "|".join(CHANGELOG_CATEGORIES) + r")$")
_UNRELEASED_HEADING = re.compile(r"^## \[Unreleased\]\s*$")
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
    unreleased = [i for i, line in enumerate(lines) if _UNRELEASED_HEADING.fullmatch(line)]
    if len(unreleased) != 1:
        raise ValueError(f"{path}: expected exactly one '## [Unreleased]' section, found {len(unreleased)}")
    start = unreleased[0]
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return text, eol, trailing_nl, lines, start, end


def _existing_bullets(sec_lines):
    bullets = set()
    current = None
    for line in sec_lines[1:]:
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
    headings = [i for i, line in enumerate(body) if line.startswith("### ")]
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
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


_FOLD_THREAD_LOCKS = {}
_FOLD_THREAD_LOCKS_GUARD = threading.Lock()


def fold_lock_path(changelog_path=None):
    """Path of the per-changelog fold lockfile in the system temp dir (never inside the repo)."""
    cpath = Path(changelog_path) if changelog_path is not None else REPO / "CHANGELOG.md"
    if cpath.is_symlink():
        raise ValueError(f"{cpath}: must not be a symlink")
    canonical = os.path.normcase(str(cpath.parent.resolve() / cpath.name))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"hsf-changelog-fold-{digest}.lock"


@contextlib.contextmanager
def _fold_lock(changelog_path):
    """Hold an exclusive cross-process (and cross-thread) lock for folding changelog_path."""
    lock_path = fold_lock_path(changelog_path)
    key = str(lock_path)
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


def fold_changelog(changelog_path=None, fragments_dir=None):
    """Validate and fold all changelog.d/ fragments into CHANGELOG.md [Unreleased], then delete them.

    Idempotent: running again with no fragments leaves CHANGELOG.md untouched and returns [].
    Fails closed: if any fragment or CHANGELOG.md is invalid, nothing is modified or deleted.
    Serialized across processes and threads via an exclusive lock for the full transaction.
    """
    cpath = Path(changelog_path) if changelog_path is not None else REPO / "CHANGELOG.md"
    with _fold_lock(cpath):
        parsed = check_fragments(fragments_dir)
        text, eol, trailing_nl, lines, start, end = _read_changelog(cpath)
        if not parsed:
            return []
        by_cat = {}
        for _, entries in parsed:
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
        for path, _ in parsed:
            path.unlink()
            folded.append(path)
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
