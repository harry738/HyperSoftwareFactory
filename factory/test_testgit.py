"""RM-006: the shared test git helper shows git's stderr on failure, and no test runs a checked git call around it.

Run: python factory/test_testgit.py
"""

import ast
import re
import tempfile
from pathlib import Path

from testgit import run_git

ROOT = Path(__file__).resolve().parents[1]


def test_failure_names_command_code_and_stderr():
    with tempfile.TemporaryDirectory() as d:
        run_git(["git", "init", "-q", d])  # a real repo, so git's error names the ref on every OS
        try:
            run_git(["git", "-C", d, "rev-parse", "--verify", "no-such-ref"])
        except AssertionError as e:
            msg = str(e)
        else:
            raise AssertionError("a failing git call returned")
    assert "rev-parse --verify no-such-ref" in msg and "exited 128: " in msg, msg
    assert "fatal:" in msg.split("exited 128: ", 1)[1], f"git's stderr missing: {msg}"


def test_success_returns_text_output():
    with tempfile.TemporaryDirectory() as d:
        run_git(["git", "init", "-q", d])
        assert run_git(["git", "rev-parse", "--is-inside-work-tree"], cwd=d).stdout.strip() == "true"


def checked_git_calls(src):
    """Lines of calls passing check=True whose first argument mentions git, or a name bound to a list starting "git"."""
    tree = ast.parse(src)
    # ponytail: only `name = ["git", ...]` aliases are followed; that is the one alias pattern the tests use
    names = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and isinstance(n.value, ast.List)
             and n.value.elts and getattr(n.value.elts[0], "value", None) == "git"
             for t in n.targets if isinstance(t, ast.Name)}
    pat = r"\b(" + "|".join(["git", *map(re.escape, names)]) + r")\b"
    return [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and n.args
            and any(k.arg == "check" and getattr(k.value, "value", None) is True for k in n.keywords)
            and re.search(pat, ast.get_source_segment(src, n.args[0]) or "")]


def test_no_checked_git_call_bypasses_the_helper():
    assert checked_git_calls('subprocess.run(["git", "clone", str(a)], check=True, stdout=subprocess.PIPE)\n') == [1]
    assert checked_git_calls('g = ["git", "-C", d]\nsubprocess.run(g + ["init"], check=True)\n') == [2]
    files = sorted(ROOT.glob("factory/test_*.py")) + sorted(ROOT.glob("scripts/test_*.py"))
    bad = [f"{p.name}:{n}" for p in files for n in checked_git_calls(p.read_text(encoding="utf-8"))]
    assert not bad, f"checked git calls not through testgit.run_git: {bad}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
