"""scripts/check_pr_fragment.py (RM-111): a pull request that changes code must add a changelog.d fragment, and
every RM id in an added fragment must be in reference/build-plan.md.

Run from anywhere: python scripts/test_pr_fragment.py
"""

import os
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "factory"), str(ROOT / "factory" / "bin")]
import proc  # noqa: E402
from testgit import run_git  # noqa: E402

ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
FRAGMENT = "### Added\n\n- `{}`: a change.\n"


def check(change, more=None):
    """Commit a base (with the files in `more`), apply change(repo) as the head commit, return (exit code, output) of the check."""
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d)
        for path, text in {"factory/bin/job": "x\n", "README.md": "r\n", "changelog.d/README.md": "c\n",
                           "reference/build-plan.md": "| `RM-111` | Ratchet |\n", **(more or {})}.items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(text, encoding="utf-8")
        run_git(["git", "init", "-q", d], env=ENV)
        run_git(GIT + ["add", "-A"], cwd=d, env=ENV)
        run_git(GIT + ["commit", "-qm", "base"], cwd=d, env=ENV)
        change(repo)
        run_git(GIT + ["add", "-A"], cwd=d, env=ENV)
        run_git(GIT + ["commit", "-qm", "head"], cwd=d, env=ENV)
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_pr_fragment.py"), "HEAD~1", "HEAD"],
                           cwd=d, env=ENV, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout + r.stderr


def edit(path, text):
    def change(repo):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    return change


def both(*changes):
    return lambda repo: [c(repo) for c in changes]


def rename(repo):
    (repo / "factory/bin/job").rename(repo / "factory/bin/job2")


def test_code_change_without_a_fragment_fails():
    code, out = check(edit("factory/bin/job", "y\n"))
    assert code == 1 and "changelog.d" in out, (code, out)


def test_table_of_cases():
    cases = [
        ("code plus a known id", both(edit("factory/bin/job", "y\n"), edit("changelog.d/a.md", FRAGMENT.format("RM-111"))), 0, ""),
        ("unknown id", both(edit("factory/bin/job", "y\n"), edit("changelog.d/a.md", FRAGMENT.format("RM-999"))), 1, "RM-999"),
        ("RM-TBD", both(edit("factory/bin/job", "y\n"), edit("changelog.d/a.md", FRAGMENT.format("RM-TBD"))), 1, "RM-TBD"),
        ("rename only", rename, 1, "changelog.d"),
        ("docs only", edit("README.md", "s\n"), 0, ""),
        ("changelog README is not a fragment", both(edit("factory/bin/job", "y\n"), edit("changelog.d/README.md", "d\n")), 1, "changelog.d"),
    ]
    for name, change, want, text in cases:
        code, out = check(change)
        assert code == want and text in out, (name, code, out)


def test_a_release_needs_no_fragment():
    """AGENTS.md: a release folds and deletes every fragment, writes CHANGELOG.md and bumps factory/VERSION."""
    fold = lambda repo: (repo / "changelog.d/old.md").unlink()
    release = both(edit("factory/VERSION", "0.3.0\n"), edit("CHANGELOG.md", "## [0.3.0]\n"), edit("README.md", "s\n"), fold)
    old = {"changelog.d/old.md": FRAGMENT.format("RM-111"), "factory/VERSION": "0.2.0\n", "CHANGELOG.md": "## [0.2.0]\n"}
    assert check(release, old) == (0, ""), check(release, old)
    for name, change in {
        "code beside the release": both(release, edit("factory/bin/job", "y\n")),
        "a fragment is left": both(release, edit("changelog.d/old.md", "changed\n")),
        "no version bump": both(edit("CHANGELOG.md", "## [0.3.0]\n"), fold),
        "no changelog": both(edit("factory/VERSION", "0.3.0\n"), fold),
        "nothing folded": both(edit("factory/VERSION", "0.3.0\n"), edit("CHANGELOG.md", "## [0.3.0]\n")),
    }.items():
        code, out = check(change, {k: v for k, v in old.items() if name != "nothing folded" or k != "changelog.d/old.md"})
        assert code == 1 and "changelog.d" in out, (name, code, out)


def test_a_failed_check_fails_both_required_checks():
    """Branch protection requires only the two `test (<os>)` summaries, so their own scripts are run here."""
    wf = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    scripts = [textwrap.dedent(s) for s in re.findall(r"        id: gate\n.*?        run: \|\n(.*?)\n      - ", wf, re.S)]
    assert len(scripts) == 2, len(scripts)
    for script in scripts:
        for event, changes, docs, legs, want in (
                ("pull_request", "success", "false", "success", 0), ("push", "success", "", "success", 0),
                ("pull_request", "success", "true", "skipped", 0), ("pull_request", "failure", "false", "success", 1),
                ("pull_request", "failure", "true", "success", 1), ("pull_request", "failure", "true", "skipped", 1),
                ("pull_request", "failure", "", "success", 0), ("pull_request", "success", "false", "failure", 1)):
            env = {**ENV, "EVENT_NAME": event, "CHANGES": changes, "DOCS_ONLY": docs, "ORDERED": legs, "SHARDS": legs,
                   "OTHER": legs, "GITHUB_OUTPUT": os.devnull if os.name != "nt" else "/dev/null"}
            r = subprocess.run([proc.bash(), "-s"], input=script.encode(), env=env, capture_output=True)
            assert (r.returncode != 0) == bool(want), (event, changes, docs, legs, r.returncode, r.stdout, r.stderr)


def test_the_workflow_runs_the_check():
    wf = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert 'scripts/check_pr_fragment.py "$BASE_SHA" "$GITHUB_SHA"' in wf


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
