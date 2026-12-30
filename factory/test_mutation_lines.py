"""The lines the job touched, for the mutation command (RM-090, slice 2): `mutate.touched_lines()` reads them from
`git diff --unified=0`, and the gate writes them to round-N/checks-mutation-lines.json, points the command's
FACTORY_MUTATION_LINES at it and adds MUTATION_LINES header lines to checks.md. The verdict rules do not change.
A stand-in command copies the file and prints the score: no mutation tool, model or network is needed.

Run from anywhere: python factory/test_mutation_lines.py
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
from mutate import touched_lines
from testgit import run_git  # noqa: E402


def test_touched_lines_on_fixed_diffs():
    new_file = ("diff --git a/app.py b/app.py\nnew file mode 100644\nindex 0000000..1111111\n--- /dev/null\n"
                "+++ b/app.py\n@@ -0,0 +1,3 @@\n+a\n+b\n+c\n")
    assert touched_lines(new_file) == {"app.py": [1, 2, 3]}
    modified = ("diff --git a/m.py b/m.py\nindex 1..2 100644\n--- a/m.py\n+++ b/m.py\n@@ -2 +2 @@\n-x\n+y\n"
                "@@ -9,2 +9,3 @@\n-p\n-q\n+++ b/fake\n+r\n+s\n@@ -1 +1 @@\n-z\n+w\n")
    assert touched_lines(modified) == {"m.py": [1, 2, 9, 10, 11]}, "sorted, de-duplicated; a +++ line in a hunk is content"
    deletion = "diff --git a/d.py b/d.py\nindex 1..2 100644\n--- a/d.py\n+++ b/d.py\n@@ -4,2 +3,0 @@\n-x\n-y\n"
    assert touched_lines(deletion) == {}
    deleted_file = ("diff --git a/gone.py b/gone.py\ndeleted file mode 100644\nindex 1..0\n--- a/gone.py\n"
                    "+++ /dev/null\n@@ -1,2 +0,0 @@\n-x\n-y\n")
    assert touched_lines(deleted_file) == {}
    space = "diff --git a/my file.py b/my file.py\nindex 1..2 100644\n--- a/my file.py\t\n+++ b/my file.py\t\n@@ -1 +1 @@\n-x\n+y\n"
    assert touched_lines(space) == {"my file.py": [1]}
    quoted = ('diff --git "a/q\\"x\\tz\\303\\251.py" "b/q\\"x\\tz\\303\\251.py"\nindex 1..2 100644\n'
              '--- "a/q\\"x\\tz\\303\\251.py"\n+++ "b/q\\"x\\tz\\303\\251.py"\n@@ -3,0 +4,2 @@\n+x\n+y\n')
    assert touched_lines(quoted) == {'q"x\tzé.py': [4, 5]}
    assert touched_lines(new_file + deleted_file + space) == {"app.py": [1, 2, 3], "my file.py": [1]}
    steer = ("diff --git a/m.py b/m.py\nindex 1..2 100644\n--- a/m.py\n+++ b/m.py\n@@ -1 +1,2 @@\n-x\n"
             "+s = '\x0c@@ -1 +900,5 @@'\n+y = 1  #  diff --git a/z b/z\r\n@@ -5,0 +6,2 @@\n+p\n+q\n")
    assert touched_lines(steer) == {"m.py": [1, 2, 6, 7]}, "only git's \\n ends a row: no fake header or hunk"


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.test")
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout


def gate_with(command, min_score, delete_only=False, git_env=None):
    """Run the local-mode gate as test_mutation_gate.py does, on a one-commit branch. The command gets COPY_TO, a
    path outside the worktree. Returns (exit code, checks.md, the copied lines file or None, the round folder's file)."""
    with tempfile.TemporaryDirectory(prefix="mutation-lines-") as d:
        tmp = Path(d)
        home, bare, clone, copy = tmp / "home", tmp / "origin.git", tmp / "clone", tmp / "copied.json"
        conf, jobs = home / "projects" / "demo", home / "work" / "demo" / "jobs"
        (jobs / "j1" / "round-1").mkdir(parents=True)
        conf.mkdir(parents=True)
        run_git(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
        run_git(["git", "clone", "-q", str(bare), str(clone)])
        (clone / "app.py").write_bytes(b"a = 1\nb = 2\nc = 3\nd = 4\n")
        (clone / "old.py").write_bytes(b"gone = 1\n")
        git(clone, "add", ".")
        git(clone, "commit", "-q", "-m", "init")
        git(clone, "push", "-q", "origin", "HEAD:main")
        git(clone, "checkout", "-q", "-b", "job")
        if delete_only:
            git(clone, "rm", "-q", "old.py")
        else:
            (clone / "app.py").write_bytes(b"a = 1\nb = 20\nc = 3\nd = 4\ne = 5\n")
            (clone / "new file.py").write_bytes(b"x = 1\ny = 2\n")
            git(clone, "add", ".")
        git(clone, "commit", "-q", "-m", "change")
        (conf / "config.json").write_text(json.dumps({"base_branch": "main", "repo": bare.as_posix(), "protected_paths": ["AGENTS.md"],
                                                      "mutation": {"command": command, "min_score": min_score}}))
        (conf / "checks.sh").write_text("exit 0\n", newline="\n")
        (jobs / "j1" / "job.json").write_text(json.dumps({"id": "j1", "worktree": str(clone), "round": 1, "branch": "job"}))
        env = {**os.environ, "FACTORY_HOME": str(home), "FACTORY_PROJECT": "demo", "PYTHONIOENCODING": "utf-8",
               "COPY_TO": str(copy), **(git_env or {})}
        env.pop("FACTORY_RUNNER", None)
        res = subprocess.run([sys.executable, str(BIN / "gate"), "j1"], env=env, capture_output=True, text=True)
        md = jobs / "j1" / "round-1" / "checks.md"
        written = jobs / "j1" / "round-1" / "checks-mutation-lines.json"
        return (res.returncode, md.read_text() if md.exists() else res.stdout + res.stderr,
                copy.read_bytes() if copy.exists() else None, written.read_bytes() if written.exists() else None)


def copies(score_line):
    """A stand-in mutation command: copy $FACTORY_MUTATION_LINES to $COPY_TO, then print `score_line`."""
    return [sys.executable, "-c", "import os, shutil; shutil.copyfile(os.environ['FACTORY_MUTATION_LINES'], "
            f"os.environ['COPY_TO']); print({score_line!r})"]


def test_the_command_gets_exactly_the_touched_lines():
    code, md, copied, written = gate_with(copies("MUTATION_SCORE: 90"), 80)
    assert code == 0 and md.startswith("GATE: PASS"), md
    assert copied is not None and copied == written, "FACTORY_MUTATION_LINES names the round folder's file"
    data = json.loads(copied)
    commit = re.search(r"^COMMIT: (\w+)$", md, re.M)[1]
    assert data["version"] == 1 and data["commit"] == commit and re.fullmatch(r"[0-9a-f]{40}", data["base"]), data
    assert data["lines"] == {"app.py": [2, 5], "new file.py": [1, 2]}, data
    header = md.split("\n\n", 1)[0].splitlines()
    i = next(n for n, line in enumerate(header) if line.startswith("MUTATION: "))
    assert header[i + 1] == "MUTATION_LINES: 4 lines in 2 files", header
    assert header[i + 2] == f"MUTATION_LINES_SHA256: {hashlib.sha256(copied).hexdigest()}", header


def test_ambient_diff_config_does_not_move_the_lines():
    ambient = {"GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": "diff.noprefix", "GIT_CONFIG_VALUE_0": "true",
               "GIT_CONFIG_KEY_1": "diff.interHunkContext", "GIT_CONFIG_VALUE_1": "10",
               "GIT_CONFIG_KEY_2": "diff.dstPrefix", "GIT_CONFIG_VALUE_2": "x/"}
    code, md, copied, _ = gate_with(copies("MUTATION_SCORE: 90"), 80, git_env=ambient)
    assert code == 0 and copied is not None, md
    assert json.loads(copied)["lines"] == {"app.py": [2, 5], "new file.py": [1, 2]}, copied


def test_a_low_score_still_fails():
    code, md, copied, _ = gate_with(copies("MUTATION_SCORE: 50"), 80)
    assert code == 1 and md.startswith("GATE: FAIL") and "MUTATION: 50.0 (minimum 80" in md, md
    assert copied is not None and "MUTATION_LINES: 4 lines in 2 files" in md, md


def test_a_deletion_only_change_still_needs_a_score():
    code, md, copied, written = gate_with(copies("no mutants to run"), 0, delete_only=True)
    assert code == 1 and md.startswith("GATE: FAIL") and "MUTATION: no score" in md, md
    assert copied is not None and json.loads(copied)["lines"] == {}, "the command still ran, with an empty map"
    assert "MUTATION_LINES: 0 lines in 0 files" in md, md


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
