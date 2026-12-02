"""Unit tests for factory/bin/setup.py: open_pr tri-state fail-closed handling, Python
setup/CI consistency, and excluding push-only workflows from required status checks.

Run from anywhere: python factory/test_setup.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import setup


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test")
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env, check=True)


def make_repo_with_onboarding_branch(tmp):
    bare, clone = tmp / "origin.git", tmp / "clone"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True)
    (clone / "README.md").write_text("hello\n", encoding="utf-8")
    git(clone, "add", "README.md")
    git(clone, "commit", "-q", "-m", "init")
    git(clone, "push", "-q", "origin", "HEAD:main")
    # Seed an existing factory/onboarding branch with a commit on origin.
    git(clone, "checkout", "-q", "-b", setup.BRANCH)
    (clone / "AGENTS.md").write_text("existing onboarding file\n", encoding="utf-8")
    git(clone, "add", "AGENTS.md")
    git(clone, "commit", "-q", "-m", "Add AGENTS.md (factory setup)")
    git(clone, "push", "-q", "origin", f"HEAD:refs/heads/{setup.BRANCH}")
    sha = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", f"refs/heads/{setup.BRANCH}"],
                         capture_output=True, text=True, check=True).stdout.strip()
    git(clone, "checkout", "-q", "main")
    git(clone, "branch", "-q", "-D", setup.BRANCH)
    return bare, clone, sha


def test_open_pr_distinguishes_open_none_and_error_and_fails_closed():
    with tempfile.TemporaryDirectory(prefix="setup-open-pr-") as d:
        tmp = Path(d)
        bare, clone, existing_sha = make_repo_with_onboarding_branch(tmp)
        conf = tmp / "conf"
        conf.mkdir()
        config = {"base_branch": "main"}

        # Open PR exists -> returns the PR dict.
        pr_info = {"number": 7, "url": "https://example.test/o/demo/pull/7"}
        with patch.object(setup, "gh", return_value=(True, json.dumps([pr_info]), "")):
            assert setup.open_pr(clone) == pr_info

        # Confirmed no open PR -> returns None (distinct from False).
        with patch.object(setup, "gh", return_value=(True, "[]", "")):
            res = setup.open_pr(clone)
            assert res is None, repr(res)

        # Non-zero exit, invalid JSON, non-list JSON, and timeout all return False (unknown).
        for fake in (
            (False, "", "HTTP 502: Bad Gateway"),
            (True, "{not json", ""),
            (True, json.dumps({"error": "unexpected"}), ""),
            (True, json.dumps(["not-a-dict"]), ""),
        ):
            with patch.object(setup, "gh", return_value=fake):
                res = setup.open_pr(clone)
                assert res is False, (fake, repr(res))

        with patch.object(setup.subprocess, "run", side_effect=subprocess.TimeoutExpired("gh", 60)):
            assert setup.open_pr(clone) is False

        # add_to_pr MUST fail closed when open_pr fails, leaving the existing onboarding branch untouched.
        for bad_gh in (
            lambda *a, **kw: (False, "", "HTTP 502: Bad Gateway"),
            lambda *a, **kw: (True, "{not json", ""),
        ):
            said = []
            with patch.object(setup, "gh", side_effect=bad_gh):
                ok = setup.add_to_pr(clone, conf, config, said.append, "CONTEXT.md", "# demo\n")
            assert ok is False, said
            assert any("could not tell whether factory/onboarding has an open PR" in line for line in said), said
            after_sha = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", f"refs/heads/{setup.BRANCH}"],
                                       capture_output=True, text=True, check=True).stdout.strip()
            assert after_sha == existing_sha, "onboarding branch was modified despite PR lookup failure"


def test_python_detect_setup_sh_and_ci_stay_consistent():
    template = (Path(__file__).resolve().parent / "checks.sh").read_text(encoding="utf-8")

    # Case 1: Python repo with tracked test_*.py and NO requirements.txt.
    with tempfile.TemporaryDirectory(prefix="setup-py-noreq-") as d:
        tmp = Path(d)
        repo, conf = tmp / "repo", tmp / "conf"
        repo.mkdir()
        conf.mkdir()
        (conf / "checks.sh").write_text(template, encoding="utf-8", newline="\n")
        git(repo, "init", "-q", "-b", "main")
        (repo / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
        git(repo, "add", "test_app.py")
        git(repo, "commit", "-q", "-m", "add test")

        found = setup.detect(repo)
        assert found == {"kind": "python", "setup": "python -m pip install pytest", "checks": "python -m pytest"}, found

        config = {"base_branch": "main"}
        assert setup.fix("setup-sh", repo, conf, config) is True
        assert setup.fix("checks-sh", repo, conf, config) is True
        install = setup.command_in(conf / "setup.sh")
        checks = setup.command_in(conf / "checks.sh")
        assert install == "python -m pip install pytest", install
        assert checks == "python -m pytest", checks

        flow = setup.workflow("main", found["kind"], install, checks)
        assert "actions/setup-python@v6" in flow, flow
        assert flow.count("python -m pip install pytest") == 1, flow
        assert "run: |\n          python -m pip install pytest\n" in flow, flow
        assert "run: |\n          python -m pytest\n" in flow, flow

    # Case 2: Python repo WITH requirements.txt (which may not list pytest itself).
    with tempfile.TemporaryDirectory(prefix="setup-py-req-") as d:
        tmp = Path(d)
        repo = tmp / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "requirements.txt").write_text("pyyaml\n", encoding="utf-8")
        (repo / "sample_test.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
        git(repo, "add", "requirements.txt", "sample_test.py")
        git(repo, "commit", "-q", "-m", "init")

        found = setup.detect(repo)
        assert found == {
            "kind": "python",
            "setup": "python -m pip install pytest -r requirements.txt",
            "checks": "python -m pytest",
        }, found
        flow = setup.workflow("main", found["kind"], found["setup"], found["checks"])
        assert flow.count("pip install") == 1, flow
        assert "run: |\n          python -m pip install pytest -r requirements.txt\n" in flow, flow
        assert "run: |\n          python -m pytest\n" in flow, flow


def test_ci_runs_excludes_push_only_workflows_on_same_repo_prs():
    repo = Path(".")
    merged_prs = [{"headRefOid": "sha-pr1"}, {"headRefOid": "sha-pr2"}]
    wf_runs = {
        "sha-pr1": [
            {"id": 101, "event": "pull_request", "check_suite_id": 201},
            {"id": 102, "event": "push", "check_suite_id": 202},
        ],
        "sha-pr2": [
            {"id": 111, "event": "pull_request", "check_suite_id": 211},
            {"id": 112, "event": "push", "check_suite_id": 212},
        ],
    }
    check_runs = {
        "sha-pr1": [
            # PR-triggered test job (matched via details_url run ID)
            {"name": "test (ubuntu-latest)", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success",
             "details_url": "https://github.com/your-org/project-alpha/actions/runs/101/job/1", "check_suite": {"id": 201}},
            # PR-triggered lint job (matched via check_suite.id fallback when details_url lacks run ID)
            {"name": "lint", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success",
             "check_suite": {"id": 201}},
            # Push-only deploy job that ALSO fired on same-repo PR branch -> must be excluded
            {"name": "deploy", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success",
             "details_url": "https://github.com/your-org/project-alpha/actions/runs/102/job/2", "check_suite": {"id": 202}},
            # PR-triggered job that only ran on PR 1 -> excluded by intersection
            {"name": "docs", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success",
             "details_url": "https://github.com/your-org/project-alpha/actions/runs/101/job/3", "check_suite": {"id": 201}},
            # Skipped PR job -> excluded
            {"name": "optional", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "skipped",
             "details_url": "https://github.com/your-org/project-alpha/actions/runs/101/job/4", "check_suite": {"id": 201}},
            # Unlinked check-run (no run ID or suite ID) -> excluded fail-closed
            {"name": "unlinked", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success"},
        ],
        "sha-pr2": [
            {"name": "test (ubuntu-latest)", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success",
             "details_url": "https://github.com/your-org/project-alpha/actions/runs/111/job/1", "check_suite": {"id": 211}},
            {"name": "lint", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success",
             "check_suite": {"id": 211}},
            {"name": "deploy", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success",
             "details_url": "https://github.com/your-org/project-alpha/actions/runs/112/job/2", "check_suite": {"id": 212}},
            {"name": "unlinked", "app": {"slug": "github-actions", "id": 15368}, "conclusion": "success"},
        ],
    }

    def fake_gh_json(_repo, *args):
        if args[:2] == ("pr", "list"):
            return merged_prs
        if args[0] == "api" and "/actions/runs" in args[1]:
            sha = args[1].split("head_sha=", 1)[1].split("&", 1)[0]
            return {"workflow_runs": [w for w in wf_runs[sha] if w["event"] == "pull_request"]}
        if args[0] == "api" and "/check-runs" in args[1]:
            sha = args[1].split("/commits/", 1)[1].split("/", 1)[0]
            return {"check_runs": check_runs[sha]}
        raise AssertionError(f"unexpected gh_json args: {args}")

    with patch.object(setup, "gh_json", side_effect=fake_gh_json):
        runs = setup.ci_runs(repo, "main")
    assert runs == [("test (ubuntu-latest)", 15368), ("lint", 15368)], runs

    # Repo with ONLY push workflows (no pull_request workflow runs) -> returns [], never requires push-only checks.
    def push_only_gh_json(_repo, *args):
        if args[:2] == ("pr", "list"):
            return merged_prs
        if args[0] == "api" and "/actions/runs" in args[1]:
            return {"workflow_runs": []}
        raise AssertionError(f"check-runs should not even be needed when no PR workflows ran: {args}")

    with patch.object(setup, "gh_json", side_effect=push_only_gh_json):
        assert setup.ci_runs(repo, "main") == []

    # Unreadable actions/runs endpoint -> returns None (fail closed).
    def failing_runs_gh_json(_repo, *args):
        if args[:2] == ("pr", "list"):
            return merged_prs
        if args[0] == "api" and "/actions/runs" in args[1]:
            return None
        raise AssertionError(f"unexpected call: {args}")

    with patch.object(setup, "gh_json", side_effect=failing_runs_gh_json):
        assert setup.ci_runs(repo, "main") is None

    # Malformed merged PR payloads (non-list, missing headRefOid) -> returns None without raising.
    for bad_merged in ({"error": "bad"}, [{}], [{"headRefOid": 123}], ["not-a-dict"]):
        with patch.object(setup, "gh_json", return_value=bad_merged):
            assert setup.ci_runs(repo, "main") is None, bad_merged


def test_detect_handles_non_object_scripts_and_add_to_pr_stops_on_fetch_failure():
    # Non-object scripts in package.json must not crash detection before falling through to go.mod.
    with tempfile.TemporaryDirectory(prefix="setup-bad-scripts-") as d:
        repo = Path(d)
        (repo / "package.json").write_text(json.dumps({"scripts": "legacy"}), encoding="utf-8")
        (repo / "go.mod").write_text("module example.test/demo\n", encoding="utf-8")
        assert setup.detect(repo) == {"kind": "go", "setup": None, "checks": "go test ./..."}

    # Failed git fetch in add_to_pr stops immediately without touching the remote branch.
    with tempfile.TemporaryDirectory(prefix="setup-fetch-fail-") as d:
        tmp = Path(d)
        bare, clone, existing_sha = make_repo_with_onboarding_branch(tmp)
        conf = tmp / "conf"
        conf.mkdir()
        said = []
        failed = subprocess.CompletedProcess(["git"], 128, "", "fatal: could not read from remote")
        with patch.object(setup, "git", return_value=failed):
            ok = setup.add_to_pr(clone, conf, {"base_branch": "main"}, said.append, "CONTEXT.md", "# demo\n")
        assert ok is False and any("could not fetch origin" in line for line in said), said
        after_sha = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", f"refs/heads/{setup.BRANCH}"],
                                   capture_output=True, text=True, check=True).stdout.strip()
        assert after_sha == existing_sha


def test_protection_fix_returns_false_when_required_signatures_post_fails():
    with tempfile.TemporaryDirectory(prefix="setup-req-sig-") as d:
        conf = Path(d) / "demo"
        conf.mkdir()
        current = {"required_signatures": {"enabled": True}}
        calls = []

        def fake_call(_repo, _conf, _say, args, data=None, page=""):
            calls.append(args)
            return "/required_signatures" not in args[1]

        with patch.object(setup, "read_protection", return_value=("set", current)), \
             patch.object(setup, "ci_runs", return_value=[]), \
             patch.object(setup, "call", side_effect=fake_call):
            ok = setup.fix("protection", Path(d), conf, {"base_branch": "main"}, say=lambda _: None)
        assert ok is False and len(calls) == 2, (ok, calls)


def test_write_row_patches_the_queue_label_with_its_own_values():
    label = {"name": "factory", "color": "0e8a16", "description": "queued for the factory"}
    for patch_result, ok, fix in (
        ((True, "{}", ""), True, ""),
        ((False, "", "gh: Resource not accessible by personal access token (HTTP 403)"), False, "Only select repositories"),
    ):
        calls = []

        def fake_gh(_repo, *args, data=None):
            calls.append((args, data))
            return patch_result

        with patch.object(setup, "gh_json", return_value=label), patch.object(setup, "gh", side_effect=fake_gh):
            row = setup.write_row(Path("."), "factory")
        assert row["id"] == "token-write" and row["ok"] is ok and fix in row["fix"], row
        assert calls == [(("api", "repos/{owner}/{repo}/labels/factory", "-X", "PATCH", "--input", "-"),
                          json.dumps({"color": "0e8a16", "description": "queued for the factory"}))], calls

    # A label made by hand without a description: GitHub returns null, which the PATCH must not send.
    calls = []
    with patch.object(setup, "gh_json", return_value={**label, "description": None}), \
         patch.object(setup, "gh", side_effect=lambda _repo, *args, data=None: calls.append(data) or (True, "{}", "")):
        assert setup.write_row(Path("."), "factory")["ok"] is True
    assert calls == [json.dumps({"color": "0e8a16"})], calls

    # No label yet: nothing to write to, so no write is tried.
    with patch.object(setup, "gh_json", return_value=None), \
         patch.object(setup, "gh", side_effect=AssertionError("no write without the label")):
        row = setup.write_row(Path("."), "factory")
    assert row["ok"] is False and "until the factory's labels exist" in row["fix"], row


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
    print("all passed")
