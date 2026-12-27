"""RM-111: the shared test helpers in testgit.py, and a guard that stops new local copies of them.

Tests use testgit.wait_until to poll instead of sleeping a fixed time, and testgit.clean_env so a child does not
inherit the caller's git or factory environment. The guard fails on a new local wait_for/wait_until or a new
"GIT_INDEX_FILE" scrub outside testgit.py. The LEGACY lists may only shrink.

Run from anywhere: python factory/test_helpers_guard.py
"""

import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "factory"))
from testgit import clean_env, wait_until  # noqa: E402

LOCAL_WAIT = re.compile(r"^\s*def (wait_for|wait_until)\(", re.M)
SCRUB = '"GIT_INDEX_FILE"'
# Files that still define their own wait helper or scrub the git env by hand. Move one onto testgit, then drop it here.
LEGACY_WAIT = {"factory/test_gate_cancel_docker.py"}
LEGACY_SCRUB = {
    "factory/run_harness.py",  # its entry was test_run.py until the harness moved out
    "factory/test_attack_protected_paths.py", "factory/test_contracts.py", "factory/test_evidence_proofs.py",
    "factory/test_evidence_separation.py", "factory/test_gate_cancel_docker.py", "factory/test_gate_ci_override.py",
    "factory/test_gate_properties.py", "factory/test_gate_properties_docker.py", "factory/test_holdouts.py",
    "factory/test_i321_policy.py", "factory/test_i327_gate_hash.py", "factory/test_mutation_docker.py",
    "factory/test_mutation_gate.py", "factory/test_mutation_lines.py", "factory/test_risk_tiers.py",
    "factory/test_rm109_archive.py", "factory/test_services_docker.py",
    "factory/test_setup.py", "factory/test_test_drive.py",
}


def scan():
    """Map each test file and the harness test_run.py imports (repo-relative) to its text, the guard itself left out."""
    files = [*sorted(ROOT.glob("factory/test_*.py")), *sorted(ROOT.glob("scripts/test_*.py")), ROOT / "factory/run_harness.py"]
    return {f.relative_to(ROOT).as_posix(): f.read_text(encoding="utf-8") for f in files if f.name != Path(__file__).name}


def test_clean_env_drops_git_and_factory_variables():
    names = ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "QUOTA_FILE", "FACTORY_RUNNER",
             "FACTORY_POLICY"]
    saved = {n: os.environ.get(n) for n in names}
    os.environ.update({n: "x" for n in names})
    try:
        env = clean_env(EXTRA="1")
    finally:
        for n, v in saved.items():
            os.environ.pop(n) if v is None else os.environ.__setitem__(n, v)
    assert not set(names) & set(env), sorted(set(names) & set(env))
    assert env["EXTRA"] == "1" and "PATH" in env


def test_wait_until_returns_the_value_or_raises_what():
    start = time.monotonic()
    assert wait_until(lambda: time.monotonic() - start > 0.1 and "done", timeout=5) == "done"
    try:
        wait_until(lambda: False, timeout=0.2, what="never came")
    except AssertionError as e:
        assert str(e) == "never came", e
    else:
        raise AssertionError("wait_until did not raise on timeout")
    try:
        wait_until(lambda: False, timeout=0.1, what=lambda: "late message")
    except AssertionError as e:
        assert str(e) == "late message", e


def test_no_new_local_wait_helpers_or_git_env_scrubs():
    files = scan()
    waits = {f for f, text in files.items() if LOCAL_WAIT.search(text)}
    scrubs = {f for f, text in files.items() if SCRUB in text}
    assert waits <= LEGACY_WAIT, f"use testgit.wait_until, not a local helper: {sorted(waits - LEGACY_WAIT)}"
    assert scrubs <= LEGACY_SCRUB, f"use testgit.clean_env, not a local scrub: {sorted(scrubs - LEGACY_SCRUB)}"
    # The lists only shrink: a file that no longer needs its entry must leave the list.
    assert LEGACY_WAIT <= waits, f"drop from LEGACY_WAIT: {sorted(LEGACY_WAIT - waits)}"
    assert LEGACY_SCRUB <= scrubs, f"drop from LEGACY_SCRUB: {sorted(LEGACY_SCRUB - scrubs)}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"ok {name}")
    print("all helper guard tests passed")
