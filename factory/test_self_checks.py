"""Check that this repo's example gate checks, config/self.example/checks.sh, run
the `others` suite for the gate (FACTORY_GATE=1): a failing test file still fails
them, a clean tree passes, factory/test_run.py is not run, and the tests never see
FACTORY_HOME or FACTORY_PROJECT. Without FACTORY_GATE (the builder's own run and
its Stop hook, #473) they run scripts/touched_tests.py, tested in
scripts/test_touched_tests.py. Runs copies of the real checks.sh, scripts/test.sh
and scripts/touched_tests.py against stand-in test files in a temporary tree,
never the real suite.

Run from anywhere: python factory/test_self_checks.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import proc  # noqa: E402

PASSING = "print('ok')\n"
# Leaves a marker and fails, so running it shows both in the marker and the exit code.
ENGINE = "from pathlib import Path\nPath(__file__).with_name('test_run.ran').write_text('ran')\nraise SystemExit(1)\n"
NO_FACTORY_ENV = (
    "import os, sys\n"
    "seen = [k for k in ('FACTORY_HOME', 'FACTORY_PROJECT') if k in os.environ]\n"
    "sys.exit(f'saw {seen}' if seen else 0)\n"
)


def tree(extra=None):
    """A temporary tree with copies of the real checks.sh and scripts/test.sh and stand-in tests."""
    tmp = Path(tempfile.mkdtemp(prefix="self-checks-"))
    (tmp / "scripts").mkdir()
    (tmp / "factory").mkdir()
    shutil.copy(ROOT / "config" / "self.example" / "checks.sh", tmp / "checks.sh")
    shutil.copy(ROOT / "scripts" / "test.sh", tmp / "scripts" / "test.sh")
    shutil.copy(ROOT / "scripts" / "touched_tests.py", tmp / "scripts" / "touched_tests.py")
    files = {"scripts/test_fine.py": PASSING, "factory/test_env.py": NO_FACTORY_ENV, "factory/test_run.py": ENGINE, **(extra or {})}
    for name, body in files.items():
        (tmp / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp / name).write_text(body, encoding="utf-8", newline="\n")
    return tmp


def checks(tmp, **env):
    env = {"FACTORY_GATE": "1", "FACTORY_BASE": None, **env}  # the engine's FACTORY_BASE is not this tree's
    return subprocess.run([proc.bash(), "checks.sh"], cwd=tmp, capture_output=True, text=True,
                          env={k: v for k, v in {**os.environ, **env}.items() if v is not None})


def git(tmp, *args):
    subprocess.run(["git", "-c", "user.email=t@example.test", "-c", "user.name=t", *args], cwd=tmp, check=True,
                   capture_output=True)


def test_clean_tree_passes_without_running_test_run():
    tmp = tree()
    try:
        r = checks(tmp)
        assert r.returncode == 0, r.stdout + r.stderr
        assert not (tmp / "factory" / "test_run.ran").exists(), "checks.sh ran factory/test_run.py"
        assert "all test files passed (others)" in r.stdout, r.stdout
    finally:
        shutil.rmtree(tmp)


def test_a_failing_test_file_fails_the_checks():
    tmp = tree({"scripts/test_bad.py": "raise SystemExit(1)\n"})
    try:
        r = checks(tmp)
        assert r.returncode != 0, r.stdout + r.stderr
    finally:
        shutil.rmtree(tmp)


def test_tests_see_no_factory_variables():
    tmp = tree()
    try:
        r = checks(tmp, FACTORY_HOME=str(tmp), FACTORY_PROJECT="project-alpha")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "== factory/test_env.py" in r.stdout, r.stdout
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
