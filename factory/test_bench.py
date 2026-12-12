"""`factory bench` (RM-099): diff paths and pytest results. No network, no model calls.

Run from anywhere: python factory/test_bench.py
"""

import os
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
TMP = Path(tempfile.mkdtemp(prefix="factory-bench-test-"))
HOME = TMP / "home"
os.environ["FACTORY_HOME"] = str(HOME)
import bench  # noqa: E402  factory/bin/bench.py, after FACTORY_HOME is set


def test_clean_brief_and_parse_results():
    assert bench.clean_brief("Fix it.\n```py\nx = 1\n```\ndiff --git a/x b/x\n+++ b/x\nDone.") == "Fix it.\n\nDone."
    out = "PASSED tests/a.py::t1\nFAILED tests/a.py::t2 - AssertionError\nERROR tests/b.py\nnoise"
    assert bench.parse_results(out) == {"tests/a.py::t1": "PASSED", "tests/a.py::t2": "FAILED", "tests/b.py": "ERROR"}


def test_diff_paths_sort_into_test_modules_and_harness_files():
    for path in ("conftest.py", "pkg/conftest.py", "pytest.ini", "a/x.pth", "x-1.0.dist-info/entry_points.txt",
                 "src/y.egg-info/PKG-INFO"):
        assert bench.is_harness(path), path
    for path in ("src/app.py", "conftest.txt", "dist-info/x.py"):
        assert not bench.is_harness(path), path
    assert bench.is_test("tests/data.json", bench.TEST_GLOBS) and bench.is_test("pkg/test_a.py", bench.TEST_GLOBS)
    assert not bench.is_test("src/app.py", bench.TEST_GLOBS)
    patch = ("diff --git a/tests/test_a.py b/tests/test_a.py\n--- a/tests/test_a.py\n+++ b/tests/test_a.py\n"
             "diff --git a/tests/my dir/b_test.py b/tests/my dir/b_test.py\n"
             "diff --git a/tests/test_gone.py b/tests/test_gone.py\ndeleted file mode 100644\n"
             "diff --git a/tests/conftest.py b/tests/conftest.py\n")
    assert bench.patch_entries(patch) == [("tests/test_a.py", False), ("tests/my dir/b_test.py", False),
                                          ("tests/test_gone.py", True), ("tests/conftest.py", False)]
    assert bench.patch_files(patch)[-1] == "tests/conftest.py"
    assert bench.test_files(patch) == ["tests/test_a.py", "tests/my dir/b_test.py"]  # no deleted file, no conftest


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
