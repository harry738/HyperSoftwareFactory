"""Replay benchmark (RM-099): replay a project's merged changes through the factory, offline, and score them.

Usage (through factory/bin/factory):
  factory bench import <project> --from <owner/repo> --suite <name> [--limit N] [--clone-from <path>]
                       [--test-cmd <cmd>]
  factory bench setup <project> <suite>
  factory bench run <project> <suite> [--tasks id,...] [--smoke] [--draft] [--resume <run-id>]
  factory bench compare <project> <run-a> <run-b>

Everything lives in $FACTORY_HOME/projects/<project>/bench/. Design: docs/specs/2026-12-11-replay-benchmark-design.md
"""

import contextlib
import fnmatch
import json
import math
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import archive  # factory/bin/archive.py: SECRET_ENV, the secrets a scoring run must not see
import proc  # factory/bin/proc.py: proc.bash() is Git Bash on Windows, where "bash" on PATH can be WSL
import version  # factory/bin/version.py: the build identity (RM-108)

BIN = Path(__file__).resolve().parent
GH = shlex.split(os.environ.get("FACTORY_GH", "gh"))  # tests point this at a stand-in
TEST_GLOBS = ["tests/**", "**/test_*.py", "test_*.py"]
# pytest is imported before the checkout goes on sys.path (-P), so a pytest.py or _pytest/ on the branch cannot stand in
DEFAULT_CMD = ('python -P -c "import os, sys, pytest; sys.path.insert(0, os.getcwd()); sys.exit(pytest.main())" '
               "-rA -q -p no:cacheprovider {files}")
RESULT = re.compile(r"^(PASSED|FAILED|ERROR)\s+(\S+)", re.M)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
USAGE = ("usage: factory bench import <project> --from <owner/repo> --suite <name> [--limit N] [--clone-from <path>] "
         "[--test-cmd <cmd>]\n"
         "       factory bench setup <project> <suite>\n"
         "       factory bench run <project> <suite> [--tasks id,...] [--smoke] [--draft] [--resume <run-id>]\n"
         "       factory bench compare <project> <run-a> <run-b>")
# What a host scoring run sees as its home: an empty temp folder, not the operator's (HOME, USERPROFILE always).
HOME_ENV = ("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA")
TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN")
# What a job leaves under work/<project>/ besides jobs/: docker mode's clones and the stage folders, by job id.
JOB_STATE = ("worktrees", "runs", "sessions", "holdout-sessions", "caches/jobs", "caches/gate")
# The engine's run script, which bench starts itself while it holds the project's run lock; a test can point it elsewhere.
RUN = [sys.executable, str(BIN / "run")]
# Files the code under test can use to change how the tests run or report. Scoring puts back the fix's own copies.
HARNESS = ("conftest.py", "pytest.ini", "pytest.toml", ".pytest.toml", ".pytest.ini", "tox.ini", "setup.cfg",
           "pyproject.toml", "sitecustomize.py", "usercustomize.py", "*.pth")
# Folders whose files register plugins (entry points) for whatever imports from beside them: every file in one counts.
HARNESS_DIRS = ("*.dist-info", "*.egg-info")
# docker mode: the job id scoring runs under, as the gate's checks.sh: its checkout is work/<project>/runs/<it>/gate/work
SCORE_JOB = "bench-score"
# docker mode: the first line every scoring script prints, before any code under test can run (contained)
STARTED = "bench: script started"
PIPES = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
             start_new_session=os.name != "nt")


class BenchError(Exception):
    """A bench command cannot go on; the message says why."""


class NotStarted(BenchError):
    """A task did not start: no row, and --resume runs it later."""


class BenchBusy(NotStarted):
    """Another bench run holds the project."""


class Unsafe(BenchError):
    """The branch under test made scoring impossible (a harness path that is a link or a folder, setup.sh failing
    on it): the branch's doing, so unresolved with this reason."""


class Drop(BenchError):
    """A merged change that cannot be a task; the message is the reason."""


def home():
    return Path(os.environ.get("FACTORY_HOME") or Path.home() / "factory-home")


def bench_dir(project):
    if not NAME.fullmatch(project):
        raise BenchError(f"bad project name {project!r}")
    return home() / "projects" / project / "bench"


def git(*args, cwd=None):
    """git's stdout as text. UTF-8 with surrogateescape, so a patch written back the same way keeps its bytes."""
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="surrogateescape")
    if r.returncode:
        raise BenchError(f"git {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def git_ok(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True).returncode == 0


def gh_json(*args):
    r = subprocess.run([*GH, *args], capture_output=True, encoding="utf-8", errors="replace")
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


def is_harness(path):
    """Whether a repo path is a HARNESS file, or a file in a HARNESS_DIRS folder."""
    parts = Path(path).parts
    return bool(parts) and (any(fnmatch.fnmatch(parts[-1], g) for g in HARNESS)
                            or any(fnmatch.fnmatch(d, g) for d in parts[:-1] for g in HARNESS_DIRS))


def patch_entries(patch):
    """[(path, deleted)] for a git diff made without rename detection. Without renames both sides of `diff --git a/X b/X` are the
    same path, so X is the first half; that holds for paths with spaces too."""
    # ponytail: a path git still quotes (tab, newline, double quote) is not read; such test files are rare.
    out = []
    for line in patch.splitlines():
        if line.startswith("diff --git a/"):
            rest = line[len("diff --git "):]
            n = (len(rest) - 5) // 2
            if rest[2 + n:] == " b/" + rest[2:2 + n]:
                out.append([rest[2:2 + n], False])
        elif line.startswith("deleted file mode") and out:
            out[-1][1] = True
    return [tuple(e) for e in out]


def patch_files(patch):
    """The paths a git diff made without rename detection writes or deletes."""
    return [path for path, _ in patch_entries(patch)]


def test_files(patch):
    """The test modules the patch leaves in place: what the test runner is given. Fixtures, conftest.py and deleted
    files stay out, since pytest stops on a missing or uncollectable path."""
    # ponytail: pytest's default module names only; a suite whose test files are named otherwise needs a test_cmd
    # that ignores {files} until this reads the suite's own pattern.
    return [path for path, deleted in patch_entries(patch)
            if not deleted and any(fnmatch.fnmatch(Path(path).name, g) for g in ("test_*.py", "*_test.py"))]


def clean_brief(text):
    """The brief without fenced code blocks or diff lines, so the answer is not handed over."""
    text = re.sub(r"```.*?(?:```|\Z)", "", text or "", flags=re.S)
    lines = [line for line in text.splitlines() if not re.match(r"(\+\+\+ |--- |@@ |diff --git )", line)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def parse_results(output):
    """{test id: PASSED | FAILED | ERROR} from a test run's output, in pytest's -rA summary form."""
    return {m.group(2): m.group(1) for m in RESULT.finditer(output)}


def run_tests(checkout, suite, files, project=None):
    """The suite's test command on `files` in `checkout`; {} on a timeout, which stops the run and all it started.
    With `project` (docker mode scoring) it runs in launcher job containers (in_containers). Without it, it runs on
    this host with its home folders pointed at an empty temp folder and the operator's tokens dropped; that is all
    the isolation it gets. Either way pytest loads no plugin it was not named (-p) on."""
    cmd = (suite.get("test_cmd") or DEFAULT_CMD).replace("{files}", shlex.join(files))
    timeout = suite.get("test_timeout_seconds", 1800)
    if project:
        return in_containers(checkout, cmd, project, timeout)
    env = {k: v for k, v in os.environ.items() if k not in archive.SECRET_ENV}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    with tempfile.TemporaryDirectory(prefix="bench-home-", ignore_cleanup_errors=True) as fresh:
        env.update({k: fresh for k in HOME_ENV if k in ("HOME", "USERPROFILE") or k in env})
        p = subprocess.Popen([proc.bash(), "-c", cmd], cwd=checkout, env=env, **PIPES)
        try:
            out, err = proc.communicate(p, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {}
    return parse_results(out + "\n" + err)


@contextlib.contextmanager
def as_project(project):
    """FACTORY_HOME and FACTORY_PROJECT set for proc, which reads them from the environment (`factory` sets
    FACTORY_HOME only for its children); put back after, so the calling process keeps its own."""
    was = {k: os.environ.get(k) for k in ("FACTORY_HOME", "FACTORY_PROJECT")}
    os.environ.update(FACTORY_HOME=str(home()), FACTORY_PROJECT=project)
    try:
        yield {k: v for k, v in os.environ.items() if k not in archive.SECRET_ENV}
    finally:
        for k, v in was.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def in_containers(checkout, cmd, project, timeout):
    """docker mode: the test command as the gate runs checks.sh, in a new launcher job container (checks) of the
    project's image and limits that mounts the checkout, which must be work/<project>/runs/<SCORE_JOB>/gate/work,
    the script and the trusted cache, read-only: never the factory home, the bench folder or another task's hidden
    tests."""
    values = {"FACTORY_GATE": "1", "TURBO_FORCE": "true", "NX_SKIP_NX_CACHE": "true", **gate_env(project),
              "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}  # the gate's checks values (gate's NO_CACHE), autoload off last
    with as_project(project) as env:
        ran = contained("checks", "checks", cmd.encode("utf-8"), checkout, env, values, timeout)
    return parse_results(ran[1]) if ran else {}


def gate_env(project):
    """The project's config.json gate_env, the values the gate gives its checks.sh; {} when it has none."""
    try:
        conf = json.loads((home() / "projects" / project / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    env = conf.get("gate_env") if isinstance(conf, dict) else None
    return {str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {}


def set_up(checkout, project, timeout):
    """docker mode: the project's setup.sh on the checkout, as the gate's setup-gate, before the tests. Unsafe
    (unresolved) when it fails or times out."""
    setup = home() / "projects" / project / "setup.sh"  # as proc.layout()'s, without its exit
    if not setup.is_file():
        return
    with as_project(project) as env:
        ran = contained("setup", "setup-gate", setup.read_bytes(), checkout, env, None, timeout)  # bytes, as the gate
    if not ran or ran[0]:
        raise Unsafe(f"setup.sh {'timed out' if not ran else f'failed (exit {ran[0]})'} on the branch")


def contained(role, stage, body, checkout, env, values, timeout):
    """docker mode: `body` (bytes) as a script in a launcher job container for SCORE_JOB. (exit code, output), or
    None on a timeout, which stops the container. The script prints STARTED first, before any code under test runs,
    so output without it, or with the launch client's own error, means the container never ran the script or lost
    it (a launcher refusal, docker failing to start it, no launcher): BenchError, the bench's fault, never the
    branch's, which cannot run before that line.
    ponytail: a launcher or docker stalled before the script started looks the same as a hang, so the branch takes
    it; calibrate errors when that happens on the fix."""
    with tempfile.TemporaryDirectory(prefix="bench-script-", ignore_cleanup_errors=True) as tmp:
        script = Path(tmp) / f"{stage}.sh"
        script.write_bytes(f"echo {STARTED}\n".encode() + body + b"\n")  # body: bytes, run as they are
        p = proc.run_command(role, SCORE_JOB, [proc.bash(), str(script)], checkout, env, stage=stage, values=values,
                             **PIPES)
        try:
            out, err = proc.communicate(p, timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
    if STARTED not in out.splitlines() or "factory: the launcher" in err:  # never ran, or the launcher went
        raise BenchError(f"the launcher did not run the {stage} script: {(out + err).strip()[:300]}")
    return p.returncode, out + "\n" + err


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
    patch.write_text(test_patch, encoding="utf-8", errors="surrogateescape", newline="\n")
    ok = git_ok("apply", "--whitespace=nowarn", patch.name, cwd=dest)
    patch.unlink()
    return ok


def split_change(mirror, base, fix, globs):
    """The test half of the change base..fix as a patch. Drop when the change is not both tests and code."""
    # Unquoted, NUL-separated and without renames: a non-ASCII test path matches the globs, and a renamed test's
    # old path is listed too, so its deletion lands in the patch.
    names = [n for n in git("-c", "core.quotePath=false", "diff", "--name-only", "-z", "--no-renames", "--no-ext-diff",
                            base, fix, cwd=mirror).split("\0") if n]
    tests = [n for n in names if is_test(n, globs)]
    if not tests or len(tests) == len(names):
        raise Drop("needs both test and non-test changes")
    if any(is_harness(n) for n in names if n not in tests):  # scoring restores the fix's copies: part of the answer
        raise Drop("fix changes test harness")
    # One fixed format whatever the user's git config says: binary hunks, no external diff or textconv, a/ b/
    # prefixes, unquoted paths, no renames (so patch_entries can read each path).
    return git("-c", "core.quotePath=false", "diff", "--binary", "--no-ext-diff", "--no-textconv", "--no-color",
               "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", base, fix, "--", *tests, cwd=mirror)


def validate(mirror, suite, base, fix, test_patch, work):
    """(FAIL_TO_PASS, PASS_TO_PASS) for the change, or Drop with the reason."""
    # ponytail: only the test files the change touched run, so PASS_TO_PASS is narrow; widen it to the whole
    # suite if bench runs miss regressions outside those files.
    files = test_files(test_patch)
    if not files:
        raise Drop("no test module to run")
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
    """(title, title and body with code removed) of the linked issue when the PR closes one, else of the PR."""
    refs = pr.get("closingIssuesReferences") or []
    item = gh_json("issue", "view", str(refs[0]["number"]), "-R", source, "--json", "title,body") if refs else pr
    return item["title"], f"{item['title']}\n\n{clean_brief(item.get('body'))}".strip()


def import_suite(project, source, name, limit=20, clone_from=None, test_cmd=None):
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
             "smoke": [], "frozen": False}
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
                title, text = brief(source, pr)
            except BenchError as e:
                dropped.append({"source_pr": pr["number"], "reason": str(e)})
                continue
            kept.append({"instance_id": f"{name}-{len(kept) + 1}", "repo": str(mirror), "base_commit": base,
                         "problem_statement": text, "test_patch": test_patch, "FAIL_TO_PASS": f2p,
                         "PASS_TO_PASS": p2p, "source_pr": pr["number"], "fix_sha": fix,
                         "title": title, "tags": []})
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


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def config_path(project):
    return home() / "projects" / project / "config.json"


def remove(path):
    """A folder gone, git's read-only objects included; BenchError when it is still there."""
    proc.remove_tree(path)
    if Path(path).exists():
        raise BenchError(f"could not remove {path}")


def fresh_origin(project, task):
    """bench/origin.git made anew with only main, at the task's base. A fetch sends only the objects reachable from
    base, so no later commit (no task's fix, no hidden test) is in it. The pin refs/bench/<id> stays in the mirror,
    which the job never sees, so gc there keeps the base."""
    root = bench_dir(project)
    origin, mirror, pin = root / "origin.git", root / "mirror.git", f"refs/bench/{task['instance_id']}"
    git("update-ref", pin, task["base_commit"], cwd=mirror)
    remove(origin)
    git("init", "-q", "--bare", str(origin))
    git("fetch", "-q", "--no-tags", mirror.as_posix(), f"{pin}:refs/heads/main", cwd=origin)
    git("symbolic-ref", "HEAD", "refs/heads/main", cwd=origin)
    return origin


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
    """The bench project: bench/origin.git from the mirror, onboarded with the offline gh, merge off, budgets capped.
    Holds the project's bench lock: it resets the same origin a bench run uses."""
    with bench_lock(project):
        _setup_project(project, name)


def _setup_project(project, name):
    _, tasks = load_suite(project, name)
    if not tasks:
        raise BenchError(f"suite {name} has no tasks")
    root = bench_dir(project)
    for t in tasks:  # keeps every base commit in the mirror, whatever its branches do
        git("update-ref", f"refs/bench/{t['instance_id']}", t["base_commit"], cwd=root / "mirror.git")
    origin = fresh_origin(project, tasks[0])  # each task makes it anew; onboard needs one now
    (root / "setup" / "gh.json").unlink(missing_ok=True)  # the offline gh starts from the task, not a rerun's state
    if subprocess.call([sys.executable, str(BIN / "factory"), "onboard", origin.as_posix(), "--name", project],
                       env=shim_env(root / "setup", tasks[0], origin), stdin=subprocess.DEVNULL):
        raise BenchError("factory onboard failed; see its output above")
    conf = json.loads(config_path(project).read_text(encoding="utf-8"))
    conf.update({"unattended_merge": False, "base_branch": "main",
                 "job_budget_usd": min(conf.get("job_budget_usd", 15), 15),
                 "daily_budget_usd": min(conf.get("daily_budget_usd", 100), 100)})
    config_path(project).write_text(json.dumps(conf, indent=2) + "\n", encoding="utf-8")


def keep_branches(repo, bundle, exclude):
    """Every branch of `repo` but main, past `exclude` (rev-list args), in `bundle`; nothing when there is none."""
    heads = [h for h in git("for-each-ref", "--format=%(refname)", "refs/heads/", cwd=repo).split()
             if h != "refs/heads/main"]
    if not heads:
        return
    Path(bundle).parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["git", "bundle", "create", str(bundle), *heads, "--not", *exclude], cwd=repo,
                       capture_output=True, encoding="utf-8", errors="replace")
    if r.returncode and "empty bundle" not in r.stderr:
        raise BenchError(f"git bundle: {r.stderr.strip()[:300]}")


def is_repo(path, bare=False):
    """Whether `path` is itself a git repository (bare: a bare one), not a folder inside some other repository."""
    path = Path(path)
    return (path / "HEAD").is_file() and (path / "objects").is_dir() if bare else (path / ".git").exists()


def move_job_state(project, dest):
    """work/<project>/jobs and the job folders in JOB_STATE moved into `dest`, so the next job starts clean."""
    work = home() / "work" / project
    for name in ("jobs", *JOB_STATE):
        if (work / name).exists():
            Path(dest).mkdir(parents=True, exist_ok=True)
            shutil.move(str(work / name), str(Path(dest) / name.replace("/", "-")))


def reset_project(project, task, folder):
    """origin.git made anew at the task's base, no job folders, and the engine's clone made anew from it, so neither
    holds an object from after the base: job clones copy the engine clone's objects and local-mode worktrees share
    them. What an interrupted or failed task left (unbundled branches, job folders) is kept in <folder>/stale/.
    The caller holds the engine's run lock."""
    work, origin = home() / "work" / project, bench_dir(project) / "origin.git"
    repo, stale = work / "repo", folder / "stale"
    if is_repo(origin, bare=True):  # a missing or broken one is made anew below
        keep_branches(origin, stale / "origin.bundle", ["refs/heads/main"])
    if is_repo(repo):
        keep_branches(repo, stale / "clone.bundle", ["--remotes"])
        for line in git("worktree", "list", "--porcelain", cwd=repo).splitlines()[1:]:
            path = line[len("worktree "):]
            if line.startswith("worktree ") and Path(path).exists():  # local mode's job worktrees; branches bundled
                git_ok("worktree", "remove", "--force", path, cwd=repo)  # one git refuses is moved aside below
    move_job_state(project, stale)
    remove(work / "caches")  # the trusted package cache and its stamp: setup-base refills it from this task's base
    fresh_origin(project, task)
    remove(repo)
    git("clone", "-q", "--no-local", origin.as_posix(), str(repo))  # as onboard did, but objects by fetch only


def set_aside(folder):
    """A rerun's task folder emptied into attempt-N/, so the offline gh and the row start fresh."""
    old = [p for p in folder.iterdir() if not p.name.startswith("attempt-")] if folder.exists() else []
    if old:
        dest = folder / f"attempt-{len(list(folder.glob('attempt-*'))) + 1}"
        dest.mkdir()
        for p in old:
            shutil.move(str(p), str(dest / p.name))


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


def put_harness(dest, mirror, fix):
    """Every harness file (is_harness) in `dest` as it is at `fix` in `mirror`, and gone where the fix has none, so
    the branch's own conftest.py, pytest config or plugin registrations do not load. Unsafe, before any write through
    it, when a harness path is or sits under a link, or resolves outside `dest`. This limits accidental and casual
    interference only: code on the branch still runs inside the test process and can rewrite what it reports."""
    def harness(paths):
        return {p for p in paths if p and is_harness(p)}
    ls = ("-c", "core.quotePath=false", "ls-files", "-z")
    here = harness(git(*ls, "--cached", "--others", cwd=dest).split("\0"))
    theirs = harness(git("-c", "core.quotePath=false", "ls-tree", "-r", "-z", "--name-only", fix, cwd=mirror).split("\0"))
    root = os.path.realpath(dest)

    def inside(path):
        try:
            return os.path.commonpath([root, os.path.realpath(path)]) == root
        except ValueError:  # Windows: another drive
            return False

    def blocked(path):  # a parent folder that is a link, or a file where the fix has a folder
        link = path.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(path)
        return link or (path.exists() and not path.is_dir())

    for f in sorted(here | theirs):
        path = Path(dest) / f
        parts = Path(f).parts
        if any(blocked(Path(dest, *parts[:i])) for i in range(1, len(parts))) or not inside(path):
            raise Unsafe(f"harness path {f} is a link or under one, or leaves the checkout")
        if path.is_dir() and not path.is_symlink():  # a folder the branch put at a harness file's path
            raise Unsafe(f"harness path {f} is a folder on the branch")
        path.unlink(missing_ok=True)  # a link the branch committed goes, not the file it points at
        if f in theirs:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(subprocess.run(["git", "cat-file", "blob", f"{fix}:{f}"], cwd=mirror, capture_output=True,
                                            check=True).stdout)
        else:
            path.unlink(missing_ok=True)


def writable(folder):
    """Every folder under `folder` writable and searchable by its owner, so code under test that locked one
    (chmod 500) cannot make the next removal fail. Links are never followed."""
    for top, dirs, _ in os.walk(folder):
        for d in [top, *(os.path.join(top, d) for d in dirs)]:
            if not os.path.islink(d):
                with contextlib.suppress(OSError):
                    os.chmod(d, os.lstat(d).st_mode | 0o700)


def drop_bytecode(dest):
    """Every .pyc file in `dest` gone: Python imports a lone .pyc as a module, so the branch could commit one in a
    hidden test module's place. Links are removed, never followed."""
    for top, _, names in os.walk(dest):
        for name in names:
            if name.endswith(".pyc"):
                os.unlink(os.path.join(top, name))


def score(suite, task, repo, rev, folder, project=None):
    """The hidden tests' results at `rev` of `repo`, or None when the test patch does not apply. With `project`
    (docker mode) the checkout is the launcher's gate checkout for SCORE_JOB, the project's setup.sh runs on it
    first and the tests run in a job container; it is removed afterwards, so the next task's reset does not carry
    it. As the gate's clean checkout, the host runs git in it only before any job container has seen it. What
    setup.sh's run of the branch's build code changes in it is code under test, as code in the test process is."""
    dest = home() / "work" / project / "runs" / SCORE_JOB / "gate" / "work" if project else folder / "score"
    writable(dest.parent.parent if project else dest)
    remove(dest)
    try:
        checkout(repo, rev, dest)
        if project:  # the container sees only the checkout: its own objects, not ones borrowed from origin.git
            git("repack", "-a", "-d", "-q", cwd=dest)
            (dest / ".git" / "objects" / "info" / "alternates").unlink()
        put_harness(dest, task["repo"], task["fix_sha"])
        drop_bytecode(dest)
        if not put_hidden_tests(dest, task["base_commit"], task["test_patch"]):
            return None
        if project:  # after every host git step: a job container can write .git, so no host git runs after it
            set_up(dest, project, suite.get("test_timeout_seconds", 1800))
        return run_tests(dest, suite, test_files(task["test_patch"]), project)  # the files the ground truth came from
    finally:
        if project:  # ponytail: best effort; a killed container may still be writing, and the next score removes it
            writable(dest.parent.parent)
            proc.remove_tree(dest.parent.parent)
            proc.remove_tree(home() / "work" / project / "caches" / "gate" / SCORE_JOB)


def calibrate(suite, task, folder, project):
    """docker mode: the hidden tests on the fix itself, in the scoring containers. BenchError unless every
    FAIL_TO_PASS and PASS_TO_PASS test passes there: import validated on this host, so an image or setup.sh that
    cannot run the suite (no pytest, Python before 3.11, a setup.sh that fails there) is the bench's fault."""
    # ponytail: once per task, so scoring takes twice as long; cache by image and setup.sh if that matters
    try:
        got = score(suite, task, task["repo"], task["fix_sha"], folder, project)
    except Unsafe as e:
        raise BenchError(f"the scoring containers fail the fix itself: {e}") from None
    missed = [t for t in task["FAIL_TO_PASS"] + task["PASS_TO_PASS"] if (got or {}).get(t) != "PASSED"]
    if missed:
        raise BenchError(f"the scoring containers do not pass the fix itself ({len(missed)} tests, first {missed[0]})")


@contextlib.contextmanager
def engine_lock(project):
    """The engine's own run lock, work/<project>/run.lock, as `factory run` takes it: a factory run or loop on the
    bench project is never reset under. Yields the open lock file. BenchBusy when another process holds it."""
    folder = home() / "work" / project
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "run.lock").open("w") as held:
        if not proc.try_lock(held):
            raise BenchBusy(f"a factory run for {project} is in progress ({folder / 'run.lock'}); not resetting it")
        yield held


def local_runner():
    """True when BENCH_ALLOW_LOCAL=1 lets the bench run without containers: its own tests only."""
    return os.environ.get("BENCH_ALLOW_LOCAL") == "1"


def require_docker():
    """NotStarted unless the factory runs jobs in containers: in local mode a stage agent runs on this host, sees
    BENCH_TASK and BENCH_ORIGIN and can read the bench folder, hidden tests included. BENCH_ALLOW_LOCAL=1 lifts this
    for the bench's own tests only."""
    if local_runner():
        return
    try:
        mode = proc.central_config(home()).get("runner", "local")
    except ValueError as e:
        raise NotStarted(f"cannot read the runner: {e}") from None
    if mode != "docker":
        raise NotStarted(f"bench runs need runner \"docker\" in {home() / 'config.json'}, not {mode!r}: in local mode "
                         "the job's agent runs on this host, beside the hidden tests")


def run_task(project, suite, task, folder):
    """One task: reset, the engine's run with the offline gh, then the hidden tests on the PR branch. Its results
    row. Once the job has run, an error still gives the row with the job's cost, as status error. Holds the engine's
    run lock throughout, and starts the run script itself (as `factory run` does) so the lock covers the run too."""
    require_docker()
    row = blank_row(task)
    set_aside(folder)
    folder.mkdir(parents=True, exist_ok=True)
    with engine_lock(project) as held:
        reset_project(project, task, folder)
        origin = bench_dir(project) / "origin.git"
        started = time.monotonic()
        env = {**shim_env(folder, task, origin), "FACTORY_HOME": str(home()), "FACTORY_PROJECT": project}
        # Windows: msvcrt locks are not inherited; this process holds the lock until the run ends
        code = subprocess.call(RUN, env=env, stdin=subprocess.DEVNULL, pass_fds=() if proc.WINDOWS else (held.fileno(),))
        row["wall_min"] = round((time.monotonic() - started) / 60, 1)
        try:
            keep_branches(origin, folder / "branch.bundle", ["refs/heads/main"])  # paid-for work is kept
            move_job_state(project, folder)
        except (BenchError, OSError) as e:
            failed = e
        else:
            failed = None
    jobs = folder / "jobs" if (folder / "jobs").exists() else home() / "work" / project / "jobs"
    events = read_rows(jobs / "events.jsonl")
    usage = [r for f in sorted(jobs.glob("*/usage.jsonl")) for r in read_rows(f)]
    minutes = stage_minutes(events)
    row.update(outcome=outcome(events), stage_min=minutes, gate_min=minutes.get("gate", 0),
               rounds=max([e.get("round") or 0 for e in stages(events)] or [0]),
               cost_usd=round(sum(r.get("cost_usd") or 0 for r in usage), 2),
               cost_status="estimated" if any(r.get("estimated") for r in usage) else "reported",
               models=sorted({r["model"] for r in usage if r.get("model")}))
    if code and not stages(events):  # the engine stopped before any job (config, isolation, checkout): not scored
        row.update(status="error", reason=f"environment: factory run exited {code}")
        return row
    try:
        if failed:
            raise failed
        return judge(suite, task, origin, folder, row, usage, None if local_runner() else project)
    except (BenchError, OSError) as e:
        row.update(status="error", reason=f"setup: {e}")
        return row


def judge(suite, task, origin, folder, row, usage, project=None):
    """The row's status and reason from the offline gh's state and the hidden tests on the PR branch."""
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
    try:
        if project:  # the containers must pass the fix itself first, or a failure there is not the branch's
            calibrate(suite, task, folder, project)
        results = score(suite, task, origin, f"origin/{branch}", folder, project)
    except Unsafe as e:
        row["reason"] = str(e)
        return row
    if results is None:
        row["reason"] = "test_patch_conflict"
        return row
    if not results:  # import saw these tests run at fix_sha: a crash, hang or silence now is the branch's
        row["reason"] = "tests did not run"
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
    """Today's bench spend: every usage row the factory wrote today, in any run folder (an errored, interrupted or
    set-aside task's too) or still in the engine's jobs folder. The engine sees one task's jobs at a time."""
    today = now()[:10]
    files = [f for f in (bench_dir(project) / "runs").rglob("usage.jsonl") if f.parent.parent.name == "jobs"]
    files += (home() / "work" / project / "jobs").glob("*/usage.jsonl")
    return round(sum(r.get("cost_usd") or 0 for f in files for r in read_rows(f) if r.get("day") == today), 2)


def daily_cap(project):
    try:
        return float(json.loads(config_path(project).read_text(encoding="utf-8")).get("daily_budget_usd", 100))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0  # fails closed: without a readable budget no task starts


@contextlib.contextmanager
def bench_lock(project):
    """One bench run per project at a time: each task resets the project's origin, clone and jobs folder."""
    path = bench_dir(project) / "run.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        # ponytail: a killed run leaves the lock behind; every run then refuses until the operator deletes it
        raise BenchBusy(f"another bench run holds {path}; if none is running, delete it") from None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {now()}\n")
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def run_suite(project, name, only=None, smoke=False, draft=False, resume=None, out=print, locked=False):
    """Run a suite's tasks one at a time, appending a results row after each. Returns the run folder.
    Takes the project's bench lock, unless the caller already holds it (locked=True)."""
    if not locked:
        with bench_lock(project):
            return run_suite(project, name, only, smoke, draft, resume, out, locked=True)
    require_docker()
    meta, tasks = load_suite(project, name)
    if not meta.get("frozen") and not draft:
        raise BenchError(f"suite {name} is not frozen: read its tasks and set frozen, or pass --draft")
    if resume and not NAME.fullmatch(resume):
        raise BenchError(f"bad run id {resume!r}")
    run_id = resume or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + ("-smoke" if smoke else "")
    run_dir = bench_dir(project) / "runs" / run_id
    for n in range(2, 100):  # a new run never adopts another run's folder: one started in the same second gets -2, -3, ...
        if resume or not run_dir.exists():
            break
        run_dir = run_dir.with_name(f"{run_id}-{n}")
    run_id = run_dir.name
    if resume and not (run_dir / "run.json").exists():
        raise BenchError(f"no run {resume}")
    run_dir.mkdir(parents=True, exist_ok=True)
    head = run_dir / "run.json"
    if head.exists():  # a resume keeps the run's own task selection
        info = json.loads(head.read_text(encoding="utf-8"))
        if info["suite"] != name:
            raise BenchError(f"run {run_id} belongs to another suite")
        if (smoke or only) and (bool(smoke), sorted(only or [])) != (bool(info.get("smoke")), sorted(info.get("tasks") or [])):
            raise BenchError(f"run {run_id} has another task selection; resume it without --smoke or --tasks")
        smoke, only = bool(info.get("smoke")), info.get("tasks")
    pick = set(meta.get("smoke") or []) if smoke else set(only or [])
    if smoke and not pick:
        raise BenchError(f"suite {name} has no smoke list")
    if not head.exists():
        head.write_text(json.dumps({"suite": name, "smoke": smoke, "tasks": sorted(only) if only else None,
                                    "draft": not meta.get("frozen"), "engine_build": version.identity(),
                                    "started": now()}) + "\n", encoding="utf-8")
    done = {r["instance_id"] for r in read_rows(run_dir / "results.jsonl")}
    ran = 0
    for task in tasks:
        if (pick and task["instance_id"] not in pick) or task["instance_id"] in done:
            continue
        # ponytail: checked between tasks, so the last task can overshoot the cap by up to one job budget
        if spent_today(project) >= daily_cap(project):
            out(f"bench: daily budget reached; stopping. Continue with: factory bench run {project} {name} "
                f"--resume {run_id}{' --smoke' if smoke else ''}")
            break
        try:
            row = run_task(project, meta, task, run_dir / task["instance_id"])
        except NotStarted as e:
            if ran:  # tasks before it ran and were paid for: the run did start, so a smoke run keeps its claim
                raise BenchError(f"{e}; continue with: factory bench run {project} {name} --resume {run_id}") from e
            raise  # no row: the task did not start, and --resume runs it later
        except (BenchError, OSError) as e:
            row = {**blank_row(task), "reason": f"setup: {e}"}
        ran += 1
        with (run_dir / "results.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row) + "\n")
        out(f"bench: {task['instance_id']} {row['status']} {row.get('reason') or ''}".rstrip())
    write_summary(run_dir)
    return run_dir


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
    return "\n".join([title, "", "| Metric | Value |", "|---|---|", *rows]) + "\n"


def write_summary(run_dir):
    head = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    (run_dir / "summary.md").write_text(summary_text(head, summary(read_rows(run_dir / "results.jsonl"))),
                                        encoding="utf-8", newline="\n")


def load_run(project, run_id):
    """(run.json, results rows) for a run."""
    folder = bench_dir(project) / "runs" / run_id
    if not NAME.fullmatch(run_id) or not (folder / "run.json").exists():
        raise BenchError(f"no run {run_id}")
    try:
        head = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BenchError(f"run {run_id}: unreadable run.json: {e}") from None
    if not isinstance(head, dict) or not isinstance(head.get("suite"), str):
        raise BenchError(f"run {run_id}: run.json is not a run header")
    return head, read_rows(folder / "results.jsonl")


def run_problem(project, run_id, head, rows):
    """Why a run cannot take a side in a verdict (a draft, unfinished, mostly errors), or None."""
    if head.get("draft"):
        return "a draft run is not compared"
    meta, tasks = load_suite(project, head["suite"])
    want = set(meta.get("smoke") or []) if head.get("smoke") else set(head.get("tasks") or [t["instance_id"] for t in tasks])
    if not want <= {x["instance_id"] for x in rows}:
        return f"run {run_id} did not finish its tasks; finish it with --resume {run_id} first"
    s = summary(rows)
    if not s["comparable"]:
        return f"results not comparable: {s['errors']} of run {run_id}'s {s['tasks']} tasks are errors (over a quarter)"
    return None


def pair_problem(heads):
    """Why two runs are not compared with each other (other suites or task selections), or None."""
    if heads[0]["suite"] != heads[1]["suite"]:
        return f"runs of different suites ({heads[0]['suite']}, {heads[1]['suite']}) are not compared"
    if len({(bool(h.get("smoke")), tuple(sorted(h.get("tasks") or []))) for h in heads}) != 1:
        return "runs of different task selections (--smoke, --tasks) are not compared"
    return None


def compare_runs(project, a, b):
    """Both scorecards and the verdict of b against a. Refuses drafts, different suites or task selections,
    unfinished runs and runs not comparable."""
    (ha, ra), (hb, rb) = load_run(project, a), load_run(project, b)
    problem = pair_problem([ha, hb]) or run_problem(project, a, ha, ra) or run_problem(project, b, hb, rb)
    if problem:
        raise BenchError(problem)
    sums = [summary(ra), summary(rb)]
    lines = [f"{'metric':<20}{a:>22}{b:>22}"] + [f"{k:<20}{str(sums[0][k]):>22}{str(sums[1][k]):>22}"
                                                  for k in sums[0] if k != "comparable"]
    return "\n".join(lines + [f"verdict: {verdict(ra, rb, ha.get('smoke') and hb.get('smoke'))}"])


def smoke_verdict(project, old_id, run_dir):
    """(the text after the run id, the run to keep as the next baseline) for a finished smoke run. A run that cannot
    be compared says why and keeps the old baseline; a good run on a new suite replaces it."""
    head, rows = load_run(project, run_dir.name)
    problem = run_problem(project, run_dir.name, head, rows)
    if problem:
        return f"not compared: {problem}", old_id
    if not old_id:
        return None, run_dir.name
    try:
        old_head, old_rows = load_run(project, old_id)
        problem = pair_problem([old_head, head]) or run_problem(project, old_id, old_head, old_rows)
    except (BenchError, OSError, ValueError) as e:
        problem = str(e)
    if problem:
        return f"not compared: {problem}", run_dir.name
    return verdict(old_rows, rows, smoke=True), run_dir.name


def smoke_after_engine_change(say):
    """For each project whose config sets bench.smoke_after_engine_change to true: one smoke run on this build and
    its verdict against the last smoke run on an earlier build, as one line through say. Never raises and never
    stops the caller: the verdict is information, not a control."""
    build = None  # read only once a project opts in, inside the try: an unreadable VERSION must not stop the loop
    for conf in sorted((home() / "projects").glob("*/config.json")):
        project = conf.parent.name
        try:
            c = json.loads(conf.read_text(encoding="utf-8")).get("bench") or {}
            if c.get("smoke_after_engine_change") is not True or not c.get("suite"):
                continue
            build = build or version.identity()
            # The bench lock covers the marker too: a manual bench run or another loop's smoke run on this project
            # makes this one skip, unclaimed, so the next restart tries again.
            with bench_lock(project):
                marker = bench_dir(project) / "smoke-last.json"
                last = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else {}
                last = last if isinstance(last, dict) else {}
                if not (isinstance(last.get("run"), str) and NAME.fullmatch(last["run"])):
                    last["run"] = None  # only a plain run name becomes a path under runs/
                if last.get("engine_build") == build:
                    continue
                # ponytail: claim the build before running; a crash mid-run means this build gets no smoke run
                before = marker.read_bytes() if marker.exists() else None
                marker.write_text(json.dumps({"engine_build": build, "run": last.get("run")}), encoding="utf-8")
                try:
                    run_dir = run_suite(project, c["suite"], smoke=True, out=say, locked=True)
                except NotStarted:  # no task started (engine busy, not docker): unclaimed, the next restart retries
                    marker.unlink() if before is None else marker.write_bytes(before)
                    raise
                text, keep = smoke_verdict(project, last.get("run"), run_dir)
                marker.write_text(json.dumps({"engine_build": build, "run": keep}), encoding="utf-8")
            say(f"bench smoke {project}: {run_dir.name}" + (f": {text}" if text else ""))
        except BenchBusy as e:
            say(f"bench smoke {project} busy: {e}")
        except NotStarted as e:
            say(f"bench smoke {project} not started: {e}")
        except Exception as e:  # noqa: BLE001  live work comes first; the reason goes to the loop log
            say(f"bench smoke {project} skipped: {e}")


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
            o = options(argv[2:], {"--from", "--suite", "--limit", "--clone-from", "--test-cmd"})
            if "--from" not in o or "--suite" not in o:
                raise BenchError(f"import needs --from and --suite\n{USAGE}")
            kept, dropped = import_suite(argv[1], o["--from"], o["--suite"], int(o.get("--limit", 20)),
                                         o.get("--clone-from"), o.get("--test-cmd"))
            print(f"kept {len(kept)}, dropped {len(dropped)}. Read {bench_dir(argv[1]) / o['--suite'] / 'tasks.jsonl'}, "
                  "then set smoke and frozen in suite.json")
            return 0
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
        if argv[:1] == ["compare"] and len(argv) == 4:
            print(compare_runs(argv[1], argv[2], argv[3]))
            return 0
        raise BenchError(USAGE)
    except (BenchError, ValueError) as e:
        print(f"factory: bench: {e}", file=sys.stderr)
        return 1
