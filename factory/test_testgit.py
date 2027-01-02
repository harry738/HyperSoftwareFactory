"""RM-006: the shared test git helper shows git's stderr on failure, and no test runs a checked git call around it.

Run: python factory/test_testgit.py
"""

import ast
import re
import subprocess
import tempfile
from pathlib import Path

import testgit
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


def scripted(*errors):
    """Run run_git against a git that fails with each error in turn, then succeeds: (result or error text, runs)."""
    runs, left, saved = [], list(errors), (testgit._RUN, testgit._SLEEP)

    def fake(cmd, **kw):
        runs.append((cmd, kw["input"]))
        err = left.pop(0) if left else ""
        return subprocess.CompletedProcess(cmd, 128 if err else 0, "done", err)
    testgit._RUN, testgit._SLEEP = fake, lambda s: None
    try:
        return run_git(["git", "x"], input="text").stdout, runs
    except AssertionError as e:
        return str(e), runs
    finally:
        testgit._RUN, testgit._SLEEP = saved


def test_a_write_windows_refuses_for_a_moment_is_run_again():
    held = ["error: unable to write file .git/objects/61/78ab: Permission denied\nfatal: updating files failed",
            "remote: error: unable to write file /t/b/./objects/tmp_objdir-incoming-JcZ47H/61/78ab: Permission denied",
            "error: could not write config file /t/.git/config: Permission denied",
            "fatal: unable to write new index file"]
    out, runs = scripted(*held)
    assert out == "done" and runs == [(["git", "x"], "text")] * 5, (out, runs)

    out, runs = scripted(*held[:1] * 1000)
    assert "exited 128: " in out and "61/78ab: Permission denied" in out and len(runs) == testgit.TRIES, (out, len(runs))


def test_any_other_git_failure_is_raised_at_once():
    for err in ("fatal: Needed a single revision", "git@host: Permission denied (publickey).",
                "error: unable to write file .git/objects/61/78ab: No space left on device"):
        out, runs = scripted(err)
        assert err in out and len(runs) == 1, (out, len(runs))
    # the second run trips over what the first left behind: the first error is the cause, so show both
    out, runs = scripted("error: could not write config file c: Permission denied", "fatal: destination path exists")
    assert "config file c: Permission denied" in out and "destination path exists" in out and len(runs) == 2, out


def test_a_merge_refused_at_its_commit_is_cleared_and_run_again():
    real, refused = testgit._RUN, []

    def refuse_once(cmd, **kw):  # git has merged the files and noted MERGE_HEAD when the commit's own write is refused
        if not refused and any(c in cmd for c in ("merge", "cherry-pick", "revert")):
            refused.append(real([a for a in cmd if a != "--no-edit"] + ["--no-commit"], **kw).returncode)
            return subprocess.CompletedProcess(cmd, 128, "", "error: unable to write file .git/objects/d7/38: Permission denied")
        return real(cmd, **kw)
    for command in (["merge", "--no-ff", "--no-edit", "x"], ["cherry-pick", "x"], ["revert", "--no-edit", "HEAD"]):
        with tempfile.TemporaryDirectory() as d:
            def git(*args):
                return run_git(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@example.test", *args]).stdout.strip()
            git("init", "-q", "-b", "main")
            git("commit", "-q", "--allow-empty", "-m", "start")
            git("branch", "x")
            for branch in ("x", "main"):  # each branch adds its own file
                git("checkout", "-q", branch)
                Path(d, f"{branch}.txt").write_text(branch)
                git("add", "-A")
                git("commit", "-q", "-m", branch)
            before = git("rev-list", "--count", "HEAD")
            refused.clear()
            testgit._RUN = refuse_once
            try:
                git(*command)
            finally:
                testgit._RUN = real
            assert refused == [0], (command, refused)
            assert int(git("rev-list", "--count", "HEAD")) > int(before) and not git("status", "--porcelain"), command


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
