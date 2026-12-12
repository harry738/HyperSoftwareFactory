"""Replay benchmark (RM-099): replay a project's merged changes through the factory, offline, and score them.

Everything lives in $FACTORY_HOME/projects/<project>/bench/. Design: docs/specs/2026-12-11-replay-benchmark-design.md
"""

import fnmatch
import re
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
