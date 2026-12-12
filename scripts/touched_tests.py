#!/usr/bin/env python
"""The builder's own checks for this repo (config/self.example/checks.sh without FACTORY_GATE=1, so the builder's
checks command and its Stop hook): only the test files that cover what the branch changed since it left its base
(see base()), committed or not. The gate (FACTORY_GATE=1) and CI run the full suite.

A test file covers a changed file when it is that file, or when its name has the changed file's name as a word
(hyphens read as underscores): factory/bin/gate is covered by factory/test_gate_properties.py, factory/checks.sh by
factory/test_self_checks.py, scripts/factory-onboard.py by scripts/test_factory_onboard.py.
factory/test_run.py is never run here: it outruns the stage limit, and CI runs it.

Run from the repo root: python scripts/touched_tests.py
"""

import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

ENGINE = "factory/test_run.py"


def git(*args):
    p = subprocess.run(["git", "-c", "core.quotepath=off", *args], capture_output=True, text=True)
    return p.stdout.splitlines() if p.returncode == 0 else None


def base():
    """origin/<the job's base branch>: FACTORY_BASE, which the engine sets for the builder; else the one origin branch
    in a docker job's clone, which fetches only its base; else origin/main."""
    if os.environ.get("FACTORY_BASE"):
        return os.environ["FACTORY_BASE"]
    refs = [r for r in git("for-each-ref", "--format=%(refname:short)", "refs/remotes/origin/") or []
            if r.startswith("origin/") and r != "origin/HEAD"]
    return refs[0] if len(refs) == 1 else "origin/main"


def changed(since):
    """Paths changed since the branch left `since`: its commits, the working tree and untracked files. None when git
    cannot tell (no such ref)."""
    fork = git("merge-base", since, "HEAD")
    if not fork:
        return None
    diff, new = git("diff", "--name-only", "--no-renames", fork[0]), git("ls-files", "--others", "--exclude-standard")
    return None if diff is None or new is None else sorted(set(diff + new))


def covering(paths, tests):
    """The test files in `tests` that cover a path in `paths`, in `tests` order, never ENGINE.
    ponytail: by name, not by import; a wider net is the gate's job."""
    def words(path):
        return f"_{PurePosixPath(path).stem.lower().replace('-', '_')}_"
    return [t for t in tests if t != ENGINE and any(
        p == t or words(p) in "_" + PurePosixPath(t).stem.lower().removeprefix("test_") + "_" for p in paths)]


def main():
    tests = sorted(p.as_posix() for p in [*Path("scripts").glob("test_*.py"), *Path("factory").glob("test_*.py")])
    since = base()
    paths = changed(since)
    if paths is None:  # as before #473: everything but the engine suite
        print(f"touched tests: cannot tell what changed since {since}; running every test file but {ENGINE}")
        chosen = [t for t in tests if t != ENGINE]
    else:
        chosen = covering(paths, tests)
    if not chosen:
        print("touched tests: no test file covers the changed files; the gate runs the full suite")
    for t in chosen:
        print(f"== {t}", flush=True)
        if code := subprocess.run([sys.executable, t]).returncode:
            return code
    print(f"touched tests passed ({len(chosen)} files); the gate runs the full suite")
    return 0


if __name__ == "__main__":
    sys.exit(main())
