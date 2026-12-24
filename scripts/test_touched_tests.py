"""Check scripts/touched_tests.py, the builder's own checks for this repo (#473): which test files cover a changed
file, and that config/self.example/checks.sh without FACTORY_GATE runs only those, measured from the job's base. Uses
factory/test_self_checks.py's temporary trees, never the real suite.

Run from anywhere: python scripts/test_touched_tests.py
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "factory"))
import test_self_checks as sc  # noqa: E402
from touched_tests import covering  # noqa: E402


def test_a_test_file_covers_its_own_path_and_files_named_as_a_word():
    tests = ["factory/test_gate_properties.py", "factory/test_gateway.py", "factory/test_run.py",
             "factory/test_self_checks.py", "scripts/test_factory_onboard.py", "scripts/test_touched_tests.py"]
    assert covering(["factory/bin/gate"], tests) == ["factory/test_gate_properties.py"]  # a word, not a prefix
    assert covering(["factory/checks.sh", "scripts/touched_tests.py"], tests) == [
        "factory/test_self_checks.py", "scripts/test_touched_tests.py"]
    assert covering(["factory/bin/run", "factory/test_run.py"], tests) == []  # CI runs the engine suite
    assert covering(["scripts/test_touched_tests.py", "README.md"], tests) == ["scripts/test_touched_tests.py"]
    assert covering(["scripts/factory-onboard.py"], tests) == ["scripts/test_factory_onboard.py"]  # a hyphen is a _
    harness = ["factory/test_bench.py", "factory/test_run.py", "factory/test_run_harness.py", "factory/test_test_drive.py"]
    assert covering(["factory/run_harness.py"], harness) == [t for t in harness if t != "factory/test_run.py"]


def test_a_test_file_that_imports_or_names_a_changed_bin_module_covers_it():
    text = {"factory/test_i323.py": 'SourceFileLoader("job_mod", str(BIN / "job"))\nmod.header = lambda: 0\n',
            "factory/test_doc.py": "import proc  # noqa\n", "factory/test_config_doc.py": "import json\n",
            "factory/test_other.py": 'job = {"id": 1}  # job, not the module\n', "factory/test_run.py": "import proc\n"}
    tests = sorted(text)
    assert covering(["factory/bin/job"], tests, text.get) == ["factory/test_i323.py"]  # row 63
    assert covering(["factory/bin/job"], tests) == []  # without the text, names only
    assert covering(["factory/bin/proc.py"], tests, text.get) == ["factory/test_config_doc.py", "factory/test_doc.py"]
    assert covering(["factory/config.json"], tests, text.get) == ["factory/test_config_doc.py"]  # row 62
    assert covering(["scripts/bin/job"], tests, text.get) == []  # only factory/bin


def test_the_builders_run_covers_only_what_the_branch_changed():
    tmp = sc.tree({"factory/test_gate_x.py": "raise SystemExit(1)\n", "factory/test_widget.py": sc.PASSING,
                   "factory/bin/widget": "x\n"})
    try:
        sc.git(tmp, "init", "-q")
        sc.git(tmp, "add", "-A")
        sc.git(tmp, "commit", "-q", "-m", "base")
        sc.git(tmp, "update-ref", "refs/remotes/origin/main", "HEAD")
        r = sc.checks(tmp, FACTORY_GATE=None)  # nothing changed: nothing runs, not even the failing file
        assert r.returncode == 0 and "no test file covers" in r.stdout, r.stdout + r.stderr
        (tmp / "factory" / "bin" / "widget").write_text("y\n")  # uncommitted counts
        (tmp / "scripts" / "test_new.py").write_text(sc.PASSING)  # untracked counts
        r = sc.checks(tmp, FACTORY_GATE=None)
        assert r.returncode == 0, r.stdout + r.stderr
        ran = [ln[3:] for ln in r.stdout.splitlines() if ln.startswith("== ")]
        assert ran == ["factory/test_widget.py", "scripts/test_new.py"], r.stdout
        sc.git(tmp, "add", "-A")
        sc.git(tmp, "commit", "-q", "-m", "change the gate")  # committed counts, and a failing covered file fails
        (tmp / "factory" / "bin" / "gate").write_text("x\n")
        r = sc.checks(tmp, FACTORY_GATE=None)
        assert r.returncode != 0 and "== factory/test_gate_x.py" in r.stdout, r.stdout + r.stderr
        assert not (tmp / "factory" / "test_run.ran").exists(), "the builder's run ran factory/test_run.py"
        r = sc.checks(tmp)  # the gate runs everything: the failing file too
        assert r.returncode != 0 and "== factory/test_gate_x.py" in r.stdout, r.stdout + r.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_the_base_is_factory_base_or_a_clones_one_origin_branch():
    tmp = sc.tree({"factory/test_widget.py": sc.PASSING, "factory/bin/widget": "x\n"})
    try:
        sc.git(tmp, "init", "-q")
        sc.git(tmp, "add", "-A")
        sc.git(tmp, "commit", "-q", "-m", "base")
        sc.git(tmp, "update-ref", "refs/remotes/origin/sprint", "HEAD")  # a docker job's clone has only its base
        (tmp / "factory" / "bin" / "widget").write_text("y\n")
        r = sc.checks(tmp, FACTORY_GATE=None)
        ran = [ln[3:] for ln in r.stdout.splitlines() if ln.startswith("== ")]
        assert r.returncode == 0 and ran == ["factory/test_widget.py"], r.stdout + r.stderr
        sc.git(tmp, "update-ref", "refs/remotes/origin/main", "HEAD")  # local mode: the engine names the base
        r = sc.checks(tmp, FACTORY_GATE=None, FACTORY_BASE="origin/nowhere")
        assert r.returncode == 0 and "cannot tell what changed since origin/nowhere" in r.stdout, r.stdout + r.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_without_a_base_the_builders_run_is_the_others_suite_as_before():
    tmp = sc.tree()  # not a git repo
    try:
        r = sc.checks(tmp, FACTORY_GATE=None)
        assert r.returncode == 0 and "cannot tell what changed" in r.stdout, r.stdout + r.stderr
        assert "== scripts/test_fine.py" in r.stdout and not (tmp / "factory" / "test_run.ran").exists(), r.stdout
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
