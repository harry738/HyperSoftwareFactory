# Replay benchmark (`factory bench`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `factory bench import | setup | run | compare` replays a project's merged changes through the real factory pipeline, offline, and scores each run, so an engine change can be called better, worse or no different.

**Architecture:** One new engine module `factory/bin/bench.py` (import, setup, run, scoring, summary, compare), one offline `gh` stand-in `factory/bin/bench_gh.py` that the engine reaches through the existing `FACTORY_GH` setting, a `bench` branch in `factory/bin/factory`, and a two-line hook in `factory loop` for smoke runs. All suite data lives under `$FACTORY_HOME/projects/<project>/bench/`. Spec: [docs/specs/2026-12-11-replay-benchmark-design.md](../../specs/2026-12-11-replay-benchmark-design.md).

**Tech Stack:** Python 3 standard library only (`factory/` rule), git, bash; Docker only when a suite names an image.

## Global Constraints

- `factory/` uses the Python standard library only. No new dependency.
- Tests are plain scripts: `test_*` functions with bare `assert`, run from `__main__`. No framework. New tests go in `factory/test_bench.py`; nothing is added to `factory/test_run.py`.
- Public repo: no real project name, private repo or local path in code, tests, docs or commit messages. Examples use `your-org/project-alpha`.
- Every PR adds one `changelog.d/<branch-or-rm>.md` fragment with a `### Added` heading and `- ` entries naming `RM-099`. Never edit `CHANGELOG.md`.
- One task = one PR to `main`, about 5 files / 150 changed lines. All touch `factory/bin`, so all are `human-merge`: the operator merges.
- Never run `scripts/test.sh engine` or `factory/test_run.py` during a factory stage. Before every non-`wip:` push run `bash scripts/test.sh` (AGENTS.md Build Rule 2) and paste the result on the PR.
- Commit and push WIP before any long test run (`wip:` subject, draft PR).
- `LF` line endings in `factory/**`.
- Branch prefix `claude/` (or the agent's own prefix). Commit messages end with the session's co-author line.

## File map

| File | Created in | Responsibility |
|---|---|---|
| `factory/bin/bench.py` | Task 1, extended in 3, 4, 5 | Everything the bench does except answering `gh` |
| `factory/bin/bench_gh.py` | Task 2 | Offline `gh`: answers from one task's brief, records writes, fails loudly |
| `factory/bin/factory` | Task 1 (dispatch), Task 5 (loop hook) | CLI entry and loop |
| `factory/test_bench.py` | Task 1, extended in every task | All bench tests |
| `docs/operator-guide.md` | Task 3 | Operator steps for a bench project |
| `changelog.d/rm099-bench-<n>.md` | every task | Changelog fragment |

---

### Task 1: Task format and `factory bench import`

**Files:**
- Create: `factory/bin/bench.py`
- Modify: `factory/bin/factory` (docstring usage block near line 20, imports near line 103, dispatch before the `kaizen` branch near line 934)
- Create: `factory/test_bench.py`
- Create: `changelog.d/rm099-bench-1.md`

**Interfaces:**
- Produces (used by Tasks 3–5): `bench.BenchError`, `bench.Drop`, `bench.home() -> Path`, `bench.bench_dir(project) -> Path`, `bench.git(*args, cwd=None) -> str` (raises `BenchError`), `bench.git_ok(*args, cwd=None) -> bool`, `bench.read_rows(path) -> list[dict]`, `bench.write_rows(path, rows)`, `bench.patch_files(patch) -> list[str]`, `bench.run_tests(checkout, suite: dict, files: list[str]) -> dict[str, str]`, `bench.checkout(repo, rev, dest)`, `bench.put_hidden_tests(dest, base, test_patch) -> bool`, `bench.load_suite(project, name) -> (dict, list[dict])`, `bench.options(args, names, flags=()) -> dict`, `bench.main(argv) -> int`, `bench.USAGE`.
- Task dict keys: `instance_id, repo, base_commit, problem_statement, test_patch, FAIL_TO_PASS, PASS_TO_PASS, source_pr, fix_sha`.
- `suite.json` keys: `suite, source, test_globs, test_cmd, image, smoke, frozen`.

The task is about 200 lines of code. If review asks for the size cap, split into two stacked PRs at `import_suite` (helpers and `validate` first, then `import_suite`, `main` and the CLI branch).

- [ ] **Step 1: Write the failing test**

Create `factory/test_bench.py`:

```python
"""`factory bench` (RM-099): the replay benchmark's import, offline gh, run, scoring and compare, on a tiny local
source repo with stand-ins for gh and claude. No network, no model calls.

Run from anywhere: python factory/test_bench.py
"""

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
import bench  # noqa: E402  factory/bin/bench.py, after FACTORY_HOME is set

PY = Path(sys.executable).as_posix()
GIT = ["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
TEST_CMD = f"{shlex.quote(PY)} run_tests.py {{files}}"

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
    subprocess.run(GIT + ["add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(GIT + ["commit", "-q", "-m", msg], cwd=repo, check=True, capture_output=True)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def setup():
    """A source repo with three merged changes: two that make tasks and one that is dropped."""
    global SRC
    SRC = TMP / "source"
    SRC.mkdir()
    subprocess.run(GIT + ["init", "-q", "-b", "main"], cwd=SRC, check=True)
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


def test_cli_refuses_an_incomplete_import():
    r = subprocess.run([sys.executable, str(BIN / "factory"), "bench", "import", "bench-demo"],
                       capture_output=True, text=True, env={**os.environ, "FACTORY_HOME": str(HOME)})
    assert r.returncode == 1 and r.stderr.startswith("factory: bench: import needs --from and --suite"), (r.returncode, r.stderr)


if __name__ == "__main__":
    setup()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
```

- [ ] **Step 2: Run the test to see it fail**

Run: `python factory/test_bench.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'bench'`.

- [ ] **Step 3: Write `factory/bin/bench.py`**

```python
"""Replay benchmark (RM-099): replay a project's merged changes through the factory, offline, and score them.

Usage (through factory/bin/factory):
  factory bench import <project> --from <owner/repo> --suite <name> [--limit N] [--clone-from <path>]
                       [--test-cmd <cmd>] [--image <image>]

Everything lives in $FACTORY_HOME/projects/<project>/bench/. Design: docs/specs/2026-12-11-replay-benchmark-design.md
"""

import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent
GH = shlex.split(os.environ.get("FACTORY_GH", "gh"))  # tests point this at a stand-in
TEST_GLOBS = ["tests/**", "**/test_*.py", "test_*.py"]
DEFAULT_CMD = "python -m pytest -rA -q -p no:cacheprovider {files}"
RESULT = re.compile(r"^(PASSED|FAILED|ERROR)\s+(\S+)", re.M)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
USAGE = ("usage: factory bench import <project> --from <owner/repo> --suite <name> [--limit N] [--clone-from <path>] "
         "[--test-cmd <cmd>] [--image <image>]")


class BenchError(Exception):
    """A bench command cannot go on; the message says why."""


class Drop(BenchError):
    """A merged change that cannot be a task; the message is the reason."""


def home():
    return Path(os.environ.get("FACTORY_HOME") or Path.home() / "factory-home")


def bench_dir(project):
    if not NAME.fullmatch(project):
        raise BenchError(f"bad project name {project!r}")
    return home() / "projects" / project / "bench"


def git(*args, cwd=None):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise BenchError(f"git {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def git_ok(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True).returncode == 0


def gh_json(*args):
    r = subprocess.run([*GH, *args], capture_output=True, text=True)
    if r.returncode:
        raise BenchError(f"gh {' '.join(args[:2])}: {(r.stderr or r.stdout).strip()[:300]}")
    return json.loads(r.stdout)


def read_rows(path):
    """The JSON objects in a .jsonl file; unreadable lines and a missing file give nothing."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def write_rows(path, rows):
    Path(path).write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="\n")


def is_test(path, globs):
    return any(fnmatch.fnmatch(path, g) for g in globs)


def patch_files(patch):
    """The paths a unified diff writes."""
    return re.findall(r"^diff --git a/\S+ b/(\S+)$", patch, re.M)


def clean_brief(text):
    """The brief without fenced code blocks or diff lines, so the answer is not handed over."""
    text = re.sub(r"```.*?(?:```|\Z)", "", text or "", flags=re.S)
    lines = [line for line in text.splitlines() if not re.match(r"(\+\+\+ |--- |@@ |diff --git )", line)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def parse_results(output):
    """{test id: PASSED | FAILED | ERROR} from a test run's output, in pytest's -rA summary form."""
    return {m.group(2): m.group(1) for m in RESULT.finditer(output)}


def run_tests(checkout, suite, files):
    """The suite's test command on `files` in `checkout`, in the suite's image when it names one. {} on a timeout."""
    cmd = (suite.get("test_cmd") or DEFAULT_CMD).replace("{files}", shlex.join(files))
    argv = ["bash", "-c", cmd]
    if suite.get("image"):
        argv = ["docker", "run", "--rm", "--network", "none", "-v", f"{Path(checkout).resolve()}:/w", "-w", "/w",
                suite["image"], "bash", "-c", cmd]
    try:
        r = subprocess.run(argv, cwd=checkout, capture_output=True, text=True,
                           timeout=suite.get("test_timeout_seconds", 1800))
    except subprocess.TimeoutExpired:
        return {}
    return parse_results(r.stdout + "\n" + r.stderr)


def checkout(repo, rev, dest):
    """A working copy of `repo` at `rev` in `dest`, sharing its objects."""
    git("clone", "-q", "--shared", "--no-checkout", str(repo), str(dest))
    git("checkout", "-q", "--detach", rev, cwd=dest)


def put_hidden_tests(dest, base, test_patch):
    """The patch's test files as they were at base, then the patch on top. False when it does not apply."""
    for f in patch_files(test_patch):
        if git_ok("cat-file", "-e", f"{base}:{f}", cwd=dest):
            git("checkout", "-q", base, "--", f, cwd=dest)
        else:
            (Path(dest) / f).unlink(missing_ok=True)
    patch = Path(dest) / ".bench-test.patch"
    patch.write_text(test_patch, encoding="utf-8", newline="\n")
    ok = git_ok("apply", "--whitespace=nowarn", patch.name, cwd=dest)
    patch.unlink()
    return ok


def split_change(mirror, base, fix, globs):
    """The test half of the change base..fix as a patch. Drop when the change is not both tests and code."""
    names = git("diff", "--name-only", base, fix, cwd=mirror).splitlines()
    tests = [n for n in names if is_test(n, globs)]
    if not tests or len(tests) == len(names):
        raise Drop("needs both test and non-test changes")
    return git("diff", "--no-color", base, fix, "--", *tests, cwd=mirror)


def validate(mirror, suite, base, fix, test_patch, work):
    """(FAIL_TO_PASS, PASS_TO_PASS) for the change, or Drop with the reason."""
    # ponytail: only the test files the change touched run, so PASS_TO_PASS is narrow; widen it to the whole
    # suite if bench runs miss regressions outside those files.
    files = patch_files(test_patch)
    before, after = Path(work) / "before", Path(work) / "after"
    checkout(mirror, base, before)
    if not put_hidden_tests(before, base, test_patch):
        raise Drop("test_patch does not apply at base")
    was = run_tests(before, suite, files)
    checkout(mirror, fix, after)
    now = run_tests(after, suite, files)
    if not was or not now:
        raise Drop("tests did not run")
    if any(r != "PASSED" for r in now.values()):
        raise Drop("tests fail after the change")
    f2p = sorted(t for t in now if was.get(t) != "PASSED")
    if not f2p:
        raise Drop("no test fails before the change")
    return f2p, sorted(t for t in now if was.get(t) == "PASSED")


def brief(source, pr):
    """The linked issue's title and body when the PR closes one, else the PR's; code removed."""
    refs = pr.get("closingIssuesReferences") or []
    item = gh_json("issue", "view", str(refs[0]["number"]), "-R", source, "--json", "title,body") if refs else pr
    return f"{item['title']}\n\n{clean_brief(item.get('body'))}".strip()


def import_suite(project, source, name, limit=20, clone_from=None, test_cmd=None, image=None):
    """bench/<name>/tasks.jsonl, dropped.jsonl and suite.json from `source`'s merged PRs. Returns (kept, dropped)."""
    if not NAME.fullmatch(name):
        raise BenchError(f"bad suite name {name!r}")
    root = bench_dir(project)
    folder = root / name
    old = folder / "suite.json"
    if old.exists() and json.loads(old.read_text(encoding="utf-8")).get("frozen"):
        raise BenchError(f"suite {name} is frozen: import a new suite version instead")
    root.mkdir(parents=True, exist_ok=True)
    mirror = root / "mirror.git"
    if mirror.exists():
        git("remote", "update", "--prune", cwd=mirror)
    elif clone_from:
        git("clone", "-q", "--mirror", clone_from, str(mirror))
    elif subprocess.run([*GH, "repo", "clone", source, str(mirror), "--", "-q", "--mirror"]).returncode:
        raise BenchError(f"could not clone {source}")
    suite = {"suite": name, "source": source, "test_globs": TEST_GLOBS, "test_cmd": test_cmd or DEFAULT_CMD,
             "image": image, "smoke": [], "frozen": False}
    prs = gh_json("pr", "list", "-R", source, "--state", "merged", "--limit", str(limit * 5),
                  "--json", "number,title,body,mergeCommit,closingIssuesReferences")
    kept, dropped = [], []
    with tempfile.TemporaryDirectory(prefix="bench-import-", ignore_cleanup_errors=True) as tmp:
        for pr in prs:
            if len(kept) >= limit:
                break
            try:
                fix = (pr.get("mergeCommit") or {}).get("oid")
                if not fix:
                    raise Drop("no merge commit")
                base = git("rev-parse", f"{fix}^1", cwd=mirror).strip()
                test_patch = split_change(mirror, base, fix, suite["test_globs"])
                f2p, p2p = validate(mirror, suite, base, fix, test_patch, Path(tmp) / str(pr["number"]))
                text = brief(source, pr)
            except BenchError as e:
                dropped.append({"source_pr": pr["number"], "reason": str(e)})
                continue
            kept.append({"instance_id": f"{name}-{len(kept) + 1}", "repo": str(mirror), "base_commit": base,
                         "problem_statement": text, "test_patch": test_patch, "FAIL_TO_PASS": f2p,
                         "PASS_TO_PASS": p2p, "source_pr": pr["number"], "fix_sha": fix})
    folder.mkdir(exist_ok=True)
    write_rows(folder / "tasks.jsonl", kept)
    write_rows(folder / "dropped.jsonl", dropped)
    (folder / "suite.json").write_text(json.dumps(suite, indent=2) + "\n", encoding="utf-8")
    return kept, dropped


def load_suite(project, name):
    """(suite.json, tasks) for a suite."""
    if not NAME.fullmatch(name):
        raise BenchError(f"bad suite name {name!r}")
    folder = bench_dir(project) / name
    try:
        meta = json.loads((folder / "suite.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BenchError(f"suite {name}: {e}")
    return meta, read_rows(folder / "tasks.jsonl")


def options(args, names, flags=()):
    """{name: value} for `--name value` pairs and bare flags; BenchError on anything else."""
    out, i = {}, 0
    while i < len(args):
        if args[i] in flags:
            out[args[i]] = True
            i += 1
        elif args[i] in names and i + 1 < len(args):
            out[args[i]] = args[i + 1]
            i += 2
        else:
            raise BenchError(f"unexpected argument {args[i]!r}\n{USAGE}")
    return out


def main(argv):
    try:
        if argv[:1] == ["import"] and len(argv) >= 2:
            o = options(argv[2:], {"--from", "--suite", "--limit", "--clone-from", "--test-cmd", "--image"})
            if "--from" not in o or "--suite" not in o:
                raise BenchError(f"import needs --from and --suite\n{USAGE}")
            kept, dropped = import_suite(argv[1], o["--from"], o["--suite"], int(o.get("--limit", 20)),
                                         o.get("--clone-from"), o.get("--test-cmd"), o.get("--image"))
            print(f"kept {len(kept)}, dropped {len(dropped)}. Read {bench_dir(argv[1]) / o['--suite'] / 'tasks.jsonl'}, "
                  "then set smoke and frozen in suite.json")
            return 0
        raise BenchError(USAGE)
    except (BenchError, ValueError) as e:
        print(f"factory: bench: {e}", file=sys.stderr)
        return 1
```

- [ ] **Step 4: Wire `bench` into `factory/bin/factory`**

In the module docstring's usage block, after the `factory kaizen ...` line, add:

```
  factory bench import|setup|run|compare <project> ...              the replay benchmark (RM-099); see factory/bin/bench.py
```

In the imports, after `import acceptance  # ...`, add:

```python
import bench  # factory/bin/bench.py: the replay benchmark (RM-099)
```

In the argv dispatch, directly before the line `    elif argv[:1] == ["kaizen"] and len(argv) >= 2 and (opts := kaizen_options(argv[2:])) is not None:`, add:

```python
    elif argv[:1] == ["bench"]:
        sys.exit(bench.main(argv[1:]))
```

- [ ] **Step 5: Run the test to see it pass**

Run: `python factory/test_bench.py`
Expected: four `ok test_...` lines, exit 0.

- [ ] **Step 6: Run the other leg**

Run: `bash scripts/test.sh others`
Expected: pass. If a docs-drift test fails on the new usage line (the factory docstring is checked against the README in some tests), add the same line where that test points and re-run.

- [ ] **Step 7: Changelog fragment and commit**

Create `changelog.d/rm099-bench-1.md`:

```markdown
### Added

- `RM-099`: `factory bench import <project> --from <owner/repo> --suite <name>` builds a replay suite from a project's merged PRs (SWE-bench task format), keeping only changes whose own tests fail before and pass after, in `$FACTORY_HOME/projects/<project>/bench/`.
```

```bash
git add factory/bin/bench.py factory/bin/factory factory/test_bench.py changelog.d/rm099-bench-1.md
git commit -m "Replay benchmark: task format and factory bench import (RM-099, slice 1)"
```

---

### Task 2: Offline `gh` stand-in

**Files:**
- Create: `factory/bin/bench_gh.py`
- Modify: `factory/test_bench.py` (append two tests before the `__main__` block)
- Create: `changelog.d/rm099-bench-2.md`

**Interfaces:**
- Consumes: nothing from Task 1.
- Produces (used by Task 3): a script run as `python bench_gh.py <gh args>` with env `BENCH_TASK` (JSON file holding `instance_id` and `problem_statement`), `BENCH_GH_STATE` (state file, created on first call) and optional `BENCH_ORIGIN` (bare origin, for `headRefOid`). The state JSON has keys `issues`, `prs` (each with `number, url, head, title, body, isDraft, state, labels, comments`), `labels`, `unsupported` (list of the error lines it printed). Unsupported calls exit 2 with `bench_gh: unsupported call: <args>` on stderr.

- [ ] **Step 1: Write the failing tests**

Append to `factory/test_bench.py`, above `if __name__ == "__main__":`:

```python
def gh(*args):
    env = {**os.environ, "BENCH_TASK": str(TMP / "gh-task.json"), "BENCH_GH_STATE": str(TMP / "gh-state.json"),
           "BENCH_ORIGIN": str(TMP / "gh-origin.git")}
    return subprocess.run([sys.executable, str(BIN / "bench_gh.py"), *args], capture_output=True, text=True, env=env)


def test_offline_gh_serves_the_task_and_records_writes():
    (TMP / "gh-task.json").write_text(json.dumps({"instance_id": "demo-v1-9",
                                                  "problem_statement": "Add feature.txt\n\nWe need it."}))
    subprocess.run(GIT + ["init", "-q", "--bare", "-b", "main", str(TMP / "gh-origin.git")], check=True)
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
```

- [ ] **Step 2: Run to see them fail**

Run: `python factory/test_bench.py`
Expected: the Task 1 tests pass, then `test_offline_gh_serves_the_task_and_records_writes` fails (`bench_gh.py` does not exist: non-zero return code).

- [ ] **Step 3: Write `factory/bin/bench_gh.py`**

```python
"""Offline gh for replay benchmark runs (RM-099): answers the engine's issue and PR calls from one task, records
writes in a state file, and fails loudly on any call it does not know. No token, no network.

Usage: python bench_gh.py <gh arguments>   (the engine runs it through FACTORY_GH)
Env: BENCH_TASK (JSON with instance_id and problem_statement), BENCH_GH_STATE (this task's state file, made on
first use), BENCH_ORIGIN (optional: the bare origin, for PR head SHAs).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote

REPO = {"html_url": "https://bench.invalid/repo", "delete_branch_on_merge": True,
        "allow_merge_commit": True, "allow_squash_merge": True, "allow_rebase_merge": True}
AT = "2026-01-01T00:00:00Z"


def hold(lock_path):
    """An exclusive lock on lock_path, freed when the process exits: the engine may call gh from two processes."""
    held = open(lock_path, "w")
    if os.name == "nt":
        import msvcrt
        while True:
            try:
                msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
                return held
            except OSError:
                time.sleep(0.05)
    import fcntl
    fcntl.flock(held, fcntl.LOCK_EX)
    return held


def fresh(task):
    title, _, body = task["problem_statement"].partition("\n")
    return {"issues": [{"number": 1, "title": title.strip() or task["instance_id"], "body": body.strip(),
                        "labels": ["factory"], "state": "OPEN", "comments": []}],
            "prs": [], "labels": [{"name": "factory"}], "unsupported": []}


def head_sha(branch):
    origin = os.environ.get("BENCH_ORIGIN")
    if not origin or not branch:
        return ""
    r = subprocess.run(["git", "--git-dir", origin, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                       capture_output=True, text=True)
    return r.stdout.strip()


def answer(s, a):
    """(output, exit code) for one gh call; s, the state, is changed in place."""
    def opt(name):
        return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else None

    def issue():
        return next(i for i in s["issues"] if i["number"] == int(a[2]))

    def pr():
        return next(p for p in s["prs"] if p["number"] == int(a[2]))

    path = a[1] if a[:1] == ["api"] and len(a) > 1 else ""
    if a[:2] == ["api", "user"]:
        return "bench", 0
    if path == "repos/{owner}/{repo}" and "PATCH" not in a:
        return json.dumps(REPO), 0
    if "/labels/" in path:
        name = unquote(path.rsplit("/", 1)[1])
        return (json.dumps({"name": name}), 0) if any(x["name"] == name for x in s["labels"]) else ("gh: Not Found (HTTP 404)", 1)
    if path.endswith("/comments") or "/dependencies/blocked_by" in " ".join(a):
        return "[]", 0
    if path.endswith("/check-runs?per_page=100"):
        return json.dumps({"total_count": 0, "check_runs": []}), 0
    if path.endswith("/status"):
        return json.dumps({"state": "pending", "statuses": []}), 0
    if a[:2] == ["label", "list"]:
        return json.dumps([x for x in s["labels"] if (opt("--search") or "") in x["name"]]), 0
    if a[:2] == ["label", "create"]:
        s["labels"].append({"name": a[2]})
        return "", 0
    if a[:2] == ["issue", "list"]:
        want = opt("--label")
        return json.dumps([{"number": i["number"], "title": i["title"]} for i in s["issues"]
                           if i["state"] == "OPEN" and (want is None or want in i["labels"])]), 0
    if a[:2] == ["issue", "view"]:
        i = issue()
        return json.dumps({"number": i["number"], "title": i["title"], "body": i["body"], "state": i["state"],
                           "author": {"login": "bench"}, "labels": [{"name": x} for x in i["labels"]],
                           "url": "https://bench.invalid/issues/%d" % i["number"],
                           "comments": [{"author": {"login": "bench"}, "body": c, "createdAt": AT} for c in i["comments"]]}), 0
    if a[:2] == ["issue", "edit"]:
        i = issue()
        add = set(filter(None, (opt("--add-label") or "").split(",")))
        drop = set(filter(None, (opt("--remove-label") or "").split(",")))
        i["labels"] = sorted((set(i["labels"]) | add) - drop)
        return "", 0
    if a[:2] == ["issue", "comment"]:
        issue()["comments"].append(opt("--body") or "")
        return "", 0
    if a[:2] == ["issue", "create"]:
        n = len(s["issues"]) + 1
        s["issues"].append({"number": n, "title": opt("--title") or "", "body": opt("--body") or "", "labels": [],
                            "state": "OPEN", "comments": []})
        return "https://bench.invalid/issues/%d" % n, 0
    if a[:2] == ["pr", "list"]:
        state = (opt("--state") or "open").upper()
        return json.dumps([{"number": p["number"], "url": p["url"], "headRefName": p["head"], "isDraft": p["isDraft"],
                            "isCrossRepository": False, "labels": [{"name": x} for x in p["labels"]],
                            "author": {"login": "bench"}, "headRefOid": head_sha(p["head"]), "title": p["title"],
                            "state": p["state"], "updatedAt": AT}
                           for p in s["prs"] if opt("--head") in {None, p["head"]} and state in {"ALL", p["state"]}]), 0
    if a[:2] == ["pr", "create"]:
        n = 100 + len(s["prs"])
        s["prs"].append({"number": n, "url": "https://bench.invalid/pull/%d" % n, "head": opt("--head"),
                         "title": opt("--title") or "", "body": opt("--body") or "", "isDraft": "--draft" in a,
                         "state": "OPEN", "labels": [], "comments": []})
        return s["prs"][-1]["url"], 0
    if a[:2] == ["pr", "view"]:
        p = pr()
        return json.dumps({"isDraft": p["isDraft"], "state": p["state"], "comments": p["comments"], "reviews": [],
                           "baseRefName": "main", "mergeable": "MERGEABLE", "headRefOid": head_sha(p["head"])}), 0
    if a[:2] == ["pr", "edit"]:
        p = pr()
        if opt("--add-label"):
            p["labels"] = sorted(set(p["labels"]) | {opt("--add-label")})
        return "", 0
    if a[:2] == ["pr", "ready"]:
        pr()["isDraft"] = False
        return "", 0
    if a[:2] == ["pr", "comment"]:
        pr()["comments"].append({"author": {"login": "bench"}, "body": opt("--body") or "", "createdAt": AT})
        return "", 0
    if a[:2] == ["pr", "checks"]:
        return "[]", 0  # ponytail: a bench run has no CI; the gate is the check
    return "bench_gh: unsupported call: %s" % " ".join(a), 2


def main(a):
    if not os.environ.get("BENCH_TASK") or not os.environ.get("BENCH_GH_STATE"):
        sys.exit("bench_gh: BENCH_TASK and BENCH_GH_STATE must be set")
    path = Path(os.environ["BENCH_GH_STATE"])
    held = hold(path.with_name(path.name + ".lock"))
    s = json.loads(path.read_text(encoding="utf-8")) if path.exists() else \
        fresh(json.loads(Path(os.environ["BENCH_TASK"]).read_text(encoding="utf-8")))
    try:
        out, code = answer(s, a)
    except (StopIteration, ValueError, IndexError):
        out, code = "bench_gh: no such issue or PR: %s" % " ".join(a), 1
    if code == 2:
        s["unsupported"].append(out)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    held.close()
    print(out, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
```

- [ ] **Step 4: Run to see them pass**

Run: `python factory/test_bench.py`
Expected: six `ok test_...` lines.

- [ ] **Step 5: Changelog fragment and commit**

Create `changelog.d/rm099-bench-2.md`:

```markdown
### Added

- `RM-099`: `factory/bin/bench_gh.py`, an offline `gh` for bench runs: it serves one task's brief as issue 1, records PRs, labels and comments in a state file, holds no token, and exits 2 with `bench_gh: unsupported call: ...` on any call it does not know.
```

```bash
git add factory/bin/bench_gh.py factory/test_bench.py changelog.d/rm099-bench-2.md
git commit -m "Replay benchmark: offline gh stand-in (RM-099, slice 2)"
```

---

### Task 3: `factory bench setup` and `factory bench run`

**Files:**
- Modify: `factory/bin/bench.py` (new imports, functions, `main` branches, `USAGE`)
- Modify: `factory/test_bench.py` (append three tests before `__main__`)
- Modify: `docs/operator-guide.md` (new `## Replay benchmark` section after `## Running jobs`)
- Create: `changelog.d/rm099-bench-3.md`

**Interfaces:**
- Consumes: Task 1's helpers; Task 2's `bench_gh.py` and its state keys `prs[-1]["head"]` and `unsupported`.
- Produces (used by Tasks 4, 5): `bench.setup_project(project, name)`, `bench.run_suite(project, name, only=None, smoke=False, draft=False, resume=None, out=print) -> Path` (the run folder), `bench.now() -> str`, `bench.config_path(project) -> Path`. Run folder files: `run.json` (`suite, smoke, draft, engine_build, started`), `results.jsonl` (rows below), `<instance_id>/` (`brief.json`, `gh.json`, `jobs/`, `branch.bundle`, `score/`).
- Results row keys: `instance_id, day, status, outcome, reason, wall_min, stage_min, gate_min, rounds, cost_usd, cost_status, f2p, p2p, engine_build, models`. `status` is `resolved | unresolved | error`; `outcome` is `pr-ready | needs-human | rejected | failed | None`.

- [ ] **Step 1: Write the failing tests**

Add `import ast` to the imports of `factory/test_bench.py`, and append above `if __name__ == "__main__":`:

```python
def fake_claude():
    """test_run.py's claude stand-in, read from its source as `factory test-drive` does: its builder writes feature.txt."""
    tree = ast.parse((BIN.parent / "test_run.py").read_text(encoding="utf-8"))
    return next(ast.literal_eval(n.value) for n in tree.body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "FAKE_CLAUDE")


def test_setup_onboards_the_bench_project_with_the_offline_gh():
    conf = HOME / "projects" / "bench-demo"
    (conf / "checks.sh").write_text("#!/usr/bin/env bash\ntrue\n")
    suite_file = bench.bench_dir("bench-demo") / "demo-v1" / "suite.json"
    suite_file.write_text(json.dumps({**json.loads(suite_file.read_text()), "frozen": True, "smoke": ["demo-v1-2"]}))
    (TMP / "fake_claude.py").write_text(fake_claude(), encoding="utf-8")
    os.environ.update({"FACTORY_CLAUDE": shlex.join([PY, (TMP / "fake_claude.py").as_posix()]), "PYTHONUTF8": "1",
                       "QUOTA_FILE": str(TMP / "quota.json"),
                       "GIT_CONFIG_PARAMETERS": f"'commit.gpgsign=false' 'core.hooksPath={os.devnull}'"})
    bench.setup_project("bench-demo", "demo-v1")
    c = json.loads((conf / "config.json").read_text())
    assert c["unattended_merge"] is False and c["job_budget_usd"] <= 15 and c["daily_budget_usd"] <= 100, c
    assert c["repo"] == (bench.bench_dir("bench-demo") / "origin.git").as_posix(), c
    (conf / "config.json").write_text(json.dumps({**c, "stage_timeout_minutes": 2, "retry_waits_seconds": [0]}, indent=2))


def test_run_scores_each_task_and_resumes():
    run_dir = bench.run_suite("bench-demo", "demo-v1")
    rows = {r["instance_id"]: r for r in bench.read_rows(run_dir / "results.jsonl")}
    feature, other = rows["demo-v1-2"], rows["demo-v1-1"]
    assert feature["status"] == "resolved" and feature["outcome"] == "pr-ready", feature
    assert feature["f2p"] == {"passed": 1, "total": 1} and feature["rounds"] >= 1 and "gate" in feature["stage_min"], feature
    assert other["status"] == "unresolved" and other["reason"] == "hidden tests failed", other
    brief = json.loads((run_dir / "demo-v1-2" / "brief.json").read_text())
    assert sorted(brief) == ["instance_id", "problem_statement"], brief  # the hidden tests never reach the job
    assert (run_dir / "demo-v1-2" / "branch.bundle").exists() and (run_dir / "demo-v1-2" / "jobs" / "events.jsonl").exists()
    assert not (HOME / "work" / "bench-demo" / "jobs").exists()
    assert bench.run_suite("bench-demo", "demo-v1", resume=run_dir.name) == run_dir
    assert len(bench.read_rows(run_dir / "results.jsonl")) == 2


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
```

- [ ] **Step 2: Run to see them fail**

Run: `python factory/test_bench.py`
Expected: Task 1 and 2 tests pass, then `AttributeError: module 'bench' has no attribute 'setup_project'`.

- [ ] **Step 3: Add setup, reset, run and scoring to `factory/bin/bench.py`**

Add to the imports (keep them sorted):

```python
import shutil
import time
from datetime import datetime, timezone

import version  # factory/bin/version.py: the build identity (RM-108)
```

Replace `USAGE` with:

```python
USAGE = ("usage: factory bench import <project> --from <owner/repo> --suite <name> [--limit N] [--clone-from <path>] "
         "[--test-cmd <cmd>] [--image <image>]\n"
         "       factory bench setup <project> <suite>\n"
         "       factory bench run <project> <suite> [--tasks id,...] [--smoke] [--draft] [--resume <run-id>]")
TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN")
```

Update the module docstring's usage block to the three lines of `USAGE`.

Add these functions after `load_suite`:

```python
def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def config_path(project):
    return home() / "projects" / project / "config.json"


def reset_refs(origin, base):
    """Every ref of the bare origin gone except refs/bench/*, and main at base."""
    for ref in git("for-each-ref", "--format=%(refname)", cwd=origin).splitlines():
        if not ref.startswith("refs/bench/"):
            git("update-ref", "-d", ref, cwd=origin)
    git("update-ref", "refs/heads/main", base, cwd=origin)
    git("symbolic-ref", "HEAD", "refs/heads/main", cwd=origin)


def shim_env(folder, task, origin):
    """The environment for a factory process that uses the offline gh for `task`, with no GitHub token. The gh is
    given only the brief: the hidden tests stay in tasks.jsonl."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.json").write_text(json.dumps({k: task[k] for k in ("instance_id", "problem_statement")}),
                                       encoding="utf-8")
    return {**{k: v for k, v in os.environ.items() if k not in TOKENS},
            "FACTORY_GH": shlex.join([Path(sys.executable).as_posix(), (BIN / "bench_gh.py").as_posix()]),
            "BENCH_TASK": str(folder / "brief.json"), "BENCH_GH_STATE": str(folder / "gh.json"),
            "BENCH_ORIGIN": str(origin)}


def setup_project(project, name):
    """The bench project: bench/origin.git from the mirror, onboarded with the offline gh, merge off, budgets capped."""
    _, tasks = load_suite(project, name)
    if not tasks:
        raise BenchError(f"suite {name} has no tasks")
    root = bench_dir(project)
    origin = root / "origin.git"
    if not origin.exists():
        git("clone", "-q", "--bare", str(root / "mirror.git"), str(origin))
    for t in tasks:  # keeps every base commit reachable after the branch refs are deleted
        git("update-ref", f"refs/bench/{t['instance_id']}", t["base_commit"], cwd=origin)
    reset_refs(origin, tasks[0]["base_commit"])
    if subprocess.call([sys.executable, str(BIN / "factory"), "onboard", origin.as_posix(), "--name", project],
                       env=shim_env(root / "setup", tasks[0], origin), stdin=subprocess.DEVNULL):
        raise BenchError("factory onboard failed; see its output above")
    conf = json.loads(config_path(project).read_text(encoding="utf-8"))
    conf.update({"unattended_merge": False, "base_branch": "main",
                 "job_budget_usd": min(conf.get("job_budget_usd", 15), 15),
                 "daily_budget_usd": min(conf.get("daily_budget_usd", 100), 100)})
    config_path(project).write_text(json.dumps(conf, indent=2) + "\n", encoding="utf-8")


def reset_project(project, task, folder):
    """origin.git's main at the task's base, no job folders, and the engine's clone on the new main."""
    work = home() / "work" / project
    reset_refs(bench_dir(project) / "origin.git", task["base_commit"])
    if (work / "jobs").exists():  # left by an interrupted task: kept with this one
        shutil.move(str(work / "jobs"), str(folder / "stale-jobs"))
    repo = work / "repo"
    for line in git("worktree", "list", "--porcelain", cwd=repo).splitlines()[1:]:
        if line.startswith("worktree "):  # the last task's job worktrees; its PR branch is in its branch.bundle
            git("worktree", "remove", "--force", line[len("worktree "):], cwd=repo)
    git("worktree", "prune", cwd=repo)
    git("fetch", "-q", "--prune", "origin", cwd=repo)
    git("checkout", "-q", "-B", "main", "origin/main", cwd=repo)
    git("reset", "-q", "--hard", "origin/main", cwd=repo)
    git("clean", "-qfdx", cwd=repo)
    for branch in git("for-each-ref", "--format=%(refname:short)", "refs/heads/", cwd=repo).split():
        if branch != "main":  # the last task's job branch; its work is in that task's branch.bundle
            git("branch", "-q", "-D", branch, cwd=repo)


def stages(events):
    return [e for e in events if "type" not in e and "approval" not in e and e.get("to")]


def outcome(events):
    seen = [e["to"] for e in stages(events)]
    if "approve" in seen:
        return "pr-ready"
    return {"needs-human": "needs-human", "needs-info": "needs-human",
            "rejected": "rejected"}.get(seen[-1] if seen else None, "failed")


def stage_minutes(events):
    """Minutes in each stage, from consecutive stage rows."""
    rows, out = stages(events), {}
    for a, b in zip(rows, rows[1:]):
        spent = (datetime.strptime(b["at"], "%Y-%m-%dT%H:%M:%SZ") - datetime.strptime(a["at"], "%Y-%m-%dT%H:%M:%SZ"))
        out[a["to"]] = round(out.get(a["to"], 0) + spent.total_seconds() / 60, 1)
    return out


def blank_row(task):
    return {"instance_id": task["instance_id"], "day": now()[:10], "status": "error", "outcome": None, "reason": None,
            "wall_min": 0, "stage_min": {}, "gate_min": 0, "rounds": 0, "cost_usd": 0, "cost_status": "reported",
            "f2p": {"passed": 0, "total": len(task["FAIL_TO_PASS"])},
            "p2p": {"passed": 0, "total": len(task["PASS_TO_PASS"])},
            "engine_build": version.identity(), "models": []}


def score(suite, task, origin, branch, folder):
    """The hidden tests' results on `branch`, or None when the test patch does not apply."""
    dest = folder / "score"
    shutil.rmtree(dest, ignore_errors=True)
    checkout(origin, f"origin/{branch}", dest)
    if not put_hidden_tests(dest, task["base_commit"], task["test_patch"]):
        return None
    return run_tests(dest, suite, patch_files(task["test_patch"]))


def run_task(project, suite, task, folder):
    """One task: reset, `factory run` with the offline gh, then the hidden tests on the PR branch. Its results row."""
    row = blank_row(task)
    folder.mkdir(parents=True, exist_ok=True)
    reset_project(project, task, folder)
    origin = bench_dir(project) / "origin.git"
    started = time.monotonic()
    subprocess.call([sys.executable, str(BIN / "factory"), "run", project], env=shim_env(folder, task, origin),
                    stdin=subprocess.DEVNULL)
    row["wall_min"] = round((time.monotonic() - started) / 60, 1)
    jobs = home() / "work" / project / "jobs"
    if jobs.exists():
        shutil.move(str(jobs), str(folder / "jobs"))
    events = read_rows(folder / "jobs" / "events.jsonl")
    usage = [r for f in sorted((folder / "jobs").glob("*/usage.jsonl")) for r in read_rows(f)]
    minutes = stage_minutes(events)
    row.update(outcome=outcome(events), stage_min=minutes, gate_min=minutes.get("gate", 0),
               rounds=max([e.get("round") or 0 for e in stages(events)] or [0]),
               cost_usd=round(sum(r.get("cost_usd") or 0 for r in usage), 2),
               cost_status="estimated" if any(r.get("estimated") for r in usage) else "reported",
               models=sorted({r["model"] for r in usage if r.get("model")}))
    gh = json.loads((folder / "gh.json").read_text(encoding="utf-8")) if (folder / "gh.json").exists() else {}
    if gh.get("unsupported"):
        row["reason"] = gh["unsupported"][0]
        return row
    if any(r.get("class") == "quota" for r in usage):
        row["reason"] = "quota"
        return row
    row["status"] = "unresolved"
    branch = (gh.get("prs") or [{}])[-1].get("head")
    if not branch or not git_ok("rev-parse", "--verify", "-q", f"refs/heads/{branch}", cwd=origin):
        row["reason"] = "no_pr"
        return row
    git("bundle", "create", str(folder / "branch.bundle"), f"refs/heads/{branch}", cwd=origin)  # paid-for work is kept
    results = score(suite, task, origin, branch, folder)
    if results is None:
        row["reason"] = "test_patch_conflict"
        return row
    if not results:
        row.update(status="error", reason="environment")
        return row
    row["f2p"]["passed"] = sum(results.get(t) == "PASSED" for t in task["FAIL_TO_PASS"])
    row["p2p"]["passed"] = sum(results.get(t) == "PASSED" for t in task["PASS_TO_PASS"])
    if (row["outcome"] == "pr-ready" and row["f2p"]["passed"] == row["f2p"]["total"]
            and row["p2p"]["passed"] == row["p2p"]["total"]):
        row["status"] = "resolved"
    else:
        row["reason"] = "hidden tests failed" if row["outcome"] == "pr-ready" else row["outcome"]
    return row


def spent_today(project):
    """Today's bench spend over every run of the project: the engine sees one task's jobs at a time."""
    today = now()[:10]
    return sum(r.get("cost_usd") or 0 for f in (bench_dir(project) / "runs").glob("*/results.jsonl")
               for r in read_rows(f) if r.get("day") == today)


def daily_cap(project):
    try:
        return float(json.loads(config_path(project).read_text(encoding="utf-8")).get("daily_budget_usd", 100))
    except (OSError, ValueError, TypeError):
        return 0.0  # fails closed: without a readable budget no task starts


def run_suite(project, name, only=None, smoke=False, draft=False, resume=None, out=print):
    """Run a suite's tasks one at a time, appending a results row after each. Returns the run folder."""
    meta, tasks = load_suite(project, name)
    if not meta.get("frozen") and not draft:
        raise BenchError(f"suite {name} is not frozen: read its tasks and set frozen, or pass --draft")
    pick = set(meta.get("smoke") or []) if smoke else set(only or [])
    if smoke and not pick:
        raise BenchError(f"suite {name} has no smoke list")
    if resume and not NAME.fullmatch(resume):
        raise BenchError(f"bad run id {resume!r}")
    run_id = resume or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + ("-smoke" if smoke else "")
    run_dir = bench_dir(project) / "runs" / run_id
    if resume and not (run_dir / "run.json").exists():
        raise BenchError(f"no run {resume}")
    run_dir.mkdir(parents=True, exist_ok=True)
    head = run_dir / "run.json"
    if not head.exists():
        head.write_text(json.dumps({"suite": name, "smoke": smoke, "draft": not meta.get("frozen"),
                                    "engine_build": version.identity(), "started": now()}) + "\n", encoding="utf-8")
    elif json.loads(head.read_text(encoding="utf-8"))["suite"] != name:
        raise BenchError(f"run {run_id} belongs to another suite")
    done = {r["instance_id"] for r in read_rows(run_dir / "results.jsonl")}
    for task in tasks:
        if (pick and task["instance_id"] not in pick) or task["instance_id"] in done:
            continue
        # ponytail: checked between tasks, so the last task can overshoot the cap by up to one job budget
        if spent_today(project) >= daily_cap(project):
            out(f"bench: daily budget reached; stopping. Continue with: factory bench run {project} {name} --resume {run_id}")
            break
        try:
            row = run_task(project, meta, task, run_dir / task["instance_id"])
        except (BenchError, OSError) as e:
            row = {**blank_row(task), "reason": f"setup: {e}"}
        with (run_dir / "results.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row) + "\n")
        out(f"bench: {task['instance_id']} {row['status']} {row.get('reason') or ''}".rstrip())
    return run_dir
```

Add these branches in `main`, before `raise BenchError(USAGE)`:

```python
        if argv[:1] == ["setup"] and len(argv) == 3:
            setup_project(argv[1], argv[2])
            print(f"bench project {argv[1]} is set up from suite {argv[2]}")
            return 0
        if argv[:1] == ["run"] and len(argv) >= 3:
            o = options(argv[3:], {"--tasks", "--resume"}, {"--smoke", "--draft"})
            run_dir = run_suite(argv[1], argv[2], o["--tasks"].split(",") if "--tasks" in o else None,
                                bool(o.get("--smoke")), bool(o.get("--draft")), o.get("--resume"))
            print(f"bench: results in {run_dir / 'results.jsonl'}")
            return 0
```

- [ ] **Step 4: Run the tests**

Run: `python factory/test_bench.py`
Expected: nine `ok test_...` lines.

If `test_run_scores_each_task_and_resumes` fails with a row whose `reason` starts `bench_gh: unsupported call:`, the engine made a `gh` call the stand-in does not know. Find the same call in `FAKE_GH` in `factory/test_run.py`, add a branch for it to `answer()` in `factory/bin/bench_gh.py` (a read answers from the state; a write changes the state and returns `""`), add a line for it to `test_offline_gh_serves_the_task_and_records_writes`, and run again. Never answer an unknown call with success by default.

- [ ] **Step 5: Operator guide**

In `docs/operator-guide.md`, after the `## Running jobs` section, add:

```markdown
## Replay benchmark

`factory bench` (RM-099) replays a project's merged changes through the factory, offline, and scores each run. Everything lives in `$FACTORY_HOME/projects/<bench project>/bench/`, never in this repo.

1. Put the bench project's `checks.sh` (and `setup.sh`, if the project needs one) in `$FACTORY_HOME/projects/<bench project>/`.
2. `factory bench import <bench project> --from <owner/repo> --suite <name>-v1` reads the source repo once and writes `tasks.jsonl` and `dropped.jsonl`.
3. Read every brief in `tasks.jsonl`. In `suite.json`, list three cheap tasks under `smoke` and set `frozen` to `true`. A frozen suite is never edited: a change is a new suite version.
4. `factory bench setup <bench project> <suite>` creates the project's local origin and onboards it with the offline `gh`.
5. `factory bench run <bench project> <suite>` runs every task; `--smoke` runs the smoke list; `--resume <run-id>` continues a stopped run. Results are in `bench/runs/<run-id>/results.jsonl`.

Use the docker runner for a bench project: in local mode a stage agent runs on this machine, where `tasks.jsonl` holds the hidden tests. Bench runs never push to GitHub and hold no GitHub token.
```

- [ ] **Step 6: Run the other leg, then commit**

Run: `bash scripts/test.sh others`
Expected: pass.

Create `changelog.d/rm099-bench-3.md`:

```markdown
### Added

- `RM-099`: `factory bench setup` onboards a bench project from its suite with the offline `gh` (merge off, budgets capped at $15 a job and $100 a day), and `factory bench run` replays each task through `factory run`, scores the hidden tests on the PR branch, appends one row per task to `results.jsonl`, keeps each job branch as a bundle, stops at the daily cap, and continues with `--resume`.
```

```bash
git add factory/bin/bench.py factory/test_bench.py docs/operator-guide.md changelog.d/rm099-bench-3.md
git commit -m "Replay benchmark: factory bench setup and run (RM-099, slice 3)"
```

---

### Task 4: Scorecard (`summary.md`) and `factory bench compare`

**Files:**
- Modify: `factory/bin/bench.py`
- Modify: `factory/test_bench.py` (append two tests before `__main__`)
- Create: `changelog.d/rm099-bench-4.md`

**Interfaces:**
- Consumes: results rows from Task 3; `bench.read_rows`, `bench.bench_dir`.
- Produces (used by Task 5): `bench.summary(rows) -> dict` (keys `tasks, errors, resolved, resolve_rate, median_wall_min, p90_wall_min, median_gate_min, mean_rounds, cost_per_resolved, escalation_rate, comparable`), `bench.verdict(rows_a, rows_b, smoke=False) -> "better" | "worse" | "no clear change"`, `bench.write_summary(run_dir)`, `bench.compare_runs(project, a, b) -> str` (the printed text).

- [ ] **Step 1: Write the failing tests**

Append above `if __name__ == "__main__":`:

```python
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
```

- [ ] **Step 2: Run to see them fail**

Run: `python factory/test_bench.py`
Expected: earlier tests pass, then `AttributeError: module 'bench' has no attribute 'summary'`.

- [ ] **Step 3: Add the scorecard and compare to `factory/bin/bench.py`**

Add `import math` and `import statistics` to the imports. Add to `USAGE` a fourth line:

```python
         "\n       factory bench compare <project> <run-a> <run-b>"
```

(and the same line to the module docstring). Add after `run_suite`:

```python
def cost_per_resolved(rows):
    resolved = sum(r["status"] == "resolved" for r in rows)
    return round(sum(r.get("cost_usd") or 0 for r in rows) / resolved, 2) if resolved else None


def summary(rows):
    """The scorecard numbers for a run's rows. Errors measure the bench setup, so they stay out of the rates."""
    scored = [r for r in rows if r["status"] != "error"]
    walls = sorted(r["wall_min"] for r in scored)
    share = (lambda n: round(n / len(scored), 3)) if scored else (lambda n: None)
    return {"tasks": len(rows), "errors": len(rows) - len(scored),
            "resolved": sum(r["status"] == "resolved" for r in scored),
            "resolve_rate": share(sum(r["status"] == "resolved" for r in scored)),
            "median_wall_min": statistics.median(walls) if walls else None,
            "p90_wall_min": walls[math.ceil(0.9 * len(walls)) - 1] if walls else None,
            "median_gate_min": statistics.median(r["gate_min"] for r in scored) if scored else None,
            "mean_rounds": round(statistics.mean(r["rounds"] for r in scored), 2) if scored else None,
            "cost_per_resolved": cost_per_resolved(rows),
            "escalation_rate": share(sum(r.get("outcome") == "needs-human" for r in scored)),
            "comparable": bool(rows) and (len(rows) - len(scored)) * 4 <= len(rows)}


def verdict(a, b, smoke=False):
    """better | worse | no clear change, for run b against run a, on the tasks both scored."""
    sa = {r["instance_id"]: r for r in a if r["status"] != "error"}
    sb = {r["instance_id"]: r for r in b if r["status"] != "error"}
    common = sorted(set(sa) & set(sb))
    if not common:
        return "no clear change"
    ra, rb = [sa[i] for i in common], [sb[i] for i in common]
    drop = sum(r["status"] == "resolved" for r in ra) - sum(r["status"] == "resolved" for r in rb)
    margin = 1 if smoke else 2

    def rise(x, y):
        return None if not x or y is None else (y - x) / x

    changes = [c for c in (rise(statistics.median(r["wall_min"] for r in ra), statistics.median(r["wall_min"] for r in rb)),
                           rise(cost_per_resolved(ra), cost_per_resolved(rb))) if c is not None]
    if drop >= margin or any(c >= 0.25 for c in changes):  # any worse sign wins: controls only tighten
        return "worse"
    if drop <= -margin or any(c <= -0.25 for c in changes):
        return "better"
    return "no clear change"


def summary_text(head, s):
    title = (f"suite {head['suite']}  build {head.get('engine_build')}  started {head.get('started')}"
             + ("  (draft)" if head.get("draft") else "") + ("" if s["comparable"] else "  RESULTS NOT COMPARABLE"))
    rows = [f"| {k} | {v} |" for k, v in s.items() if k != "comparable"]
    return "
".join([title, "", "| Metric | Value |", "|---|---|", *rows]) + "
"


def write_summary(run_dir):
    head = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    (run_dir / "summary.md").write_text(summary_text(head, summary(read_rows(run_dir / "results.jsonl"))),
                                        encoding="utf-8", newline="\n")


def compare_runs(project, a, b):
    """Both scorecards and the verdict of b against a. Refuses drafts, different suites and runs not comparable."""
    runs = bench_dir(project) / "runs"
    heads, rows = [], []
    for run_id in (a, b):
        if not NAME.fullmatch(run_id) or not (runs / run_id / "run.json").exists():
            raise BenchError(f"no run {run_id}")
        heads.append(json.loads((runs / run_id / "run.json").read_text(encoding="utf-8")))
        rows.append(read_rows(runs / run_id / "results.jsonl"))
    if heads[0]["suite"] != heads[1]["suite"]:
        raise BenchError(f"runs of different suites ({heads[0]['suite']}, {heads[1]['suite']}) are not compared")
    if any(h.get("draft") for h in heads):
        raise BenchError("a draft run is not compared")
    sums = [summary(r) for r in rows]
    if not all(s["comparable"] for s in sums):
        raise BenchError("results not comparable: more than a quarter of a run's tasks are errors")
    lines = [f"{'metric':<20}{a:>22}{b:>22}"] + [f"{k:<20}{str(sums[0][k]):>22}{str(sums[1][k]):>22}"
                                                  for k in sums[0] if k != "comparable"]
    return "\n".join(lines + [f"verdict: {verdict(rows[0], rows[1], heads[0].get('smoke') and heads[1].get('smoke'))}"])
```

At the end of `run_suite`, replace `return run_dir` with:

```python
    write_summary(run_dir)
    return run_dir
```

Add this branch in `main`, before `raise BenchError(USAGE)`:

```python
        if argv[:1] == ["compare"] and len(argv) == 4:
            print(compare_runs(argv[1], argv[2], argv[3]))
            return 0
```

- [ ] **Step 4: Run the tests**

Run: `python factory/test_bench.py`
Expected: eleven `ok test_...` lines. Check that `test_run_scores_each_task_and_resumes` left a `summary.md` in its run folder (it now does, through `run_suite`).

- [ ] **Step 5: Changelog fragment and commit**

Create `changelog.d/rm099-bench-4.md`:

```markdown
### Added

- `RM-099`: each bench run writes `summary.md` (resolve rate, errors apart, median and p90 minutes, gate minutes, rounds, cost per resolved task, escalation rate), and `factory bench compare <project> <run-a> <run-b>` prints both with a `better`, `worse` or `no clear change` verdict: worse on a drop of 2 resolved tasks (1 on smoke runs) or a 25% rise in median minutes or cost per resolved task.
```

```bash
git add factory/bin/bench.py factory/test_bench.py changelog.d/rm099-bench-4.md
git commit -m "Replay benchmark: scorecard and factory bench compare (RM-099, slice 4)"
```

---

### Task 5: Smoke run after an engine change

**Files:**
- Modify: `factory/bin/bench.py` (one function)
- Modify: `factory/bin/factory` (`loop()`, two lines)
- Modify: `factory/test_bench.py` (append one test before `__main__`)
- Modify: `docs/operator-guide.md` (two sentences in `## Replay benchmark`)
- Create: `changelog.d/rm099-bench-5.md`

**Interfaces:**
- Consumes: `bench.run_suite`, `bench.verdict`, `bench.read_rows`, `bench.bench_dir`, `version.identity`.
- Produces: `bench.smoke_after_engine_change(say)` — never raises. Project config: `"bench": {"smoke_after_engine_change": true, "suite": "<name>"}`. Marker file `bench/smoke-last.json`: `{"engine_build": str, "run": str | null}`.

- [ ] **Step 1: Write the failing test**

Append above `if __name__ == "__main__":`:

```python
def test_smoke_runs_once_per_build_and_logs_a_verdict():
    conf = HOME / "projects" / "smokey"
    (conf / "bench" / "runs" / "old").mkdir(parents=True)
    (conf / "config.json").write_text(json.dumps({"bench": {"smoke_after_engine_change": True, "suite": "s-v1"}}))
    bench.write_rows(conf / "bench" / "runs" / "old" / "results.jsonl", [row(i, "resolved") for i in range(3)])
    (conf / "bench" / "smoke-last.json").write_text(json.dumps({"engine_build": "0.1.0+old", "run": "old"}))
    calls = []

    def fake_run(project, name, smoke=False, out=print):
        calls.append((project, name, smoke))
        new = conf / "bench" / "runs" / "new"
        new.mkdir(exist_ok=True)
        bench.write_rows(new / "results.jsonl", [row(0, "resolved"), row(1, "unresolved"), row(2, "unresolved")])
        return new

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
```

- [ ] **Step 2: Run to see it fail**

Run: `python factory/test_bench.py`
Expected: earlier tests pass, then `AttributeError: module 'bench' has no attribute 'smoke_after_engine_change'`.

- [ ] **Step 3: Add `smoke_after_engine_change` to `factory/bin/bench.py`**

Add after `compare_runs`:

```python
def smoke_after_engine_change(say):
    """For each project whose config sets bench.smoke_after_engine_change to true: one smoke run on this build and
    its verdict against the last smoke run on an earlier build, as one line through say. Never raises and never
    stops the caller: the verdict is information, not a control."""
    build = version.identity()
    for conf in sorted((home() / "projects").glob("*/config.json")):
        project = conf.parent.name
        try:
            c = json.loads(conf.read_text(encoding="utf-8")).get("bench") or {}
            if c.get("smoke_after_engine_change") is not True or not c.get("suite"):
                continue
            marker = bench_dir(project) / "smoke-last.json"
            last = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else {}
            if last.get("engine_build") == build:
                continue
            # ponytail: claim the build before running, so a second project loop restarting at the same time skips
            # it; a crash mid-run means this build gets no smoke run
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(json.dumps({"engine_build": build, "run": last.get("run")}), encoding="utf-8")
            run_dir = run_suite(project, c["suite"], smoke=True, out=say)
            line = f"bench smoke {project}: {run_dir.name}"
            if last.get("run"):
                old = read_rows(bench_dir(project) / "runs" / last["run"] / "results.jsonl")
                line += f": {verdict(old, read_rows(run_dir / 'results.jsonl'), smoke=True)}"
            marker.write_text(json.dumps({"engine_build": build, "run": run_dir.name}), encoding="utf-8")
            say(line)
        except Exception as e:  # noqa: BLE001  live work comes first; the reason goes to the loop log
            say(f"bench smoke {project} skipped: {e}")
```

- [ ] **Step 4: Call it from `factory loop`**

In `factory/bin/factory`, in `loop()`, directly after the line
`    n = int(raw) if raw and re.fullmatch(r"[1-9][0-9]*", raw) else 1`
add:

```python
    if raw:  # this process is a restart onto a new engine (restart_loop set FACTORY_LOOP_RUN)
        bench.smoke_after_engine_change(say)
```

- [ ] **Step 5: Run the tests**

Run: `python factory/test_bench.py`
Expected: twelve `ok test_...` lines.

- [ ] **Step 6: Operator guide**

Append to the `## Replay benchmark` section of `docs/operator-guide.md`:

```markdown
To get a smoke run each time the loop restarts on a new engine, add `"bench": {"smoke_after_engine_change": true, "suite": "<suite>"}` to the bench project's `config.json`. The loop then runs the smoke list once per build and writes one line to its log with the verdict against the previous build's smoke run; it never stops live work.
```

- [ ] **Step 7: Full check, changelog, commit**

Run: `bash scripts/test.sh`
Expected: pass (this is the self-check AGENTS.md Build Rule 2 asks for before the PR leaves draft).

Create `changelog.d/rm099-bench-5.md`:

```markdown
### Added

- `RM-099`: with `bench.smoke_after_engine_change` on in a bench project's config, `factory loop` runs that suite's smoke list once after it restarts on a new engine and logs the verdict against the last smoke run; it never stops live work.
```

```bash
git add factory/bin/bench.py factory/bin/factory factory/test_bench.py docs/operator-guide.md changelog.d/rm099-bench-5.md
git commit -m "Replay benchmark: smoke run after an engine change (RM-099, slice 5)"
```

---

## After the five PRs (operator, private)

1. Put the bench project's `checks.sh` in `$FACTORY_HOME/projects/<bench project>/` (for a pytest project: install its requirements, then `python -m pytest -q`).
2. `factory bench import <bench project> --from <private owner/repo> --suite <name>-v1`, read every brief, choose the smoke three, set `frozen: true`.
3. `factory bench setup <bench project> <name>-v1`, then `factory bench run <bench project> <name>-v1` for the baseline.
4. The baseline's slowest stage is where the speed spec starts.
