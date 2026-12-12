"""`factory bench` (RM-099): diff paths and pytest results, splitting a change. No network, no model calls.

Run from anywhere: python factory/test_bench.py
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
TMP = Path(tempfile.mkdtemp(prefix="factory-bench-test-"))
HOME = TMP / "home"
os.environ["FACTORY_HOME"] = str(HOME)
import bench  # noqa: E402  factory/bin/bench.py, after FACTORY_HOME is set

GIT = ["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "-c", "commit.gpgsign=false"]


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


def change_repo(name, before, after, config=()):
    """(repo, base, fix): a repo whose one change turns the bytes files `before` into `after` (None deletes)."""
    repo = TMP / name
    repo.mkdir()
    subprocess.run(GIT + ["init", "-q", "-b", "main"], cwd=repo, check=True)
    for key, value in config:
        subprocess.run(["git", "config", key, value], cwd=repo, check=True)
    shas = []
    for files in (before, after):
        for f, data in files.items():
            path = repo / f
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True) if data is None else path.write_bytes(data)
        subprocess.run(GIT + ["add", "-A"], cwd=repo, check=True, capture_output=True)
        subprocess.run(GIT + ["commit", "-q", "-m", "c"], cwd=repo, check=True, capture_output=True)
        shas.append(subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True,
                                   text=True).stdout.strip())
    return repo, shas[0], shas[1]


def hidden_tests_at_base(repo, base, fix):
    patch = bench.split_change(repo, base, fix, bench.TEST_GLOBS)
    dest = TMP / (repo.name + "-co")
    bench.checkout(repo, base, dest)
    assert bench.put_hidden_tests(dest, base, patch), patch
    return patch, dest


def test_hidden_tests_keep_utf8_bytes():
    test = "def test_cafe():\n    assert 'caf\u00e9'\n".encode("utf-8")
    repo, base, fix = change_repo("utf8", {"a.txt": b"a\n"}, {"a.txt": b"b\n", "tests/test_cafe.py": test})
    _, dest = hidden_tests_at_base(repo, base, fix)
    got = (dest / "tests/test_cafe.py").read_bytes().replace(b"\r\n", b"\n")  # Windows: core.autocrlf
    assert got == test, got


def test_hidden_tests_carry_binary_fixtures_and_ignore_diff_config():
    png = bytes(range(256)) * 4
    repo, base, fix = change_repo(
        "binary", {"a.txt": b"a\n"},
        {"a.txt": b"b\n", "tests/img.png": png, "tests/test a.py": b"def test_a():\n    assert True\n"},
        config=[("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("core.quotePath", "true")])
    patch, dest = hidden_tests_at_base(repo, base, fix)
    assert (dest / "tests/img.png").read_bytes() == png
    assert sorted(bench.patch_files(patch)) == ["tests/img.png", "tests/test a.py"], patch


def test_runner_gets_only_test_modules_that_exist_after_the_change():
    repo, base, fix = change_repo(
        "fixtures", {"a.txt": b"a\n", "tests/test_old.py": b"def test_o():\n    pass\n"},
        {"a.txt": b"b\n", "tests/test_old.py": None, "tests/data/x.json": b"{}\n", "tests/conftest.py": b"\n",
         "tests/check_test.py": b"def test_c():\n    pass\n", "tests/test_new.py": b"def test_n():\n    pass\n"})
    patch = bench.split_change(repo, base, fix, bench.TEST_GLOBS)
    assert sorted(bench.patch_files(patch)) == ["tests/check_test.py", "tests/conftest.py", "tests/data/x.json",
                                                "tests/test_new.py", "tests/test_old.py"], patch
    assert sorted(bench.test_files(patch)) == ["tests/check_test.py", "tests/test_new.py"], patch


def test_split_change_reads_non_ascii_and_renamed_test_paths():
    test = "def test_cafe():\n    assert True\n".encode("utf-8")
    repo, base, fix = change_repo("cafe", {"a.txt": b"a\n"}, {"a.txt": b"b\n", "tests/test_café.py": test},
                                  config=[("core.quotePath", "true")])
    assert bench.patch_files(bench.split_change(repo, base, fix, bench.TEST_GLOBS)) == ["tests/test_café.py"]
    body = b"def test_r():\n    assert True\n" * 5
    repo, base, fix = change_repo("renamed", {"a.txt": b"a\n", "tests/test_old_name.py": body},
                                  {"a.txt": b"b\n", "tests/test_old_name.py": None, "tests/test_new_name.py": body},
                                  config=[("diff.renames", "copies")])
    patch = bench.split_change(repo, base, fix, bench.TEST_GLOBS)
    assert sorted(bench.patch_files(patch)) == ["tests/test_new_name.py", "tests/test_old_name.py"], patch


def test_split_change_drops_a_fix_that_changes_the_test_harness():
    for name, harness in (("h-src", "src/conftest.py"), ("h-cfg", "setup.cfg"), ("h-egg", "x.egg-info/entry_points.txt")):
        repo, base, fix = change_repo(name, {"a.txt": b"a\n"},
                                      {"a.txt": b"b\n", harness: b"x\n", "tests/test_n.py": b"def test_n():\n    pass\n"})
        try:
            bench.split_change(repo, base, fix, bench.TEST_GLOBS)
        except bench.Drop as e:
            assert str(e) == "fix changes test harness", (harness, e)
        else:
            raise AssertionError(f"a fix changing {harness} was kept")
    repo, base, fix = change_repo("h-tests", {"a.txt": b"a\n"},
                                  {"a.txt": b"b\n", "tests/conftest.py": b"x\n", "tests/test_n.py": b"x\n"})
    assert "tests/conftest.py" in bench.split_change(repo, base, fix, bench.TEST_GLOBS)  # a test-side harness is hidden


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
