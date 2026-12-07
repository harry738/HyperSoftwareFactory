"""Tests for factory/bin/version.py and `factory --version` (RM-108). CI runs this through scripts/test.sh:
it is also the release check that factory/VERSION is valid SemVer and CHANGELOG.md has its section."""

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
REPO = BIN.parent.parent
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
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
    bash = proc.bash()
    script = func + 'for p in "$@"; do if is_docs "$p"; then echo "$p docs"; else echo "$p code"; fi; done\n'
    out = subprocess.run([bash, "-c", script, "is_docs", "CHANGELOG.md", "README.md", "factory/VERSION"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[:3] == ["CHANGELOG.md code", "README.md docs", "factory/VERSION code"], out.stdout


def test_repo_changelog_fragments_are_valid():
    version.check_fragments(REPO / "changelog.d")


def test_fragment_rejects_invalid_inputs():
    bad_cases = [
        "",
        "   \n\n  ",
        "### Added\n\n- Added a feature without a number.\n",
        "### Added\n\n- `RM-12`: too few digits.\n",
        "### Added\n\n- `RM-abc`: non-numeric.\n",
        "### Added\n\n- ARM-108: prefix should not match.\n",
        "- `RM-108`: bullet before any heading.\n",
        "### Misc\n\n- `RM-108`: unknown category.\n",
        "## [0.2.0]\n\n- `RM-108`: release heading not allowed.\n",
        "### Added\n",
        "### Added\n\n### Fixed\n\n- `RM-108`: previous section was empty.\n",
        "### Added\n\n-   \n",
        "### Added\n\n-`RM-108`: missing space after dash.\n",
        "### Added\n\nStray prose line with RM-108.\n",
        "### Added\n\n- `RM-108`: first line.\n\n  orphan continuation.\n",
        "### Added\n\n- `RM-108`: valid bullet.\n- Missing RM on second bullet.\n",
    ]
    for bad in bad_cases:
        try:
            version.parse_fragment(bad, name="bad.md")
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid fragment: {bad!r}")

    # Fail-then-pass: adding an RM number and valid heading passes.
    good = version.parse_fragment("### Added\n\n- `RM-108`: valid entry.\n  continued line.\n", name="good.md")
    assert good == [("Added", "- `RM-108`: valid entry.\n  continued line.")], good


def test_fragment_directory_rejects_bad_files():
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "changelog.d"
        d.mkdir()
        (d / "README.md").write_text("# ignored\n", encoding="utf-8")
        (d / ".gitkeep").write_text("", encoding="utf-8")
        assert version.check_fragments(d) == []

        # Non-.md file rejected
        bad_txt = d / "notes.txt"
        bad_txt.write_text("### Added\n\n- `RM-108`: wrong suffix.\n", encoding="utf-8")
        try:
            version.check_fragments(d)
            raise AssertionError("accepted non-.md file")
        except ValueError:
            pass
        bad_txt.unlink()

        # Subdirectory rejected
        sub = d / "nested"
        sub.mkdir()
        try:
            version.check_fragments(d)
            raise AssertionError("accepted subdirectory")
        except ValueError:
            pass
        sub.rmdir()

        # Invalid UTF-8 rejected
        bad_utf8 = d / "bad-utf8.md"
        bad_utf8.write_bytes(b"\xff\xfe")
        try:
            version.check_fragments(d)
            raise AssertionError("accepted non-UTF-8 fragment")
        except ValueError:
            pass
        bad_utf8.unlink()

        # Symlink rejected (skip symlink creation only if OS denies unprivileged symlinks)
        outside = Path(tmp) / "outside.md"
        outside.write_text("### Added\n\n- `RM-108`: symlinked.\n", encoding="utf-8")
        link = d / "link.md"
        try:
            link.symlink_to(outside)
        except OSError:
            link = None
        if link is not None:
            try:
                version.check_fragments(d)
                raise AssertionError("accepted symlinked fragment")
            except ValueError:
                pass
            link.unlink()


def test_fold_merges_categories_deletes_fragments_and_is_idempotent():
    base_changelog = (
        "# Changelog\r\n\r\n"
        "## [Unreleased]\r\n\r\n"
        "### Added\r\n\r\n"
        "- `RM-001`: existing feature.\r\n\r\n"
        "### Fixed\r\n\r\n"
        "- `RM-002`: existing fix.\r\n\r\n"
        "## [0.1.0]\r\n\r\n"
        "Baseline.\r\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cl = root / "CHANGELOG.md"
        cl.write_bytes(base_changelog.encode("utf-8"))
        d = root / "changelog.d"
        d.mkdir()
        (d / "README.md").write_text("# readme\n", encoding="utf-8")
        (d / "01-alpha.md").write_text(
            "### Added\n\n- `RM-108`: new feature A.\n\n### Changed\n\n- `RM-108`: changed behavior.\n",
            encoding="utf-8",
        )
        (d / "02-beta.md").write_text(
            "### Fixed\n\n- `RM-109`: fixed bug B.\n  with details.\n\n### Security\n\n- `RM-110`: hardened gate.\n",
            encoding="utf-8",
        )

        folded = version.fold_changelog(cl, d)
        assert [p.name for p in folded] == ["01-alpha.md", "02-beta.md"], folded
        assert not (d / "01-alpha.md").exists() and not (d / "02-beta.md").exists()
        assert (d / "README.md").exists()

        after_first = cl.read_bytes()
        assert b"\r\n" in after_first  # preserves existing CRLF line endings
        expected = (
            "# Changelog\r\n\r\n"
            "## [Unreleased]\r\n\r\n"
            "### Added\r\n\r\n"
            "- `RM-001`: existing feature.\r\n"
            "- `RM-108`: new feature A.\r\n\r\n"
            "### Changed\r\n\r\n"
            "- `RM-108`: changed behavior.\r\n\r\n"
            "### Fixed\r\n\r\n"
            "- `RM-002`: existing fix.\r\n"
            "- `RM-109`: fixed bug B.\r\n"
            "  with details.\r\n\r\n"
            "### Security\r\n\r\n"
            "- `RM-110`: hardened gate.\r\n\r\n"
            "## [0.1.0]\r\n\r\n"
            "Baseline.\r\n"
        ).encode("utf-8")
        assert after_first == expected, after_first.decode("utf-8")

        # Second fold is a no-op
        assert version.fold_changelog(cl, d) == []
        assert cl.read_bytes() == after_first

        # Crash-recovery idempotency: re-folding an already-present bullet does not duplicate it
        (d / "01-alpha.md").write_text("### Added\n\n- `RM-108`: new feature A.\n", encoding="utf-8")
        assert [p.name for p in version.fold_changelog(cl, d)] == ["01-alpha.md"]
        assert not (d / "01-alpha.md").exists()
        assert cl.read_bytes() == after_first

        # Empty [Unreleased] right after a release creates the first category cleanly
        empty_cl = root / "EMPTY.md"
        empty_cl.write_text("# Changelog\n\n## [Unreleased]\n\n## [0.2.0]\n\nReleased.\n", encoding="utf-8")
        (d / "03-gamma.md").write_text("### Added\n\n- `RM-111`: first after release.\n", encoding="utf-8")
        assert [p.name for p in version.fold_changelog(empty_cl, d)] == ["03-gamma.md"]
        assert empty_cl.read_text(encoding="utf-8") == (
            "# Changelog\n\n## [Unreleased]\n\n### Added\n\n- `RM-111`: first after release.\n\n## [0.2.0]\n\nReleased.\n"
        )


def test_fold_fails_closed_without_partial_writes():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cl = root / "CHANGELOG.md"
        original = "# Changelog\n\n## [Unreleased]\n\n### Added\n\n- `RM-001`: existing.\n"
        cl.write_text(original, encoding="utf-8")
        d = root / "changelog.d"
        d.mkdir()
        good = d / "01-good.md"
        bad = d / "02-bad.md"
        good.write_text("### Added\n\n- `RM-108`: valid.\n", encoding="utf-8")
        bad.write_text("### Added\n\n- missing RM number.\n", encoding="utf-8")

        try:
            version.fold_changelog(cl, d)
            raise AssertionError("fold succeeded with an invalid fragment")
        except ValueError:
            pass
        assert cl.read_text(encoding="utf-8") == original
        assert good.exists() and bad.exists()

        # Broken CHANGELOG.md (missing Unreleased or duplicate category) fails closed without deleting valid fragments
        bad.unlink()
        for broken_cl in [
            "# Changelog\n\n## [0.1.0]\n\nNo unreleased section.\n",
            "# Changelog\n\n## [Unreleased]\n\n## [Unreleased]\n\n## [0.1.0]\n",
            "# Changelog\n\n## [Unreleased]\n\n### Added\n\n- `RM-001`: a\n\n### Added\n\n- `RM-002`: b\n",
        ]:
            cl.write_text(broken_cl, encoding="utf-8")
            try:
                version.fold_changelog(cl, d)
                raise AssertionError(f"fold succeeded on broken changelog: {broken_cl!r}")
            except ValueError:
                pass
            assert good.exists()


def test_version_cli_check_and_fold():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cl = root / "CHANGELOG.md"
        cl.write_text("# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n", encoding="utf-8")
        d = root / "changelog.d"
        d.mkdir()
        frag = d / "pr-1.md"
        frag.write_text("### Added\n\n- no RM number\n", encoding="utf-8")

        r_check_bad = subprocess.run([sys.executable, str(BIN / "version.py"), "check", "--dir", str(d)],
                                     capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert r_check_bad.returncode == 1, r_check_bad.stdout + r_check_bad.stderr

        r_fold_bad = subprocess.run(
            [sys.executable, str(BIN / "version.py"), "fold", "--dir", str(d), "--changelog", str(cl)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
        )
        assert r_fold_bad.returncode == 1, r_fold_bad.stdout + r_fold_bad.stderr
        assert frag.exists()

        # Fix the fragment (fail-then-pass)
        frag.write_text("### Added\n\n- `RM-108`: CLI fold test.\n", encoding="utf-8")
        r_check_ok = subprocess.run([sys.executable, str(BIN / "version.py"), "check", "--dir", str(d)],
                                    capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert r_check_ok.returncode == 0, r_check_ok.stderr

        r_fold_ok = subprocess.run(
            [sys.executable, str(BIN / "version.py"), "fold", "--dir", str(d), "--changelog", str(cl)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
        )
        assert r_fold_ok.returncode == 0, r_fold_ok.stderr
        assert not frag.exists()
        assert "`RM-108`: CLI fold test." in cl.read_text(encoding="utf-8")

        r_fold_again = subprocess.run(
            [sys.executable, str(BIN / "version.py"), "fold", "--dir", str(d), "--changelog", str(cl)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
        )
        assert r_fold_again.returncode == 0, r_fold_again.stderr
        assert "no fragments to fold" in r_fold_again.stdout


def test_parallel_pr_changelog_fragments_do_not_conflict():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        git(root, "init", "-q", "-b", "main")
        (root / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n", encoding="utf-8")
        d = root / "changelog.d"
        d.mkdir()
        (d / "README.md").write_text("# fragments\n", encoding="utf-8")
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", "base")

        git(root, "checkout", "-q", "-b", "pr-a", "main")
        (d / "pr-a.md").write_text("### Added\n\n- `RM-101`: change from PR A.\n", encoding="utf-8")
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", "PR A")

        git(root, "checkout", "-q", "-b", "pr-b", "main")
        (d / "pr-b.md").write_text("### Fixed\n\n- `RM-102`: fix from PR B.\n", encoding="utf-8")
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", "PR B")

        git(root, "checkout", "-q", "main")
        git(root, "merge", "--no-ff", "-q", "-m", "merge PR A", "pr-a")
        git(root, "merge", "--no-ff", "-q", "-m", "merge PR B", "pr-b")

        folded = version.fold_changelog(root / "CHANGELOG.md", d)
        assert [p.name for p in folded] == ["pr-a.md", "pr-b.md"], folded
        text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        assert "- `RM-101`: change from PR A." in text
        assert "- `RM-102`: fix from PR B." in text
        assert version.fold_changelog(root / "CHANGELOG.md", d) == []


def test_fold_serializes_concurrent_processes_and_releases_on_error():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cl = root / "CHANGELOG.md"
        cl.write_text("# Changelog\n\n## [Unreleased]\n\n### Added\n\n- `RM-001`: existing.\n\n## [0.1.0]\n",
                      encoding="utf-8")
        d = root / "changelog.d"
        d.mkdir()
        (d / "01-a.md").write_text("### Added\n\n- `RM-101`: from A.\n", encoding="utf-8")

        # Hold the fold lock to simulate Run A mid-transaction; Run B must wait and never read stale inputs.
        with version._fold_lock(cl):
            child = subprocess.Popen(
                [sys.executable, str(BIN / "version.py"), "fold", "--dir", str(d), "--changelog", str(cl)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL,
            )
            time.sleep(0.6)
            assert child.poll() is None, ("second fold did not wait for the lock", child.communicate())
            assert (d / "01-a.md").exists()

            # Simulate Run A finishing: writes RM-101 + RM-102, deletes 01-a.md, then a new fragment 03-c.md arrives.
            cl.write_text(
                "# Changelog\n\n## [Unreleased]\n\n### Added\n\n- `RM-001`: existing.\n"
                "- `RM-101`: from A.\n- `RM-102`: from B.\n\n## [0.1.0]\n",
                encoding="utf-8",
            )
            (d / "01-a.md").unlink()
            (d / "03-c.md").write_text("### Added\n\n- `RM-103`: arrived after A.\n", encoding="utf-8")

        out, err = child.communicate(timeout=30)
        assert child.returncode == 0, (out, err)
        final = cl.read_text(encoding="utf-8")
        for needle in ("`RM-001`", "`RM-101`", "`RM-102`", "`RM-103`"):
            assert needle in final, (needle, final)
        assert not (d / "03-c.md").exists()
        # Lockfile lives in system temp dir, never inside the repo or changelog.d/.
        assert not [p for p in root.iterdir() if p.suffix == ".lock"]

        # Lock is released when a fold fails on an invalid fragment, so a subsequent fold succeeds.
        bad = d / "04-bad.md"
        bad.write_text("### Added\n\n- missing RM number\n", encoding="utf-8")
        try:
            version.fold_changelog(cl, d)
            raise AssertionError("expected ValueError on bad fragment")
        except ValueError:
            pass
        bad.write_text("### Added\n\n- `RM-104`: fixed after failure.\n", encoding="utf-8")
        r = subprocess.run(
            [sys.executable, str(BIN / "version.py"), "fold", "--dir", str(d), "--changelog", str(cl)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
        )
        assert r.returncode == 0, (r.stdout, r.stderr)
        assert "`RM-104`" in cl.read_text(encoding="utf-8")

        # Two real simultaneous fold subprocesses both succeed without dropping any fragment entry.
        (d / "05-x.md").write_text("### Added\n\n- `RM-105`: concurrent X.\n", encoding="utf-8")
        (d / "06-y.md").write_text("### Fixed\n\n- `RM-106`: concurrent Y.\n", encoding="utf-8")
        p1 = subprocess.Popen(
            [sys.executable, str(BIN / "version.py"), "fold", "--dir", str(d), "--changelog", str(cl)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL,
        )
        p2 = subprocess.Popen(
            [sys.executable, str(BIN / "version.py"), "fold", "--dir", str(d), "--changelog", str(cl)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL,
        )
        o1, e1 = p1.communicate(timeout=30)
        o2, e2 = p2.communicate(timeout=30)
        assert p1.returncode == 0 and p2.returncode == 0, ((p1.returncode, o1, e1), (p2.returncode, o2, e2))
        merged = cl.read_text(encoding="utf-8")
        assert "`RM-105`" in merged and "`RM-106`" in merged, merged
        assert not (d / "05-x.md").exists() and not (d / "06-y.md").exists()


def test_agents_md_and_cursor_rule_point_to_changelog_d():
    agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert "changelog.d/" in agents and "version.py fold" in agents
    mdc = (REPO / ".cursor" / "rules" / "factory.mdc").read_text(encoding="utf-8")
    assert "alwaysApply: true" in mdc
    assert "AGENTS.md" in mdc and "CONTEXT.md" in mdc


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"ok {name}")
    print("all version tests passed")
