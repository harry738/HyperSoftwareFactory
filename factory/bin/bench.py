"""Replay benchmark (RM-099): replay a project's merged changes through the factory, offline, and score them.

Everything lives in $FACTORY_HOME/projects/<project>/bench/. Design: docs/specs/2026-12-11-replay-benchmark-design.md
"""

import fnmatch
import re
import subprocess
from pathlib import Path

TEST_GLOBS = ["tests/**", "**/test_*.py", "test_*.py"]
RESULT = re.compile(r"^(PASSED|FAILED|ERROR)\s+(\S+)", re.M)
# Files the code under test can use to change how the tests run or report. Scoring puts back the fix's own copies.
HARNESS = ("conftest.py", "pytest.ini", "pytest.toml", ".pytest.toml", ".pytest.ini", "tox.ini", "setup.cfg",
           "pyproject.toml", "sitecustomize.py", "usercustomize.py", "*.pth")
# Folders whose files register plugins (entry points) for whatever imports from beside them: every file in one counts.
HARNESS_DIRS = ("*.dist-info", "*.egg-info")


class BenchError(Exception):
    """A bench command cannot go on; the message says why."""


class Drop(BenchError):
    """A merged change that cannot be a task; the message is the reason."""


def git(*args, cwd=None):
    """git's stdout as text. UTF-8 with surrogateescape, so a patch written back the same way keeps its bytes."""
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="surrogateescape")
    if r.returncode:
        raise BenchError(f"git {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def git_ok(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True).returncode == 0


def is_test(path, globs):
    return any(fnmatch.fnmatch(path, g) for g in globs)


def is_harness(path):
    """Whether a repo path is a HARNESS file, or a file in a HARNESS_DIRS folder."""
    parts = Path(path).parts
    return bool(parts) and (any(fnmatch.fnmatch(parts[-1], g) for g in HARNESS)
                            or any(fnmatch.fnmatch(d, g) for d in parts[:-1] for g in HARNESS_DIRS))


def patch_entries(patch):
    """[(path, deleted)] for a git diff made without rename detection. Without renames both sides of `diff --git a/X b/X` are the
    same path, so X is the first half; that holds for paths with spaces too."""
    # ponytail: a path git still quotes (tab, newline, double quote) is not read; such test files are rare.
    out = []
    for line in patch.splitlines():
        if line.startswith("diff --git a/"):
            rest = line[len("diff --git "):]
            n = (len(rest) - 5) // 2
            if rest[2 + n:] == " b/" + rest[2:2 + n]:
                out.append([rest[2:2 + n], False])
        elif line.startswith("deleted file mode") and out:
            out[-1][1] = True
    return [tuple(e) for e in out]


def patch_files(patch):
    """The paths a git diff made without rename detection writes or deletes."""
    return [path for path, _ in patch_entries(patch)]


def test_files(patch):
    """The test modules the patch leaves in place: what the test runner is given. Fixtures, conftest.py and deleted
    files stay out, since pytest stops on a missing or uncollectable path."""
    # ponytail: pytest's default module names only; a suite whose test files are named otherwise needs a test_cmd
    # that ignores {files} until this reads the suite's own pattern.
    return [path for path, deleted in patch_entries(patch)
            if not deleted and any(fnmatch.fnmatch(Path(path).name, g) for g in ("test_*.py", "*_test.py"))]


def clean_brief(text):
    """The brief without fenced code blocks or diff lines, so the answer is not handed over."""
    text = re.sub(r"```.*?(?:```|\Z)", "", text or "", flags=re.S)
    lines = [line for line in text.splitlines() if not re.match(r"(\+\+\+ |--- |@@ |diff --git )", line)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def parse_results(output):
    """{test id: PASSED | FAILED | ERROR} from a test run's output, in pytest's -rA summary form."""
    return {m.group(2): m.group(1) for m in RESULT.finditer(output)}


def checkout(repo, rev, dest):
    """A working copy of `repo` at `rev` in `dest`, sharing its objects."""
    git("clone", "-q", "--shared", "--no-checkout", str(repo), str(dest))
    git("checkout", "-q", "--detach", rev, cwd=dest)


def put_hidden_tests(dest, base, test_patch):
    """The patch's test files as they were at base, then the patch on top. False when it does not apply."""
    for f in patch_files(test_patch):
        if git_ok("cat-file", "-e", f"{base}:{f}", cwd=dest):
            git("checkout", "-q", base, "--", f, cwd=dest)
        else:
            (Path(dest) / f).unlink(missing_ok=True)
    patch = Path(dest) / ".bench-test.patch"
    patch.write_text(test_patch, encoding="utf-8", errors="surrogateescape", newline="\n")
    ok = git_ok("apply", "--whitespace=nowarn", patch.name, cwd=dest)
    patch.unlink()
    return ok


def split_change(mirror, base, fix, globs):
    """The test half of the change base..fix as a patch. Drop when the change is not both tests and code."""
    # Unquoted, NUL-separated and without renames: a non-ASCII test path matches the globs, and a renamed test's
    # old path is listed too, so its deletion lands in the patch.
    names = [n for n in git("-c", "core.quotePath=false", "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff",
                            base, fix, cwd=mirror).split("\0") if n]
    tests = [n for n in names if is_test(n, globs)]
    if not tests or len(tests) == len(names):
        raise Drop("needs both test and non-test changes")
    if any(is_harness(n) for n in names if n not in tests):  # scoring restores the fix's copies: part of the answer
        raise Drop("fix changes test harness")
    # One fixed format whatever the user's git config says: binary hunks, no external diff or textconv, a/ b/
    # prefixes, unquoted paths, no renames (so patch_entries can read each path).
    return git("-c", "core.quotePath=false", "diff", "--binary", "--no-ext-diff", "--no-textconv", "--no-color",
               "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", base, fix, "--", *tests, cwd=mirror)
