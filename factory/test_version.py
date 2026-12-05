"""Tests for factory/bin/version.py and `factory --version` (RM-108). CI runs this through scripts/test.sh:
it is also the release check that factory/VERSION is valid SemVer and CHANGELOG.md has its section."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
REPO = BIN.parent.parent
sys.path.insert(0, str(BIN))
import version  # noqa: E402


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                   cwd=cwd, check=True, capture_output=True)


def fake_factory(tmp, text="0.1.0\n"):
    factory = Path(tmp) / "factory"
    factory.mkdir()
    (factory / "VERSION").write_text(text, encoding="utf-8")
    return factory


def without_revision_env(fn):
    saved = os.environ.pop("HSF_REVISION", None)
    try:
        return fn()
    finally:
        if saved is not None:
            os.environ["HSF_REVISION"] = saved


def test_version_file_is_semver_and_changelog_has_its_section():
    v = version.read_version()
    assert version.is_semver(v), v
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## \[{re.escape(v)}\]", changelog, re.M), f"CHANGELOG.md has no '## [{v}]' section"
    assert re.search(r"^## \[Unreleased\]", changelog, re.M), "CHANGELOG.md has no '## [Unreleased]' section"


def test_semver_validation():
    for good in ["0.1.0", "1.2.3", "10.20.30", "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-0.3.7", "1.0.0+20130313144700",
                 "1.0.0-beta+exp.sha.5114f85"]:
        assert version.is_semver(good), good
    for bad in ["", "1", "1.2", "v1.2.3", "01.2.3", "1.02.3", "1.2.3-", "1.2.3-01", "1.2.3+", "1.2.3+a..b", " 1.2.3",
                "1.2.3.4", "1.2.3-alpha_1"]:
        assert not version.is_semver(bad), bad


def test_bad_version_file_is_refused():
    for text in ["1.2\n", "v0.1.0\n", "0.1.0+abc\n", ""]:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                version.read_version(fake_factory(tmp, text))
            except ValueError:
                continue
            raise AssertionError(f"accepted {text!r}")


def test_identity_without_git_uses_hsf_revision_else_unknown():
    with tempfile.TemporaryDirectory() as tmp:
        factory = fake_factory(tmp)
        assert without_revision_env(lambda: version.identity(factory)) == "0.1.0+unknown"
        for env, want in [("abc1234", "0.1.0+abc1234"), ("abc1234.dirty", "0.1.0+abc1234.dirty"),
                          ("bad value!", "0.1.0+unknown"), ("a..b", "0.1.0+unknown"), ("", "0.1.0+unknown")]:
            os.environ["HSF_REVISION"] = env
            try:
                assert version.identity(factory) == want, (env, version.identity(factory))
            finally:
                del os.environ["HSF_REVISION"]


def test_identity_with_git_is_commit_and_dirty():
    with tempfile.TemporaryDirectory() as tmp:
        factory = fake_factory(tmp)
        git(tmp, "init", "-q")
        git(tmp, "add", ".")
        git(tmp, "commit", "-q", "-m", "init")
        sha = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=tmp, capture_output=True,
                             text=True, check=True).stdout.strip()
        os.environ["HSF_REVISION"] = "ignored"  # git wins over the env fallback
        try:
            assert version.identity(factory) == f"0.1.0+{sha}", version.identity(factory)
            (Path(tmp) / "untracked.txt").write_text("x", encoding="utf-8")
            assert version.identity(factory) == f"0.1.0+{sha}"  # untracked files do not count
            (factory / "VERSION").write_text("0.1.0\n\n", encoding="utf-8")
            assert version.identity(factory) == f"0.1.0+{sha}.dirty"
        finally:
            del os.environ["HSF_REVISION"]


def test_copy_inside_another_repo_is_not_that_repos_commit():
    with tempfile.TemporaryDirectory() as tmp:
        git(tmp, "init", "-q")
        (Path(tmp) / "x").write_text("x", encoding="utf-8")
        git(tmp, "add", ".")
        git(tmp, "commit", "-q", "-m", "init")
        nested = Path(tmp) / "vendor"
        nested.mkdir()
        factory = fake_factory(nested)
        assert without_revision_env(lambda: version.identity(factory)) == "0.1.0+unknown"


def test_identity_without_git_on_path_does_not_crash():
    with tempfile.TemporaryDirectory() as tmp:
        factory = fake_factory(tmp)
        saved = os.environ["PATH"]
        os.environ["PATH"] = tmp  # no git here
        try:
            assert without_revision_env(lambda: version.identity(factory)) == "0.1.0+unknown"
        finally:
            os.environ["PATH"] = saved


def test_factory_version_command():
    env = {k: v for k, v in os.environ.items() if k != "HSF_REVISION"}
    out = subprocess.run([sys.executable, str(BIN / "factory"), "--version"], capture_output=True, text=True,
                         env=env, stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stderr
    v = re.escape(version.read_version())
    assert re.fullmatch(rf"hsf {v}\+([0-9a-f]{{7,40}}(\.dirty)?|unknown)\n", out.stdout), out.stdout


def test_ci_runs_the_suite_when_only_the_changelog_changes():
    # The docs-only classifier in tests.yml must count CHANGELOG.md as code, or the
    # changelog check above is skipped on a pull request that changes only CHANGELOG.md.
    workflow = (REPO / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    lines = workflow.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "is_docs() {")
    indent = lines[start][:len(lines[start]) - len(lines[start].lstrip())]
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == indent + "}")
    func = "".join(line + chr(10) for line in lines[start:end + 1])
    bash = shutil.which("bash")
    assert bash, "bash is needed to check the CI docs-only classifier"
    script = func + 'for p in "$@"; do if is_docs "$p"; then echo "$p docs"; else echo "$p code"; fi; done\n'
    out = subprocess.run([bash, "-c", script, "is_docs", "CHANGELOG.md", "README.md", "factory/VERSION"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[:3] == ["CHANGELOG.md code", "README.md docs", "factory/VERSION code"], out.stdout


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"ok {name}")
    print("all version tests passed")
