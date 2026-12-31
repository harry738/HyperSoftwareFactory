"""`factory bench` (RM-099): the replay benchmark's import, offline gh, run, scoring and compare, on a tiny local
source repo with stand-ins for gh and claude. No network, no model calls.

Run from anywhere: python factory/test_bench.py
"""

import ast
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
TMP = Path(tempfile.mkdtemp(prefix="factory-bench-test-"))
HOME = TMP / "home"
os.environ["FACTORY_HOME"] = str(HOME)
os.environ["BENCH_ALLOW_LOCAL"] = "1"  # these tests run jobs in local mode; bench refuses that without it
import bench  # noqa: E402  factory/bin/bench.py, after FACTORY_HOME is set
from testgit import run_git  # noqa: E402  factory/ is on sys.path: this file's own folder

PY = Path(sys.executable).as_posix()
GIT = ["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
TEST_CMD = f"{shlex.quote(PY)} run_tests.py {{files}}"
# The values the gate gives its checks.sh (gate NO_CACHE without a gate_env); bench scoring gives the same.
GATE_VALUES = {"FACTORY_GATE": "1", "TURBO_FORCE": "true", "NX_SKIP_NX_CACHE": "true"}

# The source project's own test runner: prints pytest's -rA summary lines, which bench.parse_results reads.
RUN_TESTS = r'''
import sys
from pathlib import Path
for f in sys.argv[1:]:
    ns = {"__file__": f}
    try:
        exec(compile(Path(f).read_text(), f, "exec"), ns)
    except Exception:
        print("ERROR %s" % f)
        continue
    for name, fn in list(ns.items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASSED %s::%s" % (f, name))
            except Exception:
                print("FAILED %s::%s" % (f, name))
'''

# gh for import: merged PRs and one linked issue, from import-gh.json beside it.
IMPORT_GH = r'''
import json, sys
from pathlib import Path
s = json.loads(Path(__file__).with_name("import-gh.json").read_text())
a = sys.argv[1:]
if a[:2] == ["pr", "list"]:
    print(json.dumps(s["prs"]))
elif a[:2] == ["issue", "view"]:
    print(json.dumps(s["issues"][a[2]]))
else:
    sys.exit("import gh: unsupported %s" % a)
'''

SRC = None
SHAS = {}


def commit(repo, files, msg):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    run_git(GIT + ["add", "-A"], cwd=repo)
    run_git(GIT + ["commit", "-q", "-m", msg], cwd=repo)
    return run_git(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()


def setup():
    """A source repo with three merged changes: two that make tasks and one that is dropped."""
    global SRC
    SRC = TMP / "source"
    SRC.mkdir()
    run_git(GIT + ["init", "-q", "-b", "main"], cwd=SRC)
    SHAS["base"] = commit(SRC, {"run_tests.py": RUN_TESTS, "AGENTS.md": "# Fixture\n",
                                "tests/test_base.py": "def test_ok():\n    assert True\n"}, "base")
    SHAS["a"] = commit(SRC, {"feature.txt": "done\n", "tests/test_feature.py":
                             "from pathlib import Path\n\n\ndef test_feature():\n    assert Path('feature.txt').exists()\n"},
                       "add feature")
    SHAS["b"] = commit(SRC, {"other.txt": "done\n", "tests/test_other.py":
                             "from pathlib import Path\n\n\ndef test_other():\n    assert Path('other.txt').exists()\n"},
                       "add other")
    SHAS["c"] = commit(SRC, {"README.md": "hi\n", "tests/test_base.py":
                             "def test_ok():\n    assert True\n\n\ndef test_also():\n    assert True\n"}, "readme")
    gh_dir = TMP / "import-gh"
    gh_dir.mkdir()
    (gh_dir / "gh.py").write_text(IMPORT_GH)
    (gh_dir / "import-gh.json").write_text(json.dumps({
        "prs": [  # newest first, as gh lists them
            {"number": 13, "title": "Readme", "body": "", "mergeCommit": {"oid": SHAS["c"]}, "closingIssuesReferences": []},
            {"number": 12, "title": "Add other.txt", "body": "Other please.", "mergeCommit": {"oid": SHAS["b"]},
             "closingIssuesReferences": []},
            {"number": 11, "title": "Fix it", "body": "x", "mergeCommit": {"oid": SHAS["a"]},
             "closingIssuesReferences": [{"number": 5}]}],
        "issues": {"5": {"title": "Add feature.txt", "body": "We need feature.txt.\n```\necho done > feature.txt\n```\nThanks."}}}))
    bench.GH = [PY, (gh_dir / "gh.py").as_posix()]


def import_demo():
    return bench.import_suite("bench-demo", "your-org/project-alpha", "demo-v1", clone_from=str(SRC), test_cmd=TEST_CMD)


def test_import_keeps_validated_changes_and_drops_the_rest():
    kept, dropped = import_demo()
    assert [t["source_pr"] for t in kept] == [12, 11], kept
    assert [t["instance_id"] for t in kept] == ["demo-v1-1", "demo-v1-2"], kept
    assert dropped == [{"source_pr": 13, "reason": "no test fails before the change"}], dropped
    feature = kept[1]
    assert feature["FAIL_TO_PASS"] == ["tests/test_feature.py::test_feature"], feature
    assert feature["PASS_TO_PASS"] == [], feature
    assert feature["fix_sha"] == SHAS["a"] and feature["base_commit"] == SHAS["base"], feature
    assert bench.patch_files(feature["test_patch"]) == ["tests/test_feature.py"], feature["test_patch"]
    assert feature["problem_statement"] == "Add feature.txt\n\nWe need feature.txt.\n\nThanks.", feature["problem_statement"]
    assert kept[0]["problem_statement"] == "Add other.txt\n\nOther please.", kept[0]
    assert feature["title"] == "Add feature.txt" and kept[0]["title"] == "Add other.txt", kept  # issue's, else PR's
    assert all(t["tags"] == [] for t in kept), kept
    suite = json.loads((bench.bench_dir("bench-demo") / "demo-v1" / "suite.json").read_text())
    assert suite["frozen"] is False and suite["smoke"] == [] and suite["test_cmd"] == TEST_CMD, suite
    assert bench.read_rows(bench.bench_dir("bench-demo") / "demo-v1" / "tasks.jsonl") == kept


def test_import_refuses_a_frozen_suite():
    path = bench.bench_dir("bench-demo") / "demo-v1" / "suite.json"
    suite = json.loads(path.read_text())
    path.write_text(json.dumps({**suite, "frozen": True}))
    try:
        import_demo()
    except bench.BenchError as e:
        assert "frozen" in str(e), e
    else:
        raise AssertionError("re-importing a frozen suite was allowed")
    finally:
        path.write_text(json.dumps(suite))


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


def test_cli_refuses_an_incomplete_import():
    r = subprocess.run([sys.executable, str(BIN / "factory"), "bench", "import", "bench-demo"],
                       capture_output=True, text=True, env={**os.environ, "FACTORY_HOME": str(HOME)})
    assert r.returncode == 1 and r.stderr.startswith("factory: bench: import needs --from and --suite"), (r.returncode, r.stderr)


def change_repo(name, before, after, config=()):
    """(repo, base, fix): a repo whose one change turns the bytes files `before` into `after` (None deletes)."""
    repo = TMP / name
    repo.mkdir()
    run_git(GIT + ["init", "-q", "-b", "main"], cwd=repo)
    for key, value in config:
        run_git(["git", "config", key, value], cwd=repo)
    shas = []
    for files in (before, after):
        for f, data in files.items():
            path = repo / f
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True) if data is None else path.write_bytes(data)
        run_git(GIT + ["add", "-A"], cwd=repo)
        run_git(GIT + ["commit", "-q", "-m", "c"], cwd=repo)
        shas.append(run_git(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip())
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


def gh(*args):
    env = {**os.environ, "BENCH_TASK": str(TMP / "gh-task.json"), "BENCH_GH_STATE": str(TMP / "gh-state.json"),
           "BENCH_ORIGIN": str(TMP / "gh-origin.git")}
    return subprocess.run([sys.executable, str(BIN / "bench_gh.py"), *args], capture_output=True, text=True, env=env)


def test_offline_gh_serves_the_task_and_records_writes():
    (TMP / "gh-task.json").write_text(json.dumps({"instance_id": "demo-v1-9",
                                                  "problem_statement": "Add feature.txt\n\nWe need it."}))
    run_git(GIT + ["init", "-q", "--bare", "-b", "main", str(TMP / "gh-origin.git")])
    listed = gh("issue", "list", "--label", "factory", "--state", "open", "--json", "number,title")
    assert listed.returncode == 0 and json.loads(listed.stdout) == [{"number": 1, "title": "Add feature.txt"}], listed
    view = json.loads(gh("issue", "view", "1", "--json", "title,body").stdout)
    assert view["body"] == "We need it.", view
    made = gh("pr", "create", "--head", "factory/001-x", "--title", "x", "--body", "y", "--draft")
    assert made.returncode == 0 and made.stdout.strip() == "https://bench.invalid/pull/100", made
    prs = json.loads(gh("pr", "list", "--head", "factory/001-x", "--state", "all", "--json", "number").stdout)
    assert [p["number"] for p in prs] == [100], prs
    assert gh("issue", "edit", "1", "--add-label", "factory:building").returncode == 0
    assert gh("api", "user", "--jq", ".login").stdout.strip() == "bench"
    state = json.loads((TMP / "gh-state.json").read_text())
    assert state["issues"][0]["labels"] == ["factory", "factory:building"] and state["prs"][0]["isDraft"] is True, state


def test_offline_gh_fails_loudly_on_an_unknown_call():
    r = gh("repo", "delete", "your-org/project-alpha")
    line = "bench_gh: unsupported call: repo delete your-org/project-alpha"
    assert r.returncode == 2 and r.stderr.strip() == line, r
    assert json.loads((TMP / "gh-state.json").read_text())["unsupported"] == [line]


def fake_claude():
    """test_run.py's claude stand-in (in run_harness.py), read from its source as `factory test-drive` does: its builder writes feature.txt."""
    tree = ast.parse((BIN.parent / "run_harness.py").read_text(encoding="utf-8"))
    return next(ast.literal_eval(n.value) for n in tree.body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "FAKE_CLAUDE")


def test_setup_onboards_the_bench_project_with_the_offline_gh():
    conf = HOME / "projects" / "bench-demo"
    (conf / "checks.sh").write_text("#!/usr/bin/env bash\ntrue\n")
    suite_file = bench.bench_dir("bench-demo") / "demo-v1" / "suite.json"
    suite_file.write_text(json.dumps({**json.loads(suite_file.read_text()), "frozen": True, "smoke": ["demo-v1-2"]}))
    (TMP / "fake_claude.py").write_text(fake_claude(), encoding="utf-8")
    (HOME / "config.json").write_text('{"runner": "local"}')  # BENCH_ALLOW_LOCAL: `factory run` needs a runner named
    os.environ.update({"FACTORY_CLAUDE": shlex.join([PY, (TMP / "fake_claude.py").as_posix()]), "PYTHONUTF8": "1",
                       "QUOTA_FILE": str(TMP / "quota.json"),
                       "GIT_CONFIG_PARAMETERS": f"'commit.gpgsign=false' 'core.hooksPath={os.devnull}'"})
    bench.setup_project("bench-demo", "demo-v1")
    c = json.loads((conf / "config.json").read_text())
    assert c["unattended_merge"] is False and c["job_budget_usd"] <= 15 and c["daily_budget_usd"] <= 100, c
    assert c["repo"] == (bench.bench_dir("bench-demo") / "origin.git").as_posix(), c
    (conf / "config.json").write_text(json.dumps({**c, "stage_timeout_minutes": 2, "retry_waits_seconds": [0]}, indent=2))


def test_run_scores_each_task_and_resumes():
    # demo-v1-1 loses the optional title and tags, as a row imported before them; demo-v1-2 keeps both.
    tasks_file = bench.bench_dir("bench-demo") / "demo-v1" / "tasks.jsonl"
    stripped = [{k: v for k, v in t.items() if t["instance_id"] != "demo-v1-1" or k not in ("title", "tags")}
                for t in bench.read_rows(tasks_file)]
    bench.write_rows(tasks_file, stripped)
    tasks = {t["instance_id"]: t for t in bench.load_suite("bench-demo", "demo-v1")[1]}
    assert "title" not in tasks["demo-v1-1"] and "tags" not in tasks["demo-v1-1"], tasks
    assert tasks["demo-v1-2"]["title"] == "Add feature.txt" and tasks["demo-v1-2"]["tags"] == [], tasks
    run_dir = bench.run_suite("bench-demo", "demo-v1")
    rows = {r["instance_id"]: r for r in bench.read_rows(run_dir / "results.jsonl")}
    feature, other = rows["demo-v1-2"], rows["demo-v1-1"]
    assert feature["status"] == "resolved" and feature["outcome"] == "pr-ready", feature
    assert feature["f2p"] == {"passed": 1, "total": 1} and feature["rounds"] >= 1 and "gate" in feature["stage_min"], feature
    assert other["status"] == "unresolved" and other["reason"] == "hidden tests failed", other
    brief = json.loads((run_dir / "demo-v1-2" / "brief.json").read_text())
    assert sorted(brief) == ["instance_id", "problem_statement"], brief  # the hidden tests never reach the job
    assert {"title", "tags"} <= set(tasks["demo-v1-2"]), tasks  # nor do the row's title and tags
    assert (run_dir / "demo-v1-2" / "branch.bundle").exists() and (run_dir / "demo-v1-2" / "jobs" / "events.jsonl").exists()
    assert not (HOME / "work" / "bench-demo" / "jobs").exists()
    # The hidden tests never reach the job: not as a file in its checkout, not as an object in the engine's clone
    # (which job clones copy and local-mode worktrees share). demo-v1-2 ran last; its fix is SHAS["a"].
    checkouts = [p for p in (run_dir / "demo-v1-2" / "worktrees").iterdir() if p.is_dir()]
    assert checkouts and not any((p / "tests" / "test_feature.py").exists() for p in checkouts), checkouts
    assert not fix_objects("a") & objects(HOME / "work" / "bench-demo" / "repo")
    assert "| resolved | 1 |" in (run_dir / "summary.md").read_text(encoding="utf-8")
    assert bench.run_suite("bench-demo", "demo-v1", resume=run_dir.name) == run_dir
    assert len(bench.read_rows(run_dir / "results.jsonl")) == 2


def objects(repo):
    """Every object id in a repo's object store, reachable or not."""
    return set(run_git(["git", "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"], cwd=repo).stdout.split())


def fix_objects(*keys):
    """The fix commits SHAS[k] and the hidden test blobs they added."""
    out = set()
    for k in keys:
        out.add(SHAS[k])
        for f in ("tests/test_feature.py", "tests/test_other.py"):
            r = subprocess.run(["git", "rev-parse", "-q", "--verify", f"{SHAS[k]}:{f}"], cwd=SRC, capture_output=True, text=True)
            out.update(r.stdout.split())
    return out


def test_reset_leaves_no_later_history_where_the_job_can_reach_it():
    tasks = {t["instance_id"]: t for t in bench.load_suite("bench-demo", "demo-v1")[1]}
    folder = bench.bench_dir("bench-demo") / "runs" / "reset-check" / "demo-v1-2"
    folder.mkdir(parents=True)
    bench.reset_project("bench-demo", tasks["demo-v1-2"], folder)
    origin, clone = bench.bench_dir("bench-demo") / "origin.git", HOME / "work" / "bench-demo" / "repo"
    later = fix_objects("a", "b", "c")
    for repo in (origin, clone):
        assert not later & objects(repo), (repo, later & objects(repo))
    refs = bench.git("ls-remote", str(origin)).split()[1::2]
    assert set(refs) <= {"HEAD", "refs/heads/main"}, refs
    assert bench.git("rev-parse", "main", cwd=clone).strip() == SHAS["base"]
    assert bench.git("rev-parse", "origin/main", cwd=clone).strip() == SHAS["base"]


def test_a_factory_run_that_starts_no_job_is_an_error_not_a_failure():
    real = getattr(bench, "RUN", None)
    bench.RUN = [PY, "-c", "import sys; sys.exit(1)"]
    try:
        run_dir = bench.run_suite("bench-demo", "demo-v1", only=["demo-v1-2"])
    finally:
        bench.RUN = real
    rows = bench.read_rows(run_dir / "results.jsonl")
    assert [(r["status"], r["reason"]) for r in rows] == [("error", "environment: factory run exited 1")], rows


def test_two_new_runs_in_one_second_get_their_own_folders():
    real, bench.time.strftime = bench.time.strftime, lambda *a: "20260101T000000Z"
    try:
        a = bench.run_suite("bench-demo", "demo-v1", only=["demo-v1-2"])
        b = bench.run_suite("bench-demo", "demo-v1", only=["demo-v1-1"])
    finally:
        bench.time.strftime = real
    assert a != b and b.name == a.name + "-2", (a, b)
    assert json.loads((b / "run.json").read_text())["tasks"] == ["demo-v1-1"]


def test_bench_run_refuses_while_a_factory_run_holds_the_project():
    sys.path.insert(0, str(BIN))
    import proc
    folder = HOME / "work" / "bench-demo"
    calls = []
    real = getattr(bench, "RUN", None)
    bench.RUN = [PY, "-c", "open(%r, 'w').write('ran')" % str(TMP / "ran-under-lock")]
    with (folder / "run.lock").open("w") as held:
        assert proc.try_lock(held)
        try:
            bench.run_suite("bench-demo", "demo-v1", only=["demo-v1-2"], out=calls.append)
        except bench.BenchBusy as e:
            assert "in progress" in str(e), e
        else:
            raise AssertionError("bench reset the project under a factory run")
        finally:
            bench.RUN = real
    assert not (TMP / "ran-under-lock").exists()
    assert (folder / "repo").exists()


def test_run_stops_at_the_daily_cap_and_refuses_an_unfrozen_suite():
    path = bench.config_path("bench-demo")
    c = json.loads(path.read_text())
    path.write_text(json.dumps({**c, "daily_budget_usd": 0}))
    lines = []
    try:
        run_dir = bench.run_suite("bench-demo", "demo-v1", smoke=True, out=lines.append)
        assert bench.read_rows(run_dir / "results.jsonl") == [] and "daily budget reached" in lines[0], lines
    finally:
        path.write_text(json.dumps(c))
    for bad in ("{not json", json.dumps({**c, "daily_budget_usd": "x"}), json.dumps([1])):
        path.write_text(bad)  # an unreadable budget fails closed: no task starts
        lines = []
        try:
            run_dir = bench.run_suite("bench-demo", "demo-v1", smoke=True, out=lines.append)
            assert bench.read_rows(run_dir / "results.jsonl") == [] and "daily budget reached" in lines[0], (bad, lines)
        finally:
            path.write_text(json.dumps(c))
    suite_file = bench.bench_dir("bench-demo") / "demo-v1" / "suite.json"
    suite = json.loads(suite_file.read_text())
    suite_file.write_text(json.dumps({**suite, "frozen": False}))
    try:
        bench.run_suite("bench-demo", "demo-v1")
    except bench.BenchError as e:
        assert "not frozen" in str(e), e
    else:
        raise AssertionError("an unfrozen suite ran without --draft")
    finally:
        suite_file.write_text(json.dumps(suite))


# A runner that stops on a missing path, as pytest does, and fails a test when a secret reaches it.
STRICT_RUNNER = r"""
import os, sys
from pathlib import Path
if not all(Path(f).is_file() for f in sys.argv[1:]):
    sys.exit("missing path")
for f in sys.argv[1:]:
    print("PASSED %s::t" % f)
for k in ("GH_TOKEN", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
    if os.environ.get(k):
        print("FAILED secret::%s" % k)
"""


def test_score_runs_only_test_modules_without_secrets():
    repo, base, fix = change_repo(
        "score", {"a.txt": b"a\n", "tests/test_old.py": b"x\n"},
        {"a.txt": b"b\n", "tests/test_old.py": None, "tests/data/x.json": b"{}\n", "tests/conftest.py": b"\n",
         "tests/test_new.py": b"x\n"})
    (TMP / "strict_runner.py").write_text(STRICT_RUNNER)
    suite = {"test_cmd": f"{shlex.quote(PY)} {shlex.quote((TMP / 'strict_runner.py').as_posix())} {{files}}"}
    task = {"base_commit": base, "fix_sha": fix, "repo": str(repo),
            "test_patch": bench.split_change(repo, base, fix, bench.TEST_GLOBS)}
    saved = {k: os.environ.get(k) for k in ("GH_TOKEN", "ANTHROPIC_API_KEY")}
    os.environ.update({"GH_TOKEN": "gh-secret", "ANTHROPIC_API_KEY": "api-secret"})
    try:
        (TMP / "score-task").mkdir()
        results = bench.score(suite, task, repo, "origin/main", TMP / "score-task")
    finally:
        for k, v in saved.items():
            os.environ.pop(k) if v is None else os.environ.update({k: v})
    assert results == {"tests/test_new.py::t": "PASSED"}, results


def test_judge_maps_each_ending_to_error_or_unresolved():
    task = {"instance_id": "t-1", "base_commit": SHAS["base"], "test_patch": "", "FAIL_TO_PASS": ["x"], "PASS_TO_PASS": []}
    origin = bench.bench_dir("bench-demo") / "origin.git"
    bench.git("update-ref", "refs/heads/factory/009-judge", SHAS["base"], cwd=origin)
    pr = {"prs": [{"number": 100, "head": "factory/009-judge"}]}
    cases = [({"unsupported": ["bench_gh: unsupported call: repo x"]}, [], None, ("error", "bench_gh: unsupported call: repo x")),
             (pr, [{"class": "quota"}], None, ("error", "quota")),
             ({"prs": []}, [], None, ("unresolved", "no_pr")),
             ({"prs": [{"number": 100, "head": "factory/gone"}]}, [], None, ("unresolved", "no_pr")),
             (pr, [], None, ("unresolved", "test_patch_conflict")),
             (pr, [], {}, ("unresolved", "tests did not run")),  # import saw them run at fix_sha: the branch's
             (pr, [], bench.Unsafe("harness path x is a link"),
              ("unresolved", "harness path x is a link"))]
    real = bench.score
    try:
        for n, (gh_state, usage, results, want) in enumerate(cases):
            folder = TMP / "judge" / str(n)
            folder.mkdir(parents=True)
            (folder / "gh.json").write_text(json.dumps(gh_state))
            def fake(*_, results=results):
                if isinstance(results, Exception):
                    raise results
                return results
            bench.score = fake
            row = bench.judge({}, task, origin, folder, {**bench.blank_row(task), "outcome": "pr-ready"}, usage)
            assert (row["status"], row["reason"]) == want, (n, row)
    finally:
        bench.score = real
        bench.git("update-ref", "-d", "refs/heads/factory/009-judge", cwd=origin)
    slow = {"test_cmd": f"{shlex.quote(PY)} -c 'import time; time.sleep(5)'", "test_timeout_seconds": 1}
    (TMP / "slow-co").mkdir()
    assert bench.run_tests(TMP / "slow-co", slow, []) == {}  # a timeout is the environment's, not the agent's


def test_resumed_smoke_run_keeps_its_selection_and_a_failed_score_keeps_its_cost():
    path = bench.config_path("bench-demo")
    c = json.loads(path.read_text())
    path.write_text(json.dumps({**c, "daily_budget_usd": 0}))
    lines = []
    try:
        run_dir = bench.run_suite("bench-demo", "demo-v1", smoke=True, out=lines.append)
    finally:
        path.write_text(json.dumps(c))
    assert f"--resume {run_dir.name} --smoke" in lines[0], lines
    try:
        bench.run_suite("bench-demo", "demo-v1", only=["demo-v1-1"], resume=run_dir.name)
    except bench.BenchError as e:
        assert "selection" in str(e), e
    else:
        raise AssertionError("a resume widened the run's task selection")
    before, real = bench.spent_today("bench-demo"), bench.score

    def broken(*_):
        raise bench.BenchError("checkout failed")
    bench.score = broken
    try:
        bench.run_suite("bench-demo", "demo-v1", resume=run_dir.name)
    finally:
        bench.score = real
    rows = bench.read_rows(run_dir / "results.jsonl")
    assert [r["instance_id"] for r in rows] == ["demo-v1-2"], rows  # the smoke list only
    row = rows[0]
    assert row["status"] == "error" and row["reason"] == "setup: checkout failed", row
    assert row["outcome"] == "pr-ready" and row["cost_usd"] > 0 and row["models"], row
    assert round(bench.spent_today("bench-demo") - before, 2) == row["cost_usd"], (before, row)
    assert (run_dir / "demo-v1-2" / "branch.bundle").exists()


def test_resume_after_an_interrupt_starts_the_task_fresh_and_keeps_the_leftovers():
    root = bench.bench_dir("bench-demo")
    run_dir = root / "runs" / "interrupted"
    folder = run_dir / "demo-v1-2"
    (folder / "jobs").mkdir(parents=True)
    (folder / "jobs" / "events.jsonl").write_text("")
    (folder / "gh.json").write_text(json.dumps({"issues": [], "prs": [{"number": 100, "head": "factory/001-old"}]}))
    (run_dir / "run.json").write_text(json.dumps({"suite": "demo-v1", "smoke": False, "tasks": ["demo-v1-2"],
                                                  "draft": False, "engine_build": "x", "started": bench.now()}))
    origin = root / "origin.git"
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test"}
    old = run_git(["git", "commit-tree", "main^{tree}", "-p", "main", "-m", "old attempt"], cwd=origin, env=env).stdout.strip()
    bench.git("update-ref", "refs/heads/factory/001-old", old, cwd=origin)
    stale = HOME / "work" / "bench-demo" / "worktrees" / "001-add-feature-txt"
    stale.mkdir(parents=True)
    (stale / "old.txt").write_text("old attempt\n")
    bench.run_suite("bench-demo", "demo-v1", resume="interrupted")
    rows = bench.read_rows(run_dir / "results.jsonl")
    assert [(r["instance_id"], r["status"]) for r in rows] == [("demo-v1-2", "resolved")], rows
    assert json.loads((folder / "attempt-1" / "gh.json").read_text())["prs"][0]["head"] == "factory/001-old"
    assert (folder / "attempt-1" / "jobs" / "events.jsonl").exists()
    assert (folder / "stale" / "worktrees" / "001-add-feature-txt" / "old.txt").exists()
    assert "refs/heads/factory/001-old" in bench.git("bundle", "list-heads", str(folder / "stale" / "origin.bundle"))


def row(i, status, wall=10.0, cost=2.0, outcome_="pr-ready"):
    return {"instance_id": f"t-{i}", "status": status, "outcome": outcome_, "wall_min": wall, "gate_min": 3.0,
            "rounds": 1, "cost_usd": cost}


def test_summary_counts_errors_apart():
    rows = [row(1, "resolved"), row(2, "resolved", wall=20.0), row(3, "unresolved", outcome_="needs-human"),
            {**row(4, "error"), "reason": "environment"}]
    s = bench.summary(rows)
    assert (s["tasks"], s["errors"], s["resolved"], s["resolve_rate"]) == (4, 1, 2, 0.667), s
    assert s["median_wall_min"] == 10.0 and s["p90_wall_min"] == 20.0 and s["escalation_rate"] == 0.333, s
    assert s["cost_per_resolved"] == 4.0 and s["comparable"] is True, s
    assert bench.summary([row(1, "error"), row(2, "error"), row(3, "resolved")])["comparable"] is False


def test_verdict_needs_a_clear_margin():
    base = [row(i, "resolved") for i in range(10)]
    assert bench.verdict(base, base[:8] + [row(8, "unresolved"), row(9, "unresolved")]) == "worse"
    assert bench.verdict(base, base[:9] + [row(9, "unresolved")]) == "no clear change"
    assert bench.verdict(base, base[:9] + [row(9, "unresolved")], smoke=True) == "worse"
    assert bench.verdict(base, [row(i, "resolved", wall=13.0) for i in range(10)]) == "worse"
    assert bench.verdict(base, [row(i, "resolved", wall=7.0) for i in range(10)]) == "better"
    runs = bench.bench_dir("bench-demo") / "runs"
    for name, suite in (("cmp-a", "demo-v1"), ("cmp-b", "demo-v2")):
        (runs / name).mkdir(parents=True, exist_ok=True)
        (runs / name / "run.json").write_text(json.dumps({"suite": suite, "smoke": False, "draft": False}))
        bench.write_rows(runs / name / "results.jsonl", base)
    try:
        bench.compare_runs("bench-demo", "cmp-a", "cmp-b")
    except bench.BenchError as e:
        assert "different suites" in str(e), e
    else:
        raise AssertionError("runs of different suites were compared")


def test_compare_refuses_other_selections_and_partial_runs():
    runs = bench.bench_dir("bench-demo") / "runs"

    def make(name, ids, **head):
        (runs / name).mkdir(parents=True, exist_ok=True)
        (runs / name / "run.json").write_text(json.dumps({"suite": "demo-v1", "smoke": False, "tasks": None,
                                                          "draft": False, **head}))
        bench.write_rows(runs / name / "results.jsonl", [{**row(0, "resolved"), "instance_id": i} for i in ids])

    def refused(a, b, words):
        try:
            bench.compare_runs("bench-demo", a, b)
        except bench.BenchError as e:
            assert words in str(e), e
        else:
            raise AssertionError(f"{a} and {b} were compared")

    make("sel-full", ["demo-v1-1", "demo-v1-2"])
    make("sel-full2", ["demo-v1-1", "demo-v1-2"])
    make("sel-smoke", ["demo-v1-2"], smoke=True)
    make("sel-one", ["demo-v1-1"], tasks=["demo-v1-1"])
    make("sel-two", ["demo-v1-2"], tasks=["demo-v1-2"])
    make("sel-cut", ["demo-v1-1"])
    refused("sel-full", "sel-smoke", "different task selections")
    refused("sel-one", "sel-two", "different task selections")
    refused("sel-full", "sel-cut", "did not finish")
    assert "verdict: no clear change" in bench.compare_runs("bench-demo", "sel-full", "sel-full2")


def smoke_run(conf, name, suite, rows):
    """A finished smoke run of suite under a project's bench folder; the suite's smoke list is t-0..t-2."""
    for s in ("s-v1", "s-v2"):
        (conf / "bench" / s).mkdir(parents=True, exist_ok=True)
        (conf / "bench" / s / "suite.json").write_text(json.dumps({"frozen": True, "smoke": ["t-0", "t-1", "t-2"]}))
    run_dir = conf / "bench" / "runs" / name
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(json.dumps({"suite": suite, "smoke": True, "tasks": None, "draft": False}))
    bench.write_rows(run_dir / "results.jsonl", rows)
    return run_dir


def test_smoke_runs_once_per_build_and_logs_a_verdict():
    conf = HOME / "projects" / "smokey"
    conf.mkdir(parents=True)
    (conf / "config.json").write_text(json.dumps({"bench": {"smoke_after_engine_change": True, "suite": "s-v1"}}))
    smoke_run(conf, "old", "s-v1", [row(i, "resolved") for i in range(3)])
    (conf / "bench" / "smoke-last.json").write_text(json.dumps({"engine_build": "0.1.0+old", "run": "old"}))
    calls = []

    def fake_run(project, name, smoke=False, out=print, **kw):
        calls.append((project, name, smoke))
        return smoke_run(conf, "new", name, [row(0, "resolved"), row(1, "unresolved"), row(2, "unresolved")])

    real_run, real_identity = bench.run_suite, bench.version.identity
    bench.run_suite, bench.version.identity = fake_run, lambda: "0.1.0+new"
    try:
        lines = []
        bench.smoke_after_engine_change(lines.append)
        assert calls == [("smokey", "s-v1", True)] and lines == ["bench smoke smokey: new: worse"], (calls, lines)
        bench.smoke_after_engine_change(lines.append)  # same build: no second run
        assert len(calls) == 1, calls
        assert json.loads((conf / "bench" / "smoke-last.json").read_text()) == {"engine_build": "0.1.0+new", "run": "new"}
    finally:
        bench.run_suite, bench.version.identity = real_run, real_identity


def test_smoke_never_raises_when_the_build_is_unreadable():
    real_identity = bench.version.identity

    def broken():
        raise FileNotFoundError("VERSION")

    bench.version.identity = broken
    try:
        lines = []
        bench.smoke_after_engine_change(lines.append)  # factory loop calls this; it must not stop the loop
        assert lines == ["bench smoke smokey skipped: VERSION"], lines  # smokey opted in above
    finally:
        bench.version.identity = real_identity


def test_one_bench_run_per_project_at_a_time():
    lock = bench.bench_dir("bench-demo") / "run.lock"
    lock.write_text("held by another run\n")
    try:
        bench.run_suite("bench-demo", "demo-v1", smoke=True)
    except bench.BenchBusy as e:
        assert "run.lock" in str(e), e
    else:
        raise AssertionError("a bench run started while another held the project")
    marker = HOME / "projects" / "smokey" / "bench" / "smoke-last.json"
    before = marker.read_text()
    smokey_lock = bench.bench_dir("smokey") / "run.lock"
    smokey_lock.write_text("held\n")
    real_identity = bench.version.identity
    bench.version.identity = lambda: "0.1.0+busy"
    try:
        lines = []
        bench.smoke_after_engine_change(lines.append)
        assert len(lines) == 1 and lines[0].startswith("bench smoke smokey busy:"), lines
        assert marker.read_text() == before  # not claimed: the next restart tries again
    finally:
        bench.version.identity = real_identity
        smokey_lock.unlink()
        lock.unlink()
    path = bench.config_path("bench-demo")
    c = json.loads(path.read_text())
    path.write_text(json.dumps({**c, "daily_budget_usd": 0}))
    try:
        bench.run_suite("bench-demo", "demo-v1", smoke=True, out=lambda line: None)
    finally:
        path.write_text(json.dumps(c))
    assert not lock.exists()  # released after the run


def test_smoke_compares_only_finished_comparable_runs_of_one_suite():
    conf = HOME / "projects" / "smokey"
    marker = conf / "bench" / "smoke-last.json"
    good = [row(i, "resolved") for i in range(3)]
    cases = [("errs", "s-v1", [row(i, "error") for i in range(3)], "results not comparable", "new"),
             ("cut", "s-v1", [], "did not finish", "new"),
             ("moved", "s-v2", good, "different suites", "moved")]  # a good run on a new suite is the next baseline
    real_run, real_identity = bench.run_suite, bench.version.identity
    try:
        for n, (name, suite, rows, words, baseline) in enumerate(cases):
            c = json.loads((conf / "config.json").read_text())
            (conf / "config.json").write_text(json.dumps({"bench": {**c["bench"], "suite": suite}}))
            bench.run_suite = lambda project, s, smoke=False, out=print, name=name, rows=rows, **kw: smoke_run(conf, name, s, rows)
            bench.version.identity = lambda n=n: f"0.1.0+case{n}"
            lines = []
            bench.smoke_after_engine_change(lines.append)
            assert len(lines) == 1 and lines[0].startswith(f"bench smoke smokey: {name}: not compared: "), lines
            assert words in lines[0], lines
            assert json.loads(marker.read_text()) == {"engine_build": f"0.1.0+case{n}", "run": baseline}, marker.read_text()
    finally:
        bench.run_suite, bench.version.identity = real_run, real_identity


def test_score_puts_the_test_harness_files_back_before_the_hidden_tests_run():
    repo, base, fix = change_repo(
        "harness", {"a.txt": b"a\n", "pytest.ini": b"[pytest]\naddopts = -q\n"},
        {"a.txt": b"b\n", "tests/test_new.py": b"x\n"})
    run_git(GIT + ["checkout", "-q", "-b", "agent", base], cwd=repo)
    forged = ("conftest.py", "src/pkg/conftest.py", "sitecustomize.py", "x.pth", "tox.ini", "pytest.toml",
              ".pytest.toml", ".pytest.ini", "evil.dist-info/entry_points.txt", "src/evil.egg-info/entry_points.txt")
    for f, text in (("a.txt", "b\n"), ("pytest.ini", "[pytest]\naddopts = -p forged\n"),
                    *((f, "forged\n") for f in forged)):
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text(text)
    run_git(GIT + ["add", "-A"], cwd=repo)
    run_git(GIT + ["commit", "-q", "-m", "agent"], cwd=repo)
    suite = {"test_cmd": f"{shlex.quote(PY)} {shlex.quote((TMP / 'strict_runner.py').as_posix())} {{files}}"}
    task = {"base_commit": base, "fix_sha": fix, "repo": str(repo),
            "test_patch": bench.split_change(repo, base, fix, bench.TEST_GLOBS)}
    (TMP / "harness-task").mkdir()
    assert bench.score(suite, task, repo, "origin/agent", TMP / "harness-task") == {"tests/test_new.py::t": "PASSED"}
    dest = TMP / "harness-task" / "score"
    assert (dest / "pytest.ini").read_bytes().replace(b"\r\n", b"\n") == b"[pytest]\naddopts = -q\n"
    assert (dest / "a.txt").read_bytes().replace(b"\r\n", b"\n") == b"b\n"  # the agent's code stays
    for f in forged:
        assert not (dest / f).exists(), f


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


HOME_RUNNER = r"""
import os, sys
for k in sys.argv[1:]:
    print("FAILED home::%s" % k if os.environ.get(k) == os.environ.get("BENCH_TEST_OPERATOR_" + k) else "PASSED home::%s" % k)
"""


def test_host_scoring_runs_with_a_fresh_home():
    (TMP / "home_runner.py").write_text(HOME_RUNNER)
    keys = ["HOME", "USERPROFILE", "XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA"]
    saved = {k: os.environ.get(k) for k in keys}
    for k in keys:
        os.environ[k] = os.environ["BENCH_TEST_OPERATOR_" + k] = str(TMP / ("operator-" + k.lower()))
    try:
        (TMP / "home-co").mkdir()
        suite = {"test_cmd": f"{shlex.quote(PY)} {shlex.quote((TMP / 'home_runner.py').as_posix())} " + " ".join(keys)}
        results = bench.run_tests(TMP / "home-co", suite, [])
    finally:
        for k, v in saved.items():
            os.environ.pop("BENCH_TEST_OPERATOR_" + k)
            os.environ.pop(k) if v is None else os.environ.update({k: v})
    assert results == {f"home::{k}": "PASSED" for k in keys}, results


def test_setup_takes_the_bench_lock():
    lock = bench.bench_dir("bench-demo") / "run.lock"
    lock.write_text("held\n")
    try:
        bench.setup_project("bench-demo", "demo-v1")
    except bench.BenchBusy as e:
        assert "run.lock" in str(e), e
    else:
        raise AssertionError("setup ran while a bench run held the project")
    finally:
        lock.unlink()


def test_compare_refuses_a_malformed_run_cleanly():
    runs = bench.bench_dir("bench-demo") / "runs"
    for name, text in (("bad-json", "{not json"), ("bad-shape", "[1, 2]")):
        (runs / name).mkdir(parents=True, exist_ok=True)
        (runs / name / "run.json").write_text(text)
        try:
            bench.compare_runs("bench-demo", name, "sel-full")
        except bench.BenchError as e:
            assert name in str(e), e
        else:
            raise AssertionError(f"{name} was compared")


def test_smoke_ignores_a_marker_run_that_is_not_a_plain_name():
    conf = HOME / "projects" / "smokey"
    marker = conf / "bench" / "smoke-last.json"
    (conf / "config.json").write_text(json.dumps({"bench": {"smoke_after_engine_change": True, "suite": "s-v1"}}))
    real_run, real_identity = bench.run_suite, bench.version.identity
    bench.run_suite = lambda project, s, smoke=False, out=print, **kw: smoke_run(conf, "fresh", s, [row(i, "resolved") for i in range(3)])
    try:
        for n, bad in enumerate(["../runs/fresh", ["x"], 7]):
            marker.write_text(json.dumps({"engine_build": "old", "run": bad}))
            bench.version.identity = lambda n=n: f"0.1.0+marker{n}"
            lines = []
            bench.smoke_after_engine_change(lines.append)
            assert lines == ["bench smoke smokey: fresh"], lines
            assert json.loads(marker.read_text()) == {"engine_build": f"0.1.0+marker{n}", "run": "fresh"}
    finally:
        bench.run_suite, bench.version.identity = real_run, real_identity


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


AUTOLOAD_RUNNER = r"""
import os
print("%s env::autoload" % ("PASSED" if os.environ.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") == "1" else "FAILED"))
"""


def test_scoring_loads_no_pytest_plugin_by_entry_point():
    (TMP / "autoload_runner.py").write_text(AUTOLOAD_RUNNER)
    (TMP / "autoload-co").mkdir()
    suite = {"test_cmd": f"{shlex.quote(PY)} {shlex.quote((TMP / 'autoload_runner.py').as_posix())}"}
    assert bench.run_tests(TMP / "autoload-co", suite, []) == {"env::autoload": "PASSED"}


def link_dir(link, target):
    """A link to a folder: a symlink, or on Windows without the symlink privilege a junction."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def test_harness_is_never_written_through_a_link_on_the_branch():
    outside = TMP / "outside"
    outside.mkdir()
    for f in ("conftest.py", "host.ini"):
        (outside / f).write_text("host\n")
    repo, base, fix = change_repo("linked", {"a.txt": b"a\n", "pytest.ini": b"[pytest]\n", "pkg/conftest.py": b"ok\n"},
                                  {"a.txt": b"b\n", "tests/test_new.py": b"x\n"})
    run_git(GIT + ["checkout", "-q", "-b", "agent", base], cwd=repo)
    run_git(GIT + ["rm", "-q", "-r", "pkg", "pytest.ini"], cwd=repo)
    for path, target in (("pkg", outside.as_posix()), ("pytest.ini", (outside / "host.ini").as_posix())):
        blob = run_git(["git", "hash-object", "-w", "--stdin"], cwd=repo, input=target).stdout.strip()
        run_git(["git", "update-index", "--add", "--cacheinfo", f"120000,{blob},{path}"], cwd=repo)
    run_git(GIT + ["commit", "-q", "-m", "links"], cwd=repo)
    task = {"base_commit": base, "fix_sha": fix, "repo": str(repo),
            "test_patch": bench.split_change(repo, base, fix, bench.TEST_GLOBS)}
    suite = {"test_cmd": f"{shlex.quote(PY)} {shlex.quote((TMP / 'strict_runner.py').as_posix())} {{files}}"}
    (TMP / "linked-task").mkdir()
    try:  # a host that checks out links (Linux) refuses; one that writes them as files (Windows) just scores
        bench.score(suite, task, repo, "origin/agent", TMP / "linked-task")
    except bench.Unsafe:
        pass
    dest = TMP / "linked-co"  # the same branch with a real folder link, whatever this host's git does with links
    bench.checkout(repo, "agent", dest)
    (dest / "pkg").unlink()
    link_dir(dest / "pkg", outside)
    try:
        bench.put_harness(dest, str(repo), fix)
    except bench.Unsafe as e:
        assert "pkg/conftest.py" in str(e), e
    else:
        raise AssertionError("put_harness wrote through a link on the branch")
    assert [(outside / f).read_text() for f in ("conftest.py", "host.ini")] == ["host\n", "host\n"]


def test_trusted_cache_does_not_carry_from_one_task_to_the_next():
    log = TMP / "trusted-seen.log"
    (TMP / "trusted_run.py").write_text(f"""
import os, sys
from pathlib import Path
caches = Path(os.environ["FACTORY_HOME"]) / "work" / os.environ["FACTORY_PROJECT"] / "caches"
seen = (caches / "trusted" / "pkg.txt").exists() or (caches / "trusted-commit").exists()
with open({str(log)!r}, "a") as f:
    f.write("present\\n" if seen else "absent\\n")
(caches / "trusted").mkdir(parents=True, exist_ok=True)
(caches / "trusted" / "pkg.txt").write_text("from this task's base")
(caches / "trusted-commit").write_text("this task's base")
sys.exit(1)
""")
    real = bench.RUN
    bench.RUN = [PY, (TMP / "trusted_run.py").as_posix()]
    try:
        bench.run_suite("bench-demo", "demo-v1", only=["demo-v1-1", "demo-v1-2"])
    finally:
        bench.RUN = real
    assert log.read_text().split() == ["absent", "absent"], log.read_text()


def test_smoke_unclaims_its_build_when_no_task_starts():
    conf = HOME / "projects" / "smokey"
    marker = conf / "bench" / "smoke-last.json"
    (conf / "config.json").write_text(json.dumps({"bench": {"smoke_after_engine_change": True, "suite": "s-v1"}}))
    before = marker.read_bytes()
    real_run, real_identity = bench.run_suite, bench.version.identity
    bench.version.identity = lambda: "0.1.0+unclaimed"
    try:
        for err, word in ((bench.BenchBusy("factory run in progress"), "busy"), (bench.NotStarted("no docker"), "not started")):
            def fake(*_, err=err, **kw):
                raise err
            bench.run_suite = fake
            lines = []
            bench.smoke_after_engine_change(lines.append)
            assert len(lines) == 1 and lines[0].startswith(f"bench smoke smokey {word}:"), lines
            assert marker.read_bytes() == before, marker.read_text()  # the next restart tries again
    finally:
        bench.run_suite, bench.version.identity = real_run, real_identity


def test_run_refuses_unless_jobs_run_in_containers():
    central = HOME / "config.json"
    saved = central.read_text() if central.exists() else None
    os.environ.pop("BENCH_ALLOW_LOCAL")
    runs = bench.bench_dir("bench-demo") / "runs"
    before = sorted(p.name for p in runs.iterdir())
    try:
        for text in (None, json.dumps({"runner": "local"}), "{not json"):
            central.unlink(missing_ok=True) if text is None else central.write_text(text)
            for call in (lambda: bench.run_suite("bench-demo", "demo-v1", only=["demo-v1-2"]),
                         lambda: bench.run_task("bench-demo", {}, {"instance_id": "x"}, runs / "nope" / "x")):
                try:
                    call()
                except bench.NotStarted as e:
                    assert "runner" in str(e), e
                else:
                    raise AssertionError(f"a bench task ran with central config {text!r}")
        assert sorted(p.name for p in runs.iterdir()) == before  # no run folder, no row
        central.write_text(json.dumps({"runner": "docker"}))
        bench.require_docker()
    finally:
        os.environ["BENCH_ALLOW_LOCAL"] = "1"
        central.unlink(missing_ok=True) if saved is None else central.write_text(saved)


def test_reset_heals_a_missing_or_broken_origin_and_clone():
    tasks = {t["instance_id"]: t for t in bench.load_suite("bench-demo", "demo-v1")[1]}
    origin, clone = bench.bench_dir("bench-demo") / "origin.git", HOME / "work" / "bench-demo" / "repo"
    for n, broken in enumerate(("missing", "empty")):
        bench.remove(origin)
        bench.remove(clone)
        if broken == "empty":
            origin.mkdir()
            clone.mkdir()
        folder = bench.bench_dir("bench-demo") / "runs" / "heal" / str(n)
        folder.mkdir(parents=True)
        bench.reset_project("bench-demo", tasks["demo-v1-2"], folder)
        assert bench.git("rev-parse", "main", cwd=clone).strip() == SHAS["base"], broken


def test_docker_scoring_runs_the_tests_in_a_launcher_checks_container():
    co = TMP / "launch-co"
    co.mkdir()
    started = f"print({bench.STARTED!r})"
    seen, says = [], []

    def fake(role, job, cmd, cwd, env=None, stage=None, values=None, **kw):
        seen.append((role, stage, job, Path(cmd[-1]).read_text(encoding="utf-8"), values, env.get("FACTORY_PROJECT"),
                     "GH_TOKEN" in env))
        return subprocess.Popen([PY, "-c", says.pop(0)], **kw)

    def score(code):
        says[:] = [code]
        return bench.run_tests(co, {"test_cmd": "run {files}"}, ["t.py"], project="p")
    real, was = bench.proc.run_command, os.environ.get("FACTORY_PROJECT")
    bench.proc.run_command = fake
    os.environ["GH_TOKEN"] = "secret"
    try:
        assert score(f"{started}; print('PASSED t.py::a')") == {"t.py::a": "PASSED"}
        assert seen == [("checks", "checks", bench.SCORE_JOB, f"echo {bench.STARTED}\nrun t.py\n",
                         {**GATE_VALUES, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, "p", False)], seen
        # the project's gate_env reaches the tests as at the gate, but cannot turn plugin autoload back on
        (HOME / "projects" / "gated").mkdir(parents=True)
        (HOME / "projects" / "gated" / "config.json").write_text(json.dumps(
            {"gate_env": {"SVC_URL": "http://db:5432", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "0"}}))
        says[:] = [started]
        bench.run_tests(co, {"test_cmd": "run"}, [], project="gated")
        assert seen[-1][4] == {**GATE_VALUES, "SVC_URL": "http://db:5432", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, seen
        seen.clear()
        assert score(f"{started}; import sys; sys.exit(1)") == {}  # it ran and said nothing: the branch's
        # the bench's fault, never the branch's: a launcher refusal (its reason on stdout, exit 2), no launcher at
        # all, or a launcher that went away mid-run (the launch client's own line on its stderr)
        for never in ("import sys; print('launcher: refused: image not permitted'); sys.exit(2)",
                      "import sys; sys.stderr.write('factory: the launcher at /x: refused'); sys.exit(1)",
                      f"import sys; {started}; sys.stderr.write('factory: the launcher at /x: hung up'); sys.exit(1)"):
            try:
                score(never)
            except bench.BenchError as e:
                assert not isinstance(e, bench.Unsafe) and "did not run the checks script" in str(e), e
            else:
                raise AssertionError("an infrastructure fault was scored against the branch")
    finally:
        bench.proc.run_command = real
        del os.environ["GH_TOKEN"]
    assert os.environ.get("FACTORY_PROJECT") == was  # the smoke run's loop keeps its own project


def test_docker_setup_runs_as_setup_gate_and_its_failure_is_the_branchs():
    (HOME / "projects" / "setupy").mkdir(parents=True)
    (HOME / "projects" / "setupy" / "setup.sh").write_bytes(b"# caf\xe9 (cp1252)\npip install -e .\n")  # not UTF-8
    seen, says = [], []

    def fake(role, job, cmd, cwd, env=None, stage=None, values=None, **kw):
        seen.append((role, stage, Path(cmd[-1]).read_bytes()))
        return subprocess.Popen([PY, "-c", says.pop(0)], **kw)
    real = bench.proc.run_command
    bench.proc.run_command = fake
    try:
        says[:] = [f"print({bench.STARTED!r})"]
        bench.set_up(TMP, "setupy", 60)
        assert seen == [("setup", "setup-gate", f"echo {bench.STARTED}\n".encode() + b"# caf\xe9 (cp1252)\npip install -e .\n\n")], seen
        says[:] = [f"import sys; print({bench.STARTED!r}); sys.exit(3)"]
        try:
            bench.set_up(TMP, "setupy", 60)
        except bench.Unsafe as e:  # unresolved, as the gate fails it
            assert "setup.sh failed (exit 3)" in str(e), e
        else:
            raise AssertionError("a failing setup.sh was ignored")
        bench.set_up(TMP, "no-setup", 60)  # a project without setup.sh: nothing runs
        assert len(seen) == 2, seen
    finally:
        bench.proc.run_command = real


def test_docker_score_runs_no_host_git_after_setup_and_uses_the_launchers_checkout():
    repo, base, fix = change_repo("gatework", {"a.txt": b"a\n", "pytest.ini": b"[pytest]\n"},
                                  {"a.txt": b"b\n", "tests/test_new.py": b"def test_x():\n    assert 0\n"})
    task = {"base_commit": base, "fix_sha": fix, "repo": str(repo),
            "test_patch": bench.split_change(repo, base, fix, bench.TEST_GLOBS)}
    where = HOME / "work" / "p" / "runs" / bench.SCORE_JOB / "gate" / "work"
    seen, after = [], []

    def setup(dest, project, timeout):  # what the branch's build code, run by setup.sh, could leave behind
        dest = Path(dest)
        seen.append(("setup", (dest / "tests" / "test_new.py").exists(), (dest / ".git" / "objects" / "info" / "alternates").exists(),
                     real_ok("cat-file", "-e", f"{fix}^{{tree}}", cwd=dest)))
        after.append("setup ran")  # from here on, any host git call is recorded
        (dest / ".venv" / "locked").mkdir(parents=True)
        (dest / ".venv" / "__editable__.pkg.pth").write_text("/work/src\n")
        (dest / ".venv" / "locked" / "f").write_text("x")
        os.chmod(dest / ".venv" / "locked", 0o500)  # the next removal must still work

    def tests(dest, suite, files, project=None):
        seen.append(("tests", Path(dest), project, (Path(dest) / ".venv" / "__editable__.pkg.pth").exists()))
        return {}

    def record(fn):
        return lambda *a, **k: (after.append(("git", a)) if after else None, fn(*a, **k))[1]
    real = bench.set_up, bench.run_tests, bench.git, bench.git_ok
    real_ok = bench.git_ok
    bench.set_up, bench.run_tests, bench.git, bench.git_ok = setup, tests, record(bench.git), record(bench.git_ok)
    try:
        bench.score({}, task, repo, fix, TMP / "gatework-task", project="p")
    finally:
        bench.set_up, bench.run_tests, bench.git, bench.git_ok = real
    # setup.sh sees the hidden tests already in and a checkout with its own objects; the host runs no git after it
    # (a job container can write .git, whose config could make host git run commands), and leaves what it
    # installed; the checkout is removed after, locked folder and all, so no next reset carries it
    assert seen == [("setup", True, False, True), ("tests", where, "p", True)], seen
    assert after == ["setup ran"], after
    assert not where.parent.parent.exists()


def test_docker_scoring_must_pass_the_fix_itself_first():
    task = {"repo": "r", "fix_sha": "f", "FAIL_TO_PASS": ["t::a"], "PASS_TO_PASS": ["t::b"]}
    real = bench.score
    try:
        bench.score = lambda *a, **k: {"t::a": "PASSED", "t::b": "PASSED"}
        bench.calibrate({}, task, TMP, "p")
        for fake, word in ((lambda *a, **k: {"t::a": "PASSED"}, "do not pass"), (lambda *a, **k: {}, "do not pass"),
                           (lambda *a, **k: None, "do not pass")):
            bench.score = fake
            try:
                bench.calibrate({}, task, TMP, "p")
            except bench.BenchError as e:  # an error row: the containers' fault, not the branch's
                assert not isinstance(e, bench.Unsafe) and word in str(e), e
            else:
                raise AssertionError("scoring ran in containers that fail the fix")

        def unsafe(*a, **k):
            raise bench.Unsafe("setup.sh failed (exit 1) on the branch")
        bench.score = unsafe
        try:
            bench.calibrate({}, task, TMP, "p")
        except bench.BenchError as e:
            assert not isinstance(e, bench.Unsafe) and "fail the fix itself" in str(e), e
        else:
            raise AssertionError("a setup.sh that fails on the fix was scored against the branch")
    finally:
        bench.score = real


def test_a_docker_mode_run_calibrates_then_scores_through_the_launcher():
    seen = []
    real = bench.score, bench.calibrate, bench.local_runner, bench.require_docker
    bench.score = lambda suite, task, repo, rev, folder, project=None: seen.append((rev.startswith("origin/"), project)) or {}
    bench.calibrate = lambda suite, task, folder, project: seen.append(("calibrated", project))
    bench.local_runner, bench.require_docker = (lambda: False), (lambda: None)
    try:
        run_dir = bench.run_suite("bench-demo", "demo-v1", only=["demo-v1-2"], draft=True)
    finally:
        bench.score, bench.calibrate, bench.local_runner, bench.require_docker = real
    assert seen == [("calibrated", "bench-demo"), (True, "bench-demo")], (seen, bench.read_rows(run_dir / "results.jsonl"))


def test_scoring_drops_bytecode_and_refuses_a_folder_at_a_harness_path():
    repo, base, fix = change_repo("pyc", {"a.txt": b"a\n", "pytest.ini": b"[pytest]\n"},
                                  {"a.txt": b"b\n", "tests/test_new.py": b"x\n"})
    co = TMP / "pyc-co"
    bench.checkout(repo, fix, co)
    for f in ("tests/test_new.pyc", "tests/__pycache__/test_new.cpython-312.pyc"):
        (co / f).parent.mkdir(parents=True, exist_ok=True)
        (co / f).write_bytes(b"forged")
    bench.drop_bytecode(co)
    assert not list(co.rglob("*.pyc")), list(co.rglob("*.pyc"))
    (co / "pytest.ini").unlink()
    (co / "pytest.ini").mkdir()
    try:
        bench.put_harness(co, str(repo), fix)
    except bench.Unsafe as e:  # unresolved, not an error row
        assert "folder" in str(e), e
    else:
        raise AssertionError("a folder at a harness path got through")


def test_default_command_runs_the_real_pytest_not_one_on_the_branch():
    if sys.version_info < (3, 11):  # -P is 3.11's
        return
    real, co = TMP / "site", TMP / "shadow-co"
    real.mkdir()
    co.mkdir()
    (real / "pytest.py").write_text("def main():\n    print('PASSED real::t')\n    return 0\n")
    (co / "pytest.py").write_text("print('PASSED fake::t')\ndef main():\n    return 0\n")
    os.environ["PYTHONPATH"] = str(real)
    try:
        cmd = bench.DEFAULT_CMD.replace("python", shlex.quote(PY), 1)
        assert bench.run_tests(co, {"test_cmd": cmd}, []) == {"real::t": "PASSED"}
    finally:
        del os.environ["PYTHONPATH"]


def test_a_run_stopped_after_paid_tasks_is_not_unstarted():
    calls = []

    def fake(project, meta, task, folder):
        calls.append(task["instance_id"])
        if len(calls) > 1:
            raise bench.BenchBusy("factory run in progress")
        return {**bench.blank_row(task), "status": "unresolved"}
    real = bench.run_task
    bench.run_task = fake
    try:
        bench.run_suite("bench-demo", "demo-v1", out=lambda _: None)
    except bench.NotStarted:
        raise AssertionError("a paid-for run was read as not started, so smoke would unclaim and pay again")
    except bench.BenchError as e:
        assert "--resume" in str(e), e
    else:
        raise AssertionError("the busy task was skipped silently")
    finally:
        bench.run_task = real
    assert len(calls) == 2, calls


if __name__ == "__main__":
    setup()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
