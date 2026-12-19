"""The shared end-to-end harness (factory/run_harness.py) works from a test file other than test_run.py: importing
it gives this process its own temp folder, and onboarding a project on its stand-ins works (RM-001, test_run split
slice 1).

Run from anywhere: python factory/test_run_harness.py
Needs git and bash. No GitHub access and no model calls.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_harness as h  # noqa: E402


def test_the_harness_gets_its_own_temp_folder():
    assert h.TMP.name.startswith("factory-run-test-") and not any(h.TMP.iterdir()), list(h.TMP.iterdir())
    assert "test_run" not in sys.modules, "importing the harness must not load test_run.py's tests"


def test_onboarding_a_project_on_the_harness():
    h.set_up()
    res = h.factory("onboard", (h.TMP / "origin.git").as_posix(), "--name", "demo")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (h.WORK / "repo" / "AGENTS.md").exists(), "the repo was not cloned"
    assert h.config()["repo"] == (h.TMP / "origin.git").as_posix(), h.config()


if __name__ == "__main__":
    began = time.monotonic()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print(f"total  {time.monotonic() - began:.0f}s")
    print("all passed")
