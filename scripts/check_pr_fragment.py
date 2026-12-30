"""Fail a pull request that changes code but adds no changelog.d fragment, or whose added fragment cites an RM id
that reference/build-plan.md does not list (RM-111). Exits 0 when fine, 1 with the reason otherwise.

Usage: python scripts/check_pr_fragment.py <base> <head>   (run inside the checkout)

The changes job of .github/workflows/tests.yml runs it on pull requests. Code means any path that
scripts/ci_is_docs.sh does not call docs-only and that is not under changelog.d/. A rename counts as a change
to both paths. A release PR (is_release) deletes the fragments instead. Tested by scripts/test_pr_fragment.py.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import proc  # noqa: E402

RM_ANY = re.compile(r"\bRM-[A-Za-z0-9]+\b")
RM_ID = re.compile(r"\bRM-\d{3,}\b")
FRAGMENT = re.compile(r"changelog\.d/[^/]+\.md")


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout.decode("utf-8")


def changes(base, head):
    """[(status, path)] for the diff; a rename or copy gives both its old and its new path."""
    # rename-ok: the loop below reads both paths of an R or C record
    parts = git("diff", "--name-status", "-z", "-M", base, head).split("\0")[:-1]
    out, i = [], 0
    while i < len(parts):
        status = parts[i]
        n = 2 if status[:1] in "RC" else 1
        out += [(status[:1], p) for p in parts[i + 1:i + 1 + n]]
        i += 1 + n
    return out


def is_docs(path):
    sh = ROOT / "scripts" / "ci_is_docs.sh"
    return subprocess.run([proc.bash(), str(sh), path], stdin=subprocess.DEVNULL).returncode == 0


def is_release(diff, code, head):
    """AGENTS.md's release PR: its only code is VERSION and CHANGELOG.md, and it folded the fragments: none is left."""
    left = git("ls-tree", "--name-only", head, "changelog.d/").split()
    folded = any(s == "D" and FRAGMENT.fullmatch(p) for s, p in diff)
    return set(code) == {"factory/VERSION", "CHANGELOG.md"} and folded and left == ["changelog.d/README.md"]


def problems(base, head):
    diff = changes(base, head)
    added = [p for s, p in diff if s == "A" and FRAGMENT.fullmatch(p) and p != "changelog.d/README.md"]
    code = [p for _, p in diff if not p.startswith("changelog.d/") and not is_docs(p)]
    if code and not added and not is_release(diff, code, head):
        return [f"code changed ({code[0]}{' and more' if len(code) > 1 else ''}) but no changelog.d/*.md "
                "fragment was added: see changelog.d/README.md"]
    if not added:
        return []
    known = set(RM_ID.findall(git("show", f"{head}:reference/build-plan.md")))
    return [f"{p}: {rm} is not in reference/build-plan.md" for p in added
            for rm in sorted(set(RM_ANY.findall(git("show", f"{head}:{p}")))) if rm not in known]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    found = problems(sys.argv[1], sys.argv[2])
    for line in found:
        print(line, file=sys.stderr)
    sys.exit(1 if found else 0)
