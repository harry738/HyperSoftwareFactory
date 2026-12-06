"""Tests that run a bash script find bash through proc.bash() (RM-077, RM-108). On Windows outside
Git Bash, the "bash" first on PATH is WSL's, which cannot open Windows paths; with no bash at all,
shutil.which("bash") is None and subprocess raises TypeError instead of saying what is missing.

Run from anywhere: python factory/test_bash_lookup.py
"""

import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
WHICH_BASH = re.compile(r"""shutil\.which\(\s*["']bash["']\s*\)""")


def test_no_test_file_looks_bash_up_on_path():
    files = sorted(HERE.glob("test_*.py")) + sorted((REPO / "scripts").glob("test_*.py"))
    offenders = [f.relative_to(REPO).as_posix() for f in files
                 if f.name != Path(__file__).name and WHICH_BASH.search(f.read_text(encoding="utf-8"))]
    assert not offenders, f"use proc.bash(), not shutil.which('bash'): {offenders}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
