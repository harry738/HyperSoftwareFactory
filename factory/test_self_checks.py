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
from testgit import run_git  # noqa: E402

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
    run_git(["git", "-c", "user.email=t@example.test", "-c", "user.name=t", *args], cwd=tmp)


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


# Holds a lock file for a second and fails if another *_docker.py holds it: the docker files run one at a time.
DOCKER = ("import os, time, pathlib\n"
          "lock = pathlib.Path(__file__).with_name('docker.lock')\n"
          "fd = os.open(lock, os.O_CREAT | os.O_EXCL)\n"
          "time.sleep(1); os.close(fd); lock.unlink()\n"
          "pathlib.Path(__file__).with_suffix('.ran').write_text('ran')\n")


def test_parallel_others_runs_every_file_and_docker_files_one_at_a_time():
    extra = {f"factory/test_{i}_docker.py": DOCKER for i in range(3)}
    extra.update({f"scripts/test_p{i}.py": PASSING for i in range(6)})
    tmp = tree(extra)
    try:
        r = checks(tmp, FACTORY_TEST_JOBS="4")
        assert r.returncode == 0, r.stdout + r.stderr
        assert all((tmp / "factory" / f"test_{i}_docker.ran").exists() for i in range(3)), r.stdout + r.stderr
        for name in [*extra, "scripts/test_fine.py", "factory/test_env.py"]:
            assert r.stdout.count(f"== {name}\n") == 1, (name, r.stdout)
        assert not (tmp / "factory" / "test_run.ran").exists(), "checks.sh ran factory/test_run.py"
    finally:
        shutil.rmtree(tmp)


def test_a_failure_fails_closed_and_is_named_last_serial_or_parallel():
    for jobs in ("1", "4"):
        tmp = tree({"scripts/test_bad.py": "print('bad says why')\nraise SystemExit(3)\n",
                    **{f"scripts/test_p{i}.py": PASSING for i in range(4)}})
        try:
            r = checks(tmp, FACTORY_TEST_JOBS=jobs)
            assert r.returncode == 3, (jobs, r.stdout + r.stderr)
            assert r.stderr.rstrip().splitlines()[-1] == "test.sh: FAILED scripts/test_bad.py (exit 3)", (jobs, r.stderr)
            assert "== scripts/test_bad.py\nbad says why" in r.stdout, (jobs, r.stdout)
            assert "all test files passed" not in r.stdout, (jobs, r.stdout)
        finally:
            shutil.rmtree(tmp)


def test_a_bad_job_count_is_refused():
    tmp = tree()
    try:
        r = checks(tmp, FACTORY_TEST_JOBS="many")
        assert r.returncode == 2 and "FACTORY_TEST_JOBS" in r.stderr, r.stdout + r.stderr
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
