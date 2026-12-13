"""The `adr` readiness row and its FIX (RM-013, slice 3), with gh stood in for and a local bare origin.

Run from anywhere: python factory/test_adr_row.py
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import proc
import setup
from test_setup import git, make_repo_with_onboarding_branch
from testgit import run_git  # noqa: E402

CONFIG = {"base_branch": "main", "labels": {"queue": "factory"}}


def fake_gh(clone, made):
    """gh as GitHub would answer for the bare origin: contents from git, no open PR, everything else refused."""
    def gh(_repo, *args, data=None):
        if args[:2] == ("pr", "list"):
            return True, json.dumps(made), ""
        if args[:2] == ("pr", "create"):
            made.append({"number": 1, "url": "https://example.test/pull/1"})
            return True, made[-1]["url"], ""
        if args[0] == "api" and "/contents/" in args[1]:
            path, ref = map(unquote, args[1].split("/contents/", 1)[1].split("?ref="))
            spot = f"refs/remotes/origin/{ref}:{path}"
            git(clone, "fetch", "-q", "origin")
            kind = subprocess.run(["git", "-C", str(clone), "cat-file", "-t", spot], capture_output=True, text=True).stdout.strip()
            if kind == "tree":
                names = git(clone, "ls-tree", "--name-only", spot).stdout.split()
                return True, json.dumps([{"name": n.rsplit("/", 1)[-1]} for n in names]), ""
            return (True, json.dumps({"name": path}), "") if kind == "blob" else (False, "", "gh: Not Found (HTTP 404)")
        return False, "", "gh: Not Found (HTTP 404)"
    return gh


def adr_row(clone, conf, made=None):
    with patch.object(setup, "gh", side_effect=fake_gh(clone, [] if made is None else made)):
        return next(r for r in setup.rows(clone, conf, CONFIG, []) if r["id"] == "adr")


def project(tmp):
    bare, clone, _ = make_repo_with_onboarding_branch(tmp)
    conf = tmp / "alpha"
    conf.mkdir()
    (conf / "checks.sh").write_text("#!/bin/sh\ntrue\n", encoding="utf-8")
    return bare, clone, conf


def test_row_is_ok_only_with_markdown_under_docs_adr_on_the_base_branch():
    with tempfile.TemporaryDirectory(prefix="adr-row-") as d:
        bare, clone, conf = project(Path(d))
        r = adr_row(clone, conf)
        assert not r["ok"] and r["change"] == f"add a starter {setup.ADR} to the onboarding PR" and r["payload"], r
        assert "optional" in r["what"], r
        other = Path(d) / "other"  # pushed from elsewhere: only GitHub's copy of main has it, not this clone
        run_git(["git", "clone", "-q", str(bare), str(other)])
        (other / "docs" / "adr").mkdir(parents=True)
        (other / "docs" / "adr" / "x.md").write_text("# x\n", encoding="utf-8")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "adr")
        git(other, "push", "-q", "origin", "HEAD:main")
        r = adr_row(clone, conf)
        assert r["ok"] and r["change"] == "", r


def test_fix_adds_exactly_the_template_to_the_onboarding_pr():
    with tempfile.TemporaryDirectory(prefix="adr-fix-") as d:
        bare, clone, conf = project(Path(d))
        made = []
        with patch.object(setup, "gh", side_effect=fake_gh(clone, made)):
            assert setup.fix("adr", clone, conf, CONFIG, say=lambda _: None) is True
        show = lambda *a: subprocess.run(["git", "--git-dir", str(bare), *a], capture_output=True, text=True).stdout
        assert show("diff", "--name-only", "main", setup.BRANCH).split() == [setup.ADR], show("diff", "--stat", "main", setup.BRANCH)
        text = show("show", f"{setup.BRANCH}:{setup.ADR}")
        assert text == setup.adr_md() and all(h in text for h in ("## Status", "## Context", "## Decision", "## Consequences"))
        assert len(made) == 1, made
        r = adr_row(clone, conf, made)  # on the open PR now: no second fix offered
        assert not r["ok"] and r["change"] == "" and "waiting for you to merge it" in r["fix"], r


def test_a_stale_fix_approval_is_refused():
    with tempfile.TemporaryDirectory(prefix="adr-stale-") as d:
        bare, clone, conf = project(Path(d))
        shown = adr_row(clone, conf)
        given = proc.approval("fix", "alpha/adr", shown)
        jobs = Path(d) / "jobs"
        assert proc.approved(jobs, "fix", "alpha/adr", adr_row(clone, conf), given)
        (clone / "docs" / "decisions").mkdir(parents=True)  # the row changed after the operator saw it
        (clone / "docs" / "decisions" / "0001-db.md").write_text("# db\n", encoding="utf-8")
        assert not proc.approved(jobs, "fix", "alpha/adr", adr_row(clone, conf), given)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
    print("all passed")
