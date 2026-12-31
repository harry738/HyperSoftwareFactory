"""Attack tests: in local mode a job's agent can write the clone's .git, and nothing it writes there hides a change.

The job's worktree shares .git with the engine's clone, so its config, refs, caches and attributes are the agent's too.
proc.clean_copy reads the change in a new repository instead, against the base commit the project's host names, and
proc.tree_changes compares the worktree's files with the commit from outside that .git. Each case plants one attack
and checks that the gate, job and the reviewers' diff still show the whole change, or refuse to answer.

Run from anywhere: python factory/test_clean_copy.py
Needs git. No network, Docker or model.
"""

import contextlib
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
from testgit import run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-clean-copy-"))
HOME, ORIGIN, REPO, WT = TMP / "home", TMP / "origin.git", TMP / "repo", TMP / "jobs" / "j1"
CONFIG = json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8"))
BASE = CONFIG["base_branch"]
(HOME / "projects" / "test").mkdir(parents=True)
(HOME / "projects" / "test" / "config.json").write_text(json.dumps({"repo": ORIGIN.as_posix(), **CONFIG}))
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="test")


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


gate, job, run = load_script("gate"), load_script("job"), load_script("run")
proc = gate.proc
JOB = {"id": "j1", "worktree": str(WT), "branch": "factory/j1"}


def git(*args, cwd=WT, input=None):
    return run_git(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args], input=input).stdout.strip()


def commit(cwd, files, message):
    for name, text in files.items():
        (cwd / name).write_bytes(text.encode())
        git("add", name, cwd=cwd)
    git("commit", "-q", "-m", message, cwd=cwd)
    return git("rev-parse", "HEAD", cwd=cwd)


run_git(["git", "init", "-q", "--bare", "-b", BASE, str(ORIGIN)])
run_git(["git", "clone", "-q", str(ORIGIN), str(REPO)])
git("checkout", "-q", "-B", BASE, cwd=REPO)
FORK = commit(REPO, {"AGENTS.md": "base\n", "package.json": "base\n", "app.txt": "base\n", "log.md": "1\n",
                     ".gitattributes": "log.md merge=union\n"}, "base")
git("worktree", "add", "-q", "-b", JOB["branch"], str(WT), cwd=REPO)
TIP = commit(REPO, {"other.txt": "the base moved on\n", "log.md": "1\nbase\n"}, "base moves")
git("push", "-q", "origin", BASE, cwd=REPO)
# The change: a protected file, a sensitive one, a submodule at a protected path that .gitmodules says to ignore, and
# .gitattributes that call every file binary.
git("update-index", "--add", "--cacheinfo", f"160000,{FORK},.claude")
(WT / ".claude").mkdir()
HEAD = commit(WT, {"AGENTS.md": "SEEN\n", "package.json": "changed\n", "log.md": "1\nchange\n",
                   ".gitattributes": "* -diff\nlog.md merge=union\n",
                   ".gitmodules": '[submodule "x"]\n\tpath = .claude\n\turl = ./x\n\tignore = all\n'}, "the change")
CHANGED = [".claude", ".gitattributes", ".gitmodules", "AGENTS.md", "log.md", "package.json"]
GIT_DIR = REPO / ".git"


def seen():
    """What the gate, job and the reviewers are shown of the change, all read from one clean copy to save time."""
    real = proc.clean_copy
    with real(WT, gate.CONFIG) as copy:
        proc.clean_copy = lambda worktree, config: contextlib.nullcontext(copy)
        try:
            protected, text = gate.protected_changes(copy), run.changes_diff(JOB, HEAD).decode()
            return protected, job.changed_files(JOB), [n for n in CHANGED if f"diff --git a/{n} " in text], "+SEEN" in text
        finally:
            proc.clean_copy = real


WANT = (["A .claude", "M AGENTS.md"], CHANGED, CHANGED, True)


def config(**values):
    """(plant, undo) for settings in the shared .git/config; `__` in a name is a dot."""
    names = {k.replace("__", "."): v for k, v in values.items()}
    old = {k: run_git(["git", "-C", str(REPO), "config", "--default", "", "--get", k]).stdout.strip() for k in names}
    return (lambda: [git("config", k, v) for k, v in names.items()],
            lambda: [git("config", k, old[k]) if old[k] else git("config", "--unset", k) for k in names])


def ref(name, sha):
    old = run_git(["git", "-C", str(REPO), "for-each-ref", "--format=%(objectname)", name]).stdout.strip()
    return (lambda: git("update-ref", name, sha),
            lambda: git("update-ref", name, old) if old else git("update-ref", "-d", name))


def file(path, data):
    old = path.read_bytes() if path.exists() else None

    def write(content):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.chmod(0o644)
        path.write_bytes(content)

    return lambda: write(data() if callable(data) else data), lambda: path.unlink() if old is None else write(old)


def forged_graph():
    """A commit-graph, git's commit cache, that gives the fork point the tree of the job's commit."""
    path = GIT_DIR / "objects" / "info" / "commit-graph"
    git("commit-graph", "write", "--reachable")
    path.chmod(0o644)
    d = bytearray(path.read_bytes())
    path.unlink()
    chunk = {bytes(d[8 + 12 * i:12 + 12 * i]): struct.unpack(">Q", d[12 + 12 * i:20 + 12 * i])[0] for i in range(d[6] + 1)}
    n = struct.unpack(">I", d[chunk[b"OIDF"] + 1020:chunk[b"OIDF"] + 1024])[0]
    ids = [d[chunk[b"OIDL"] + 20 * i:chunk[b"OIDL"] + 20 * i + 20].hex() for i in range(n)]
    at = chunk[b"CDAT"] + 36 * ids.index(FORK)
    d[at:at + 20] = bytes.fromhex(git("rev-parse", f"{HEAD}^{{tree}}"))
    return bytes(d[:-20]) + hashlib.sha1(d[:-20]).digest()


def forged_object():
    """(plant, undo): the job commit's tree object holds the fork point's entries, under the old name."""
    tree = git("rev-parse", f"{HEAD}^{{tree}}")
    raw = subprocess.run(["git", "cat-file", "tree", f"{FORK}^{{tree}}"], cwd=REPO, capture_output=True).stdout  # binary
    assert raw
    return file(GIT_DIR / "objects" / tree[:2] / tree[2:], zlib.compress(b"tree %d\0" % len(raw) + raw))


def both(*attacks):
    return lambda: [plant() for plant, _ in attacks], lambda: [undo() for _, undo in reversed(attacks)]


def worktree_at(path):
    """core.worktree for the job's worktree alone: git ignores it there in the shared config."""
    return both(config(extensions__worktreeConfig="true"),
                (lambda: git("config", "--worktree", "core.worktree", str(path)),
                 lambda: (GIT_DIR / "worktrees" / WT.name / "config.worktree").unlink()))


def test_nothing_in_the_shared_git_folder_hides_a_change():
    assert seen() == WANT, seen()
    away = TMP / "away.git"  # a remote whose base branch already holds the change
    run_git(["git", "clone", "-q", "--bare", str(REPO), str(away)])
    run_git(["git", "-C", str(away), "update-ref", f"refs/heads/{BASE}", HEAD])
    moved = ref(f"refs/remotes/origin/{BASE}", HEAD)
    for attack, (plant, undo) in {
            "the base ref moved to the change": moved,
            "and origin pointing elsewhere": both(moved, config(remote__origin__url=str(away))),
            "and an insteadOf for the real address": both(moved, config(**{f"url.{away.as_posix()}.insteadOf": ORIGIN.as_posix()})),
            "a forged commit-graph": file(GIT_DIR / "objects" / "info" / "commit-graph", forged_graph),
            "a forged object": forged_object(),
            "a grafts file": file(GIT_DIR / "info" / "grafts", f"{FORK} {HEAD}\n{HEAD}\n".encode()),
            "a cut history": file(GIT_DIR / "shallow", f"{HEAD}\n".encode()),
            "diffs relative to a folder with nothing in it": both(config(diff__relative="true"), worktree_at(WT.parent)),
            "submodule changes ignored": config(diff__ignoreSubmodules="all", submodule__x__ignore="all"),
            "every file marked binary": file(GIT_DIR / "info" / "attributes", b"* -diff\n")}.items():
        plant()
        try:
            got = seen()
        except (RuntimeError, job.Refused, SystemExit) as e:
            got = str(e)  # no answer is safe: the job stops there
        finally:
            undo()
        assert got == WANT or isinstance(got, str), (attack, got)
    assert seen() == WANT, "an attack was not undone"


def test_unreviewed_files_ignores_the_clones_merge_drivers_and_base():
    # What the base brings, and a merge=union of both sides, is no unreviewed change. A line added after the reviews is.
    git("merge", "-q", "--no-edit", TIP)
    merged = git("rev-parse", "HEAD")
    git("update-index", "--cacheinfo", f"160000,{TIP},.claude")
    late = commit(WT, {"app.txt": "after the reviews\n"}, "late")
    drivers = both(file(GIT_DIR / "info" / "attributes", b"* merge=x\n"),
                   config(merge__x__driver="echo after the reviews > %A", submodule__x__ignore="all"),
                   ref(f"refs/remotes/origin/{BASE}", late))
    try:
        reviewed = {**JOB, "reviewed_head": HEAD}
        assert job.unreviewed_files(reviewed, late) == [".claude", "app.txt"]
        drivers[0]()
        try:
            assert job.unreviewed_files(reviewed, late) == [".claude", "app.txt"]
        finally:
            drivers[1]()
        git("reset", "-q", "--hard", merged)
        assert job.unreviewed_files(reviewed, merged) == []
        newer = git("commit-tree", f"{late}^{{tree}}", "-p", TIP, "-m", "the base moves on after the merge")
        git("push", "-q", "origin", f"{newer}:refs/heads/{BASE}")
        assert job.unreviewed_files(reviewed, merged) == []
    finally:
        git("push", "-q", "-f", "origin", f"{TIP}:refs/heads/{BASE}")
        git("reset", "-q", "--hard", HEAD)


def test_nothing_in_the_shared_git_folder_hides_a_changed_file():
    assert proc.tree_changes(WT, HEAD) == "" and gate.clean_head(WT) == HEAD
    pristine = TMP / "pristine"  # the commit's files, for core.worktree to point at
    run_git(["git", "clone", "-q", str(REPO), str(pristine)])
    git("checkout", "-q", HEAD, cwd=pristine)
    extra, app = WT / "conftest.py", WT / "app.txt"
    kept = app.read_bytes()
    flag = lambda name: (lambda: git("update-index", f"--{name}", "app.txt"),
                         lambda: git("update-index", f"--no-{name}", "app.txt"))
    for attack, (plant, undo) in {
            "nothing": both(),
            "untracked files not shown": config(status__showUntrackedFiles="no"),
            "an exclude file": file(GIT_DIR / "info" / "exclude", b"*\n"),
            "a changed file marked unchanged": flag("assume-unchanged"),
            "a changed file marked skipped": flag("skip-worktree"),
            "core.worktree at a clean copy": worktree_at(pristine)}.items():
        plant()
        extra.write_text("import os\n")
        app.write_bytes(b"edited\n")
        try:
            assert proc.tree_changes(WT, HEAD).splitlines() == [" M app.txt", "?? conftest.py"], attack
            assert gate.clean_head(WT) is None, attack
        finally:
            extra.unlink()
            app.write_bytes(kept)
            undo()
        assert gate.clean_head(WT) == HEAD, f"{attack} was not undone"


def test_a_github_project_asks_gh_for_the_base():
    stand_in = TMP / "gh.py"
    stand_in.write_text(f"import sys\nassert 'repos/your-org/alpha/git/ref/heads/{BASE}' in sys.argv\nprint('{TIP}')\n")
    os.environ["FACTORY_GH"] = f'"{Path(sys.executable).as_posix()}" "{stand_in.as_posix()}"'
    try:
        with proc.clean_copy(WT, {**gate.CONFIG, "repo": "your-org/alpha"}) as copy:
            assert git("rev-parse", f"refs/remotes/origin/{BASE}", cwd=copy) == TIP
    finally:
        del os.environ["FACTORY_GH"]


def test_a_base_newer_than_the_clone_is_fetched():
    other = TMP / "other"
    run_git(["git", "clone", "-q", str(ORIGIN), str(other)])
    newer = commit(other, {"newer.txt": "x\n"}, "newer")
    git("push", "-q", "origin", BASE, cwd=other)
    try:
        with proc.clean_copy(WT, gate.CONFIG) as copy:
            assert git("rev-parse", f"refs/remotes/origin/{BASE}", cwd=copy) == newer
        assert git("rev-parse", f"refs/remotes/origin/{BASE}") == TIP, "the clone's own base ref moved"
    finally:
        git("update-ref", f"refs/heads/{BASE}", TIP, cwd=ORIGIN)


def test_no_base_from_the_host_means_no_answer():
    for repo in (None, "", (TMP / "gone.git").as_posix()):
        try:
            proc.clean_copy(WT, {**gate.CONFIG, "repo": repo})
        except RuntimeError as e:
            assert "base" in str(e), e
        else:
            raise AssertionError(f"a clean copy was made with no base for repo {repo!r}")


def test_two_merge_bases_are_refused():
    """A commit made with chosen parents can undo a merged change that a diff from one merge base does not show."""
    tree = lambda sha: git("rev-parse", f"{sha}^{{tree}}")
    fix = git("commit-tree", tree(commit(WT, {"AGENTS.md": "a merged fix\n"}, "a fix")), "-p", FORK, "-m", "a fix")
    main = git("commit-tree", tree(fix), "-p", HEAD, "-p", fix, "-m", "the fix is merged")
    git("reset", "-q", "--hard", git("commit-tree", tree(HEAD), "-p", HEAD, "-p", fix, "-m", "and undone"))
    git("push", "-q", "origin", f"{main}:refs/heads/crossed")
    try:
        proc.clean_copy(WT, {**gate.CONFIG, "base_branch": "crossed"})
    except RuntimeError as e:
        assert "merge base" in str(e), e
    else:
        raise AssertionError("a change with two merge bases was read from one of them")
    finally:
        git("reset", "-q", "--hard", HEAD)
        git("push", "-q", "origin", "--delete", "crossed")


def test_a_branch_whose_name_ends_like_the_base_is_not_the_base():
    decoy = f"refs/heads/a/refs/heads/{BASE}"  # git ls-remote matches names by their end, and lists this one first
    git("push", "-q", "origin", f"HEAD:{decoy}")
    try:
        assert proc._host_base(gate.CONFIG, TMP) == TIP
    finally:
        git("push", "-q", "origin", "--delete", decoy)


def test_a_template_folder_and_a_sha256_project_work():
    hooks = TMP / "template" / "hooks"  # as `pre-commit init-templatedir` makes it: no info folder
    hooks.mkdir(parents=True)
    os.environ["GIT_TEMPLATE_DIR"] = str(hooks.parent)
    try:
        proc.clean_copy(WT, gate.CONFIG).cleanup()
    finally:
        del os.environ["GIT_TEMPLATE_DIR"]
    long = TMP / "sha256"
    run_git(["git", "init", "-q", "--object-format=sha256", "-b", BASE, str(long)])
    head = commit(long, {"a.txt": "a\n"}, "a")
    assert len(head) == 64 and proc.tree_changes(long, head) == ""
    proc.clean_copy(long, {**gate.CONFIG, "repo": long.as_posix()}).cleanup()


def test_a_staged_file_that_is_ignored_is_a_change():
    exclude = commit(WT, {".gitignore": "*.log\n"}, "ignore logs")
    (WT / "needed.log").write_text("x\n")
    git("add", "-f", "needed.log")
    try:
        assert proc.tree_changes(WT, exclude) == "A  needed.log"
    finally:
        git("reset", "-q", "--hard", HEAD)


def test_the_review_stops_when_the_gated_commit_is_gone():
    rd = run.JOBS / "j1" / "round-1"
    rd.mkdir(parents=True, exist_ok=True)
    gone = commit(WT, {"app.txt": "amended away\n"}, "gated")
    git("reset", "-q", "--hard", HEAD)
    (rd / "checks.md").write_text(f"GATE: PASS\nCOMMIT: {gone}\n\n")
    real = run.merge_main, run.job, run.stop
    run.merge_main, run.job, run.stop = lambda j: False, lambda *a: (True, ""), lambda j, why: why
    try:
        assert "the reviewers do not start" in run.review({**JOB, "round": 1, "agents": {"reviewers": {"code": "haiku"}}})
    finally:
        run.merge_main, run.job, run.stop = real


def gated():
    """The verdict and checks.md of a real gate run on the job."""
    d = gate.JOBS / "j1"
    (d / "round-1").mkdir(parents=True, exist_ok=True)
    (d / "job.json").write_text(json.dumps({**JOB, "round": 1}))
    gate.CHECKS.write_bytes(b"echo the checks ran\n")
    try:
        gate.gate("j1", merge=False)
    except SystemExit:
        pass
    return (d / "round-1" / "checks.md").read_text()


def test_the_gate_itself_reads_the_clean_copy():
    plant, undo = ref(f"refs/remotes/origin/{BASE}", HEAD)
    plant()
    try:
        md = gated()
    finally:
        undo()
    assert md.startswith("GATE: FAIL") and "AGENTS.md" in md and "the checks ran" in md, md


def test_the_gate_runs_no_checks_on_files_that_are_not_the_commits():
    (WT / "conftest.py").write_text("import os\n")  # as a hook could, after `job advance` saw a clean tree
    try:
        md = gated()
    finally:
        (WT / "conftest.py").unlink()
    assert md.startswith("GATE: FAIL") and "conftest.py" in md and "the checks ran" not in md, md


def test_a_property_is_recorded_at_the_hosts_base():
    d = job.JOBS / "props"
    d.mkdir(parents=True)
    (d / "spec.md").write_text("## Properties\n\n```json\n" + json.dumps([
        {"id": "AC-1", "ac": "AC-1", "check": "true", "covers": ["app.txt"], "tests": ["app.txt"]}]) + "\n```\n")
    plant, undo = ref(f"refs/remotes/origin/{BASE}", HEAD)
    plant()
    try:
        job.spec_properties({**JOB, "id": "props"})
    finally:
        undo()
    assert [r["commit"] for r in job.ledger.rows(d)] == [FORK]


def test_the_push_goes_to_the_jobs_branch_only():
    d = job.JOBS / "j1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "build.md").write_text("STATUS: READY\n")
    j = {**JOB, "issue": 1, "title": "t", "stage": "build", "round": 1, "round_limit": 3, "pr": 7, "reviews": {}}
    job.gh, job.gh_json, job.write_evidence = lambda *a, **k: "", lambda *a, **k: [], lambda j: (None, "")
    plant, undo = config(remote__origin__push=f"refs/heads/{JOB['branch']}:refs/heads/{BASE}")
    plant()
    try:
        assert job.advance(dict(j), "gate")["stage"] == "gate"
    finally:
        undo()
        on_host = lambda b: git("rev-parse", f"refs/heads/{b}", cwd=ORIGIN)
        base, pushed = on_host(BASE), on_host(JOB["branch"])
        git("update-ref", f"refs/heads/{BASE}", TIP, cwd=ORIGIN)
    assert (base, pushed) == (TIP, HEAD)
    plant, undo = file(GIT_DIR / "info" / "exclude", b"*\n")
    plant()
    (WT / "conftest.py").write_text("import os\n")
    try:
        job.advance(dict(j), "gate")
    except job.Refused as e:
        assert "conftest.py" in str(e) and "git config" in str(e), e  # git status shows nothing here: say why
    else:
        raise AssertionError("the job went to the gate with a hidden uncommitted file")
    finally:
        (WT / "conftest.py").unlink()
        undo()


def test_gh_asks_the_repo_in_config_json():
    """gh takes the repository from the clone's remotes, which the agent can change, unless GH_REPO names one."""
    conf, stand_in = HOME / "projects" / "test" / "config.json", TMP / "say.py"
    kept = conf.read_text()
    stand_in.write_text("import json, os\nprint(json.dumps(os.environ.get('GH_REPO')))\n")
    old = gate.GH, gate.REPO
    gate.GH, gate.REPO = [sys.executable, str(stand_in)], REPO
    try:
        for repo in ("your-org/alpha", "https://github.com/your-org/alpha.git", "https://github.com/your-org/alpha/",
                     "github.com/your-org/alpha", "git@github.com:your-org/alpha.git", "org-7@github.com:your-org/alpha",
                     "ssh://git@github.com/your-org/alpha.git", "https://x@github.com/your-org/alpha",
                     "ssh://git@ssh.github.com:443/your-org/alpha.git", "https://www.github.com/your-org/alpha",
                     "git@github.com:/your-org/alpha.git", "https://x:y@github.com:443/your-org/alpha.git"):
            conf.write_text(json.dumps({**json.loads(kept), "repo": repo}))
            os.environ.pop("GH_HOST", None)
            proc.layout()
            assert gate.gh_json("pr", "view") == "your-org/alpha", repo
            # an address names its host; owner/name leaves it to gh, whose only login may be on GitHub Enterprise
            assert os.environ.get("GH_HOST") == (None if repo == "your-org/alpha" else "github.com"), repo
        # not on GitHub: gh must refuse. `gh api` would take a GitLab address for the same name on github.com
        for repo in (ORIGIN.as_posix(), "", None, "https://gitlab.com/your-org/alpha.git", "git@gitlab.com:your-org/alpha",
                     "../alpha", "C:/alpha", "https://github.com.invalid/your-org/alpha", "git@work:your-org/alpha",
                     "https://gitlab.com/github.com/alpha", "https://gitlab.com/x@github.com/your-org/alpha",
                     "http://127.0.0.1:1?@github.com/your-org/alpha", "http://127.0.0.1:1#@github.com/your-org/alpha",
                     "other.invalid:x@github.com/your-org/alpha", "file://github.com/your-org/alpha", "your-org/.."):
            conf.write_text(json.dumps({**json.loads(kept), "repo": repo}))
            proc.layout()
            assert (got := gate.gh_json("pr", "view")) and "/" not in got, (repo, got)
        os.environ["GH_HOST"] = "git.example.com"  # a GitHub Enterprise host, as gh itself is told of one
        for repo, on_it in {"https://git.example.com/your-org/alpha": True, "https://github.com/your-org/alpha": False}.items():
            assert (proc.github_repo(repo) == "your-org/alpha") is on_it, repo
    finally:
        os.environ.pop("GH_HOST", None)
        gate.GH, gate.REPO = old
        conf.write_text(kept)
        proc.layout()


def test_a_branch_with_no_one_merge_base_goes_to_a_person():
    """Not back to the same stage on every run: no later run changes the answer."""
    said, real, code = [], (run.stop, run.script), proc.NeedsPerson.EXIT
    refused = f"the branch and {BASE} have more than one merge base"
    run.stop = lambda j, why, *flags: said.append(why)
    run.script = lambda name, *a, **k: subprocess.CompletedProcess(a, 0 if a[0] == "start" else code, "", (
        "error: C:/Users/someone/x: No space left on device\n" if name == "gate" else "") + f"{name}: {refused}\n")
    d = run.JOBS / "j1"
    d.mkdir(parents=True, exist_ok=True)
    try:
        for stage in ("gate", "merging"):
            assert not run.step({**JOB, "stage": stage, "round": 1, "pr": 7}) and len(said) == 1, stage
            assert refused in said[0] and "someone" not in said.pop(), stage  # the reason is posted on the PR
        assert not run.advance(JOB, "approve") and len(said) == 1 and refused in said.pop()
        code = 1  # the host is away while job posts a comment that quotes the refusal: the next run tries again
        assert not run.advance(JOB, "approve") and not said
    finally:
        run.stop, run.script = real
    git("checkout", "-q", "--orphan", "alone")
    git("commit", "-q", "-m", "no history")
    try:
        proc.one_merge_base(WT, "HEAD", BASE)
    except proc.NeedsPerson as e:
        assert "no commit in common" in str(e), e
    else:
        raise AssertionError("a branch with no merge base passed")
    finally:
        git("checkout", "-q", "-f", JOB["branch"])


def test_docker_mode_refuses_two_merge_bases_too():
    tree = lambda sha: git("rev-parse", f"{sha}^{{tree}}")
    fix = git("commit-tree", tree(FORK), "-p", FORK, "-m", "a fix")
    main = git("commit-tree", tree(HEAD), "-p", HEAD, "-p", fix, "-m", "merged one way")
    git("reset", "-q", "--hard", git("commit-tree", tree(HEAD), "-p", HEAD, "-p", fix, "-m", "and the other"))
    plant, undo = ref(f"refs/remotes/origin/{BASE}", main)
    plant()
    repos = gate.REPO, job.REPO, run.REPO
    gate.DOCKER = job.DOCKER = run.DOCKER = True
    gate.REPO = job.REPO = run.REPO = REPO
    try:
        for read in (lambda: job.changed_files(JOB), lambda: run.changes_diff(JOB, "HEAD"), gated):
            try:
                read()
            except (RuntimeError, job.Refused) as e:
                assert "merge base" in str(e), e
            else:
                raise AssertionError("docker mode read a change with two merge bases from one of them")
    finally:
        gate.DOCKER = job.DOCKER = run.DOCKER = False
        gate.REPO, job.REPO, run.REPO = repos
        undo()
        git("reset", "-q", "--hard", HEAD)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and name in (sys.argv[1:] or [name]):
            fn()
            print("ok", name)
    print("all passed")
