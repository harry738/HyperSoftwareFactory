"""The gate runs git again when Windows refuses it an object file it has just written, and only then (RM-005).

Run from anywhere: python factory/test_gate_git_retry.py
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
from testgit import run_git  # noqa: E402

REFUSED = ("error: unable to write file .git/objects/61/78ab: Permission denied\n"
           "fatal: failed to write object\nfatal: unpack-objects failed\n")


def checkout(*errors):
    """clean_checkout() on a real repository whose first fetches fail with `errors`, in turn.
    Returns (the commit checked out, or None when the gate died; its stderr; the exit code; the number of fetches)."""
    with tempfile.TemporaryDirectory(prefix="factory-gate-retry-") as td:
        home = Path(td) / "home"
        conf, repo = home / "projects" / "demo", home / "work" / "demo" / "repo"
        conf.mkdir(parents=True)
        repo.mkdir(parents=True)
        (conf / "config.json").write_text(json.dumps({"base_branch": "main", "protected_paths": []}), encoding="utf-8")
        run_git(["git", "init", "-q", "-b", "job"], cwd=repo)
        run_git(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "--allow-empty",
                 "-m", "change"], cwd=repo)
        run_git(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo)
        commit = run_git(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()

        saved = {k: os.environ.get(k) for k in ("FACTORY_HOME", "FACTORY_PROJECT")}
        os.environ.update(FACTORY_HOME=str(home), FACTORY_PROJECT="demo")
        try:
            loader = importlib.machinery.SourceFileLoader("gate", str(BIN / "gate"))
            gate = importlib.util.module_from_spec(importlib.util.spec_from_loader("gate", loader))
            loader.exec_module(gate)
        finally:
            for k, v in saved.items():
                os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)

        left, fetches, real, said = list(errors), [], subprocess.run, io.StringIO()

        def run(cmd, **kw):
            if cmd[:2] == ["git", "fetch"]:
                fetches.append(cmd)
                if left:
                    return subprocess.CompletedProcess(cmd, 128, b"", left.pop(0).encode())
            return real(cmd, **kw)

        subprocess.run = run
        try:
            with contextlib.redirect_stderr(said):
                path = gate.clean_checkout({"id": "j1", "branch": "job"}, commit)
            code = 0
        except SystemExit as e:
            path, code = None, e.code
        finally:
            subprocess.run = real
        got = path and run_git(["git", "rev-parse", "HEAD"], cwd=path).stdout.strip()
        assert got in (None, commit), got
        return got, said.getvalue(), code, len(fetches)


def test_a_fetch_refused_once_is_run_again():
    got, said, code, fetches = checkout(REFUSED)
    assert got and code == 0 and fetches == 2, (got, said, code, fetches)


def test_a_refusal_that_lasts_still_stops_the_gate():
    got, said, code, fetches = checkout(*[REFUSED] * 100)
    assert got is None and code == 2 and 1 < fetches <= 10, (got, said, code, fetches)
    assert said.startswith("gate: `git fetch ") and "61/78ab: Permission denied" in said, said


def test_any_other_failure_stops_the_gate_at_once():
    for err in ("fatal: couldn't find remote ref refs/heads/job", "fatal: '/x' does not appear to be a git repository",
                "error: unable to write file .git/objects/61/78ab: No space left on device",
                "git@host: Permission denied (publickey)."):
        got, said, code, fetches = checkout(err)
        assert got is None and code == 2 and fetches == 1 and err in said, (err, got, said, code, fetches)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
