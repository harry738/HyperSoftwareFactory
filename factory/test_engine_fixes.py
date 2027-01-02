"""Checks for engine fixes found while running the factory: locks, reruns, labels, evidence, budgets, merges.
The child-process check is Windows only; the rest run everywhere.

Run from the repo root: python factory/test_engine_fixes.py
Needs no GitHub access. About a minute.
"""

import importlib.machinery
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
from testgit import run_git  # noqa: E402

proc.setup()
TMP = Path(tempfile.mkdtemp(prefix="factory-test-"))
# The scripts need a central home. Override any real one: the tests must not read or write it.
HOME = Path(tempfile.mkdtemp(prefix="factory-home-"))
(HOME / "projects" / "test").mkdir(parents=True)
(HOME / "projects" / "test" / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="test")


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


job = load_script("job")
job.JOBS = TMP  # job folders go here, not in the home's work/test/jobs
REAL_RUN = job.run  # tests that fake git replace job.run, then restore this


def python(code):
    """A Python child that has run proc.setup(), like every factory script."""
    head = f"import sys, time, subprocess; sys.path.insert(0, {str(BIN)!r}); import proc; proc.setup()\n"
    return subprocess.Popen([sys.executable, "-X", "utf8", "-c", head + code], stdout=subprocess.PIPE, text=True)


def alive(pid):
    if proc.WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out.split()
    try:
        os.kill(pid, 0)
        # a killed child nobody has reaped yet is a zombie: dead
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except ProcessLookupError:  # also from the read, when it is reaped after the open
        return False
    except FileNotFoundError:  # it ended just now, or this system has no /proc
        return not Path("/proc/self/stat").exists()


def gone(pids=(), port=None, limit=10):
    """Wait up to limit seconds until no pid is alive and nothing listens on port. False if one still is then."""
    end = time.monotonic() + limit
    while any(alive(p) for p in pids) or (port and proc.listening(port)):
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


def test_a_process_that_vanishes_during_the_check_is_gone():  # RM-004: it ends between alive()'s two looks
    if not Path("/proc/self/stat").exists():
        return  # Windows and macOS: alive() reads no /proc there
    real = Path.read_text
    try:
        for error in (ProcessLookupError, FileNotFoundError):  # reaped after the open, or before it
            def vanished(self, *args, error=error, **kwargs):
                raise error(str(self))
            Path.read_text = vanished
            assert not alive(os.getpid()), f"{error.__name__} did not count as gone"
    finally:
        Path.read_text = real
    assert alive(os.getpid())


def test_gone_waits_for_a_slow_exit_but_not_for_a_survivor():  # RM-004: 2 s after a stop, a PID was still listed
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        assert not gone([child.pid], limit=1), "a process still alive at the limit counted as gone"
        threading.Timer(3, child.kill).start()
        assert gone([child.pid]), "a process that ended within the limit did not count as gone"
    finally:
        child.kill()
        child.wait()
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert not gone(port=port, limit=1), "a port still listening at the limit counted as gone"
    assert gone(port=port)


def test_git_never_prompts():  # fix 2
    child = python("import os; print(os.environ['GIT_TERMINAL_PROMPT'], os.environ['GCM_INTERACTIVE'])")
    assert child.stdout.read().split() == ["0", "never"]


def test_job_lock_waits():  # fix 5
    (TMP / "001-lock").mkdir()
    (TMP / "001-lock" / "job.json").write_text('{"id": "001-lock"}')
    holder = python(f"f = open({str(TMP / '001-lock' / '.lock')!r}, 'w'); proc.lock(f); print('held', flush=True); time.sleep(13)")
    assert holder.stdout.readline().strip() == "held"
    start = time.monotonic()
    assert job.load("001-lock")["id"] == "001-lock"  # msvcrt's own lock raised after ~10s here
    waited = time.monotonic() - start
    assert waited > 11, f"load returned after {waited:.1f}s, while the lock was still held"
    holder.wait()


def test_children_die_with_the_script():  # fix 6: a Windows job object; elsewhere control runs under an init
    if not proc.WINDOWS:
        return
    parent = python(
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        "d = proc.spawn_detached([sys.executable, '-c', 'import time; time.sleep(120)'], '.', 'NUL')\n"
        "print(c.pid, d, flush=True); time.sleep(120)")
    child, detached = map(int, parent.stdout.readline().split())
    assert alive(child) and alive(detached)
    parent.kill()  # TerminateProcess: no cleanup runs, as when a hung script is stopped
    parent.wait()
    time.sleep(1)
    assert not alive(child), "the child outlived its script"
    assert alive(detached), "spawn_detached's process died with its script"
    subprocess.run(["taskkill", "/F", "/PID", str(detached)], capture_output=True)


def test_advance_can_be_rerun():  # fix 8
    d = TMP / "002-rerun"
    d.mkdir()
    (d / "intake.md").write_text("DECISION: ACCEPT\nRISK: low\nSURFACES: none\nRESCOPED: no\n\n## Summary\n- ok\n")
    start = {"id": "002-rerun", "issue": 2, "stage": "intake", "round": 0, "pr": None, "branch": "factory/002-rerun",
             "worktree": str(TMP / "wt" / "002-rerun"), "intake": {"risk": "low", "surfaces": []},
             "agents": {"reviewers": {"code": "haiku"}}}
    comments, worktree_adds, fetch_fails = [], [], [True]

    def fake_gh(*args):
        if args[1] == "view":
            return json.dumps({"comments": [{"body": b} for b in comments]})
        if args[1] == "comment":
            comments.append(args[args.index("--body") + 1])
            return ""
        raise AssertionError(args)

    def fake_run(cmd, cwd=None, check=True):
        if cmd[:2] == ["git", "fetch"] and fetch_fails.pop():
            raise job.Refused("fetch failed")  # the pilot's hung sign-in, after the comment was posted
        if cmd[:3] == ["git", "worktree", "add"]:
            worktree_adds.append(cmd)
            Path(cmd[-2]).mkdir(parents=True)
            (Path(cmd[-2]) / ".git").write_text("gitdir: elsewhere\n")  # as a real worktree has
        return subprocess.CompletedProcess(cmd, 0, "", "")

    job.gh, job.run = fake_gh, fake_run
    try:
        job.advance(dict(start), "spec")
        raise AssertionError("the first advance should have failed")
    except job.Refused:
        pass
    fetch_fails.append(False)
    assert job.advance(dict(start), "spec")["stage"] == "spec"
    fetch_fails.append(False)
    job.advance(dict(start), "spec")  # once more, as if the save after it had failed
    assert len(comments) == 1, f"posted the intake comment {len(comments)} times"
    assert len(worktree_adds) == 1


def test_needs_info_resume_can_be_rerun():  # a failed GitHub call used to leave intake.md archived
    text = "DECISION: NEEDS-INFO\nRISK: low\nSURFACES: none\nRESCOPED: no\n\n## Summary\n- which page?\n"
    issue = {"number": 4, "title": "t", "body": "b", "author": {"login": "someone"}, "labels": [],
             "state": "OPEN", "url": "https://github.com/your-org/project-alpha/issues/4", "comments": []}
    fails = []  # the gh call to fail next: "view" (the issue re-read) or "edit" (the label removal)

    def fake_gh(*args):
        if args[0] == "api":
            return "operator\n"
        if args[1] in fails:
            fails.remove(args[1])
            raise job.Refused(f"gh {args[1]} failed")
        if args[1] == "view":
            return json.dumps(issue)
        if args[1] == "edit":
            return ""
        raise AssertionError(args)

    saved_gh, saved_slot = job.gh, job.require_slot
    job.gh = fake_gh
    job.require_slot = lambda job_id: None  # 001-lock's job.json has no stage
    try:
        for call in ("view", "edit"):
            j = {"id": f"004-info-{call}", "issue": 4, "stage": "needs-info", "intake": {"risk": "low"}}
            d = TMP / j["id"]
            d.mkdir()
            (d / "intake.md").write_text(text)
            fails.append(call)
            try:
                job.advance(dict(j), "intake")
                raise AssertionError(f"the first advance should have failed at gh {call}")
            except job.Refused:
                pass
            assert (d / "intake.md").read_text() == text, f"intake.md changed after gh {call} failed"
            assert not (d / "intake-1.md").exists()
            assert job.advance(dict(j), "intake")["stage"] == "intake"
            assert (d / "intake-1.md").read_text() == text
            assert not (d / "intake.md").exists() and not (d / "intake-2.md").exists()

        # A job whose intake.md an earlier failed try already archived, as the old order left it.
        j = {"id": "004-info-archived", "issue": 4, "stage": "needs-info", "intake": None}
        d = TMP / j["id"]
        d.mkdir()
        (d / "intake-1.md").write_text(text)
        assert job.advance(dict(j), "intake")["stage"] == "intake"
        assert (d / "intake-1.md").read_text() == text
        assert not (d / "intake-2.md").exists()
    finally:
        job.gh, job.require_slot = saved_gh, saved_slot


def test_blocked_review_goes_to_a_human():  # fix 3
    d = TMP / "003-blocked"
    (d / "round-1").mkdir(parents=True)
    (d / "round-1" / "review-code.md").write_text("VERDICT: PASS\n")
    (d / "round-1" / "review-ux.md").write_text("VERDICT: BLOCKED\n\n## Blocked\nThe dev server didn't answer.\n")
    j = {"id": "003-blocked", "issue": 3, "stage": "review", "round": 1, "round_limit": 3, "pr": None,
         "worktree": str(TMP / "wt" / "003-blocked"), "agents": {"reviewers": {"code": "haiku", "ux": "sonnet"}},
         "reviews": {"code": "PASS", "ux": "BLOCKED"}}
    job.gh = lambda *args: json.dumps({"comments": []}) if args[1] == "view" else ""
    for stage in ("approve", "build"):
        try:
            job.advance(dict(j), stage)
            raise AssertionError(f"a BLOCKED review went to {stage}")
        except job.Refused:
            pass
    assert job.advance(dict(j), "needs-human")["stage"] == "needs-human"
    assert "The dev server didn't answer." in (d / "decision.md").read_text()


def test_frontier_releases_only_unblocked_issues():  # P1-08
    frontier = load_script("frontier")
    issues = [{"number": 10, "title": "free", "labels": [{"name": "ready-for-agent"}]},
              {"number": 11, "title": "blocked", "labels": [{"name": "ready-for-agent"}]},
              {"number": 12, "title": "queued", "labels": [{"name": "ready-for-agent"}, {"name": "factory"}]}]
    open_blockers = {10: "", 11: "10\n"}  # what `gh api ... --jq` prints: open blocker numbers
    asked, labelled = [], []

    def fake_gh(*args):
        if args[:2] == ("issue", "list"):
            return json.dumps(issues)
        if args[0] == "api":
            n = int(args[2].split("/")[4])
            asked.append(n)
            return open_blockers[n]
        if args[:2] == ("issue", "edit"):
            labelled.append((int(args[2]), args[4]))
            return ""
        raise AssertionError(args)

    frontier.gh = fake_gh
    frontier.main([])
    assert labelled == [(10, "factory")], labelled
    assert asked == [10, 11], "an issue already labelled factory needs no blocker lookup"


def test_rejection_clears_ready_for_agent():  # frontier must not re-release a rejected issue
    d = TMP / "005-rejected"
    d.mkdir()
    (d / "intake.md").write_text("DECISION: REJECT\nRISK: low\nSURFACES: none\nRESCOPED: no\n\n## Summary\n- no\n")
    edits = []

    def fake_gh(*args):
        if args[1] == "view":
            return json.dumps({"comments": []})
        if args[1] == "edit":
            edits.append(args)
        return ""

    job.gh = fake_gh
    job.run = lambda cmd, cwd=None, check=True: subprocess.CompletedProcess(cmd, 0, "", "")  # no real git
    j = {"id": "005-rejected", "issue": 5, "stage": "intake", "round": 0, "pr": None, "branch": "factory/005-rejected",
         "worktree": str(TMP / "wt" / "005-rejected"), "intake": None, "agents": None}
    assert job.advance(j, "rejected")["stage"] == "rejected"
    removed = edits[0][edits[0].index("--remove-label") + 1].split(",")
    assert {"factory", "ready-for-agent"} <= set(removed), removed


def test_worktree_cleanup_can_be_repeated():  # the trial-1 leftover that blocked the queue
    repo = TMP / "repo"
    run_git(["git", "init", "-q", str(repo)])
    run_git(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
             "--allow-empty", "-m", "x"])
    wt = repo / ".worktrees" / "006-cleanup"
    run_git(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "factory/006-cleanup", str(wt)])
    (wt / "big.txt").write_text("x")
    j = {"id": "006-cleanup", "worktree": str(wt), "branch": "factory/006-cleanup"}
    job.run = lambda cmd, cwd=None, check=True: REAL_RUN(cmd, cwd=repo, check=check)
    try:
        # The half-done state from the trial: git has forgotten the worktree, the folder is still there.
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)], capture_output=True)
        wt.mkdir(parents=True, exist_ok=True)
        (wt / "leftover.txt").write_text("x")
        job.remove_worktree(j)
        job.remove_worktree(j)  # and again: no error
    finally:
        job.run = REAL_RUN
    assert not wt.exists(), "the leftover folder is still there"
    branches = subprocess.run(["git", "-C", str(repo), "branch", "--list", "factory/*"], capture_output=True, text=True).stdout
    assert not branches.strip(), branches


def test_review_without_evidence_is_refused():  # hardening: no 8-second reviews
    d = TMP / "007-evidence"
    (d / "round-1").mkdir(parents=True)
    (d / "spec.md").write_text("## Acceptance criteria\n1. AC-1: it works\n")  # RM-079: the code review answers each AC ID
    review = d / "round-1" / "review-code.md"
    review.write_text("VERDICT: PASS\n\n## Summary\n- looks fine\n\n## Findings\nNone.\n")
    j = {"id": "007-evidence", "issue": 7, "stage": "review", "round": 1, "round_limit": 3, "pr": 1,
         "worktree": str(TMP), "intake": None, "gate": None, "agents": {"reviewers": {"code": "haiku"}}, "reviews": {}}
    job.cost_usd = lambda j: 0.0
    job.always_stop = lambda j: []  # no GitHub or git here; the always-stop rules have their own test in test_run.py
    assert job.sync(dict(j))["reviews"] == {"code": "no-evidence"}
    try:
        job.advance(job.sync(dict(j)), "approve")
        raise AssertionError("a review with no evidence went to approve")
    except job.Refused as e:
        assert "Evidence" in str(e), e
    review.write_text("VERDICT: PASS\n\n## Summary\n- fine\n\n## Evidence\n- src/lib/payments.ts:65: new pattern\n\n## Acceptance\n- AC-1: PASS src/lib/payments.ts:65\n\n## Findings\nNone.\n")
    assert job.advance(job.sync(dict(j)), "approve")["stage"] == "approve"


def test_evidence_may_cite_a_path_without_extension():  # the engine's own scripts have no extension
    d = TMP / "029-evidence"
    (d / "round-1").mkdir(parents=True)
    (d / "spec.md").write_text("## Acceptance criteria\n1. AC-1: it works\n")  # RM-079: the code review answers each AC ID
    review = d / "round-1" / "review-code.md"
    j = {"id": "029-evidence", "issue": 29, "stage": "review", "round": 1, "round_limit": 3, "pr": None,
         "worktree": str(TMP), "intake": None, "gate": None, "agents": {"reviewers": {"code": "haiku"}}, "reviews": {}}
    job.cost_usd = lambda j: 0.0
    job.always_stop = lambda j: []

    def verdict(evidence):
        review.write_text(f"VERDICT: PASS\n\n## Summary\n- fine\n\n## Evidence\n- {evidence}\n\n## Acceptance\n- AC-1: PASS\n\n## Findings\nNone.\n")
        return job.sync(dict(j))["reviews"]["code"]

    for cited in ("factory/bin/job:848", "./Dockerfile:12", "src/lib/payments.ts:65"):
        assert verdict(cited) == "PASS", cited
        assert job.advance(job.sync(dict(j)), "approve")["stage"] == "approve", cited
    for not_a_path in ("localhost:5100", "http://localhost:5100/", "at 12:30"):
        assert verdict(not_a_path) == "no-evidence", not_a_path


def test_sensitive_path_adds_security_review():  # hardening: risk by path, not intake's rating
    d = TMP / "008-sensitive"
    (d / "round-1").mkdir(parents=True)
    (d / "round-1" / "checks.md").write_text("GATE: PASS\nCOMMIT: abc123\n\n## Summary\n- ok\n")

    def fake_run(cmd, cwd=None, check=True):
        out = {"rev-parse": "abc123\n", "diff": "README.md\0src/lib/payments.ts\0"}.get(cmd[1], "")
        return subprocess.CompletedProcess(cmd, 0, out, "")

    saved = {k: job.CONFIG.get(k) for k in ("sensitive_paths", "sensitive_reviewers")}
    job.CONFIG.update(sensitive_paths=["src/lib/payments.ts"], sensitive_reviewers={"code": "sonnet", "security": "opus"})
    job.run = fake_run
    try:
        j = {"id": "008-sensitive", "issue": 8, "stage": "gate", "round": 1, "round_limit": 3, "pr": 1,
             "worktree": str(TMP), "agents": {"reviewers": {"code": "haiku"}}, "reviews": {}}
        j = job.advance(j, "review")
    finally:
        job.run = REAL_RUN
        job.CONFIG.update(saved)
    assert j["agents"]["reviewers"] == {"code": "sonnet", "security": "opus"}, j["agents"]
    assert set(j["reviews"]) == {"code", "security"}


def test_template_sensitive_paths():  # the shipped defaults catch manifests, lockfiles and env files at any depth
    import fnmatch
    for path, hit in (("package.json", True), ("apps/web/package.json", True), ("pnpm-lock.yaml", True),
                      (".env.local", True), ("src/app/page.tsx", False), ("src/lib/clock.ts", False)):
        assert any(fnmatch.fnmatch(path, p) for p in job.CONFIG["sensitive_paths"]) == hit, path


def test_gate_rejects_new_and_renamed_in_protected_files():  # S1.9: a new CI workflow used to pass
    gate = load_script("gate")
    repo = TMP / "protectedrepo"

    def g(*args):
        run_git(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args])

    run_git(["git", "init", "-q", str(repo)])
    (repo / "docs").mkdir()
    (repo / "docs" / "deploy.yml").write_text("on: push\n")
    (repo / "README.md").write_text("x\n")
    g("add", "-A")
    g("commit", "-q", "-m", "base")
    g("update-ref", f"refs/remotes/origin/{gate.CONFIG['base_branch']}", "HEAD")
    assert gate.protected_changes(repo) == []
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "new.yml").write_text("on: pull_request\n")  # added
    g("mv", "docs/deploy.yml", ".github/workflows/deploy.yml")  # renamed in
    (repo / "README.md").write_text("y\n")  # not protected
    g("add", "-A")
    g("commit", "-q", "-m", "branch")
    hits = gate.protected_changes(repo)
    assert any(h.endswith(".github/workflows/new.yml") for h in hits), hits
    assert any(h.endswith(".github/workflows/deploy.yml") for h in hits), hits
    assert not any("README.md" in h for h in hits), hits


def test_hook_skips_checks_after_a_clean_pass():  # hardening: the Stop hook doesn't repeat a passed run
    gate = load_script("gate")
    repo = TMP / "hookrepo"
    run_git(["git", "init", "-q", str(repo)])
    run_git(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
             "--allow-empty", "-m", "x"])
    assert not gate.passed_on_head(repo)  # no marker yet
    head = gate.clean_head(repo)
    (gate.git_dir(repo) / "factory-checks-passed").write_text(head)
    assert gate.passed_on_head(repo)
    (repo / "new.txt").write_text("uncommitted")
    assert not gate.passed_on_head(repo), "a dirty tree must run the checks again"
    (repo / "new.txt").unlink()
    (gate.git_dir(repo) / "factory-checks-passed").write_text("0" * 40)
    assert not gate.passed_on_head(repo), "a pass on another commit doesn't count"


def test_a_stopped_gate_leaves_no_child_or_lock():  # RM-004: the stop file or the timeout cancels checks.sh
    gate = load_script("gate")
    repo = TMP / "stoprepo"
    run_git(["git", "init", "-q", str(repo)])
    run_git(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
             "--allow-empty", "-m", "x"])
    pid_file = TMP / "gate-child.pid"
    checks = TMP / "slow-checks.sh"  # a check that starts a child of its own and waits on it
    checks.write_text(f'"{Path(sys.executable).as_posix()}" -c "import os, time; '
                      f"open(r'{pid_file}', 'w').write(str(os.getpid())); time.sleep(300)\"\n")
    gate.CHECKS, gate.STOP = checks, TMP / "stop"

    def child():
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text():
                return int(pid_file.read_text())
            time.sleep(0.1)
        raise AssertionError("the check's child never started")

    def lock_free():
        with open(gate.git_dir(repo) / "factory-checks.lock", "a") as f:
            return proc.try_lock(f)  # False while anyone holds it; closing the file lets it go

    got = []
    t = threading.Thread(target=lambda: got.append(_raises(gate.Stopped, gate.run_checks, repo)))
    t.start()
    pid = child()
    gate.STOP.write_text("")
    t.join(20)
    gate.STOP.unlink()
    assert not t.is_alive() and got and "stop file" in got[0], got
    assert gone([pid]), "the check's child outlived the stopped gate"
    assert lock_free(), "the stopped gate still holds the checks lock"

    pid_file.unlink()
    gate.TIMEOUT = 3
    code, log, seconds, _ = gate.run_checks(repo)  # past the time limit: a failed check, not a hang
    assert code == 124 and "ran past" in log and seconds < 20, (code, log, seconds)
    assert gone([child()]), "the check's child outlived the timed-out gate"
    assert lock_free(), "the timed-out gate still holds the checks lock"


def _raises(error, fn, *args):
    try:
        fn(*args)
    except error as e:
        return str(e)
    return None


def test_parallel_reservations_never_overshoot_the_budget():  # RM-004: a lock and one write per reservation
    jobs = HOME / "work" / "test" / "jobs"
    for name in ("001-budget", "002-day", "003-day"):
        (jobs / name).mkdir(parents=True, exist_ok=True)
    row = {"agent": "intake", "cost_usd": 1, "day": "2000-01-01"}  # $1 spent, on another day
    (jobs / "001-budget" / "usage.jsonl").write_text(json.dumps(row) + "\n")
    start = time.time() + 4  # every child loads run first, then all reserve at once

    def reserve(job_id, budget, daily=None):
        return python(
            f"import importlib.machinery as m, importlib.util as u, json\n"
            f"loader = m.SourceFileLoader('run', {str(BIN / 'run')!r})\n"
            f"run = u.module_from_spec(u.spec_from_loader('run', loader)); loader.exec_module(run)\n"
            f"run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET = 5, {daily!r}, None\n"
            f"time.sleep(max(0, {start!r} - time.time()))\n"
            f"try:\n"
            f"    print(json.dumps(run.reserve({{'id': {job_id!r}, 'budget_usd': {budget!r}}}, 'reviewer-x')))\n"
            f"except run.Halt as e:\n"
            f"    print(json.dumps(['halt', str(e)]))\n")

    def results(children):
        out = [json.loads(c.stdout.read()) for c in children]
        for c in children:
            c.wait()
        return out

    # The job has spent $1 of $9: two reviewers at once may hold $8 between them, never $10.
    got = results([reserve("001-budget", 9), reserve("001-budget", 9)])
    assert sorted(usd for _, usd in got) == [3, 5], got
    held = json.loads((jobs / "reservations.json").read_text())
    assert sorted(r["usd"] for r in held.values()) == [3, 5], held
    assert {r["job"] for r in held.values()} == {"001-budget"}, held
    third = results([reserve("001-budget", 9)])[0]
    assert third[0] is None and "holds $8.00 for stages running now" in third[1], third
    # The daily budget counts every job's reservations: two jobs at once may hold $4 of $4 between them.
    (jobs / "reservations.json").unlink()
    got = results([reserve("002-day", 15, 4), reserve("003-day", 15, 4)])
    halted = [g for g in got if g[0] == "halt"]
    assert len(halted) == 1 and "daily budget" in halted[0][1], got
    assert "after the stages running now finish" in halted[0][1], halted  # held, not spent: not tomorrow
    assert [g[1] for g in got if g[0] != "halt"] == [4], got
    # Released when the stage never ran: the room is back, and the file holds nothing.
    loader = importlib.machinery.SourceFileLoader("run", str(BIN / "run"))
    run = importlib.util.module_from_spec(importlib.util.spec_from_loader("run", loader))
    loader.exec_module(run)
    for rid in json.loads((jobs / "reservations.json").read_text()):
        run.release(rid)
    assert json.loads((jobs / "reservations.json").read_text()) == {}


def test_merge_waits_for_ci():  # main requires CI, so job merge must wait for it
    j = {"id": "009-ci", "pr": 9}
    calls = []

    def fake_run(code, out):
        def run(cmd, cwd=None, check=True):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, code, out, "")
        return run

    real_gh = job.GH
    try:
        job.GH = ["stand-in-gh", "--as", "test"]  # every GitHub call goes through GH, as FACTORY_GH sets it
        job.run = fake_run(0, "checks\tpass\nsemgrep\tpass\n")
        assert job.wait_for_ci(j, settle=0) is None
        watched = [c for c in calls if "--watch" in c]
        assert watched and watched[-1][:6] == [*job.GH, "pr", "checks", "9"], calls
        job.run = fake_run(0, '[{"name": "tests", "bucket": "cancel", "link": ""}]')
        # a cancel `gh` exits 0 for still fails; with no GitHub Actions run to re-run, it is a `code` failure (RM-003)
        assert "CI didn't pass on PR #9" in job.wait_for_ci(j, settle=0) and j.pop("ci_class") == "code", j
        job.run = fake_run(1, "checks\tfail\n")
        assert "CI didn't pass on PR #9" in job.wait_for_ci(j, settle=0)
        job.run = fake_run(1, "no checks reported on the 'factory/009-ci' branch")
        assert job.wait_for_ci(j, settle=0) is None  # a repo or branch without CI isn't blocked

        tries = []

        def flaky_gh(*args):
            tries.append(args)
            if len(tries) < 3:
                raise job.Refused("Required status check \"checks\" is expected")
            return ""

        sha = "a" * 40
        job.gh = flaky_gh
        job.merge_when_allowed(j, sha, pause=0)
        assert len(tries) == 3, "merge should retry while a required check is pending"
        assert all(t[-2:] == ("--match-head-commit", sha) for t in tries), tries

        def broken_gh(*args):
            raise job.Refused("Pull request is not mergeable: conflicts")

        job.gh = broken_gh
        try:
            job.merge_when_allowed(j, sha, pause=0)
            raise AssertionError("a non-CI merge failure must not be retried")
        except job.HeadMoved:
            raise AssertionError("a conflict is not a moved head")
        except job.Refused:
            pass

        def moved_gh(*args):
            raise job.Refused("GraphQL: Head branch was modified. Review and try the merge again.")

        job.gh = moved_gh
        try:
            job.merge_when_allowed(j, sha, pause=0)
            raise AssertionError("a moved head must not merge")
        except job.HeadMoved:
            pass
    finally:
        job.run = REAL_RUN
        job.GH = real_gh


def test_ci_settle_comes_from_config():  # job merge passes no settle, so the project's config sets both pauses
    j = {"id": "009-ci", "pr": 9}
    failed = json.dumps([{"name": "tests", "bucket": "fail", "link": "https://x/actions/runs/5/job/6"}])
    calls, sleeps = [], []

    def run(cmd, cwd=None, check=True):  # a check that never started, so wait_for_ci reruns it and pauses again
        calls.append(cmd)
        out = '{"conclusion": "failure", "steps": []}' if "api" in cmd else failed if "--json" in cmd else ""
        return subprocess.CompletedProcess(cmd, 0, out, "")

    real_sleep, real_config = job.time.sleep, job.CONFIG
    try:
        job.run = run
        job.time.sleep = sleeps.append
        job.CONFIG = {k: v for k, v in real_config.items() if k != "ci_settle_seconds"}
        job.wait_for_ci(j)
        assert any("rerun" in c for c in calls), calls
        assert sleeps == [20, 20], sleeps
        sleeps.clear()
        job.CONFIG = {**real_config, "ci_settle_seconds": 0}
        job.wait_for_ci(j)
        assert sleeps == [0, 0], sleeps
    finally:
        job.time.sleep, job.CONFIG, job.run = real_sleep, real_config, REAL_RUN


def test_posted_text_is_scrubbed():
    os.environ["GH_TOKEN"] = "plain-secret-value"
    try:
        out = job.publishable({"worktree": "/w/001-x"}, "plain-secret-value ghp_abcdefgh12345678 /w/001-x/a.ts @team", 500)
    finally:
        del os.environ["GH_TOKEN"]
    assert out == "[secret] [secret] ./a.ts @\u200bteam", out
    assert job.publishable({}, "x" * 20, 5) == "[cut]\nxxxxx"
    wt = {"worktree": "E:/work/001-x"}
    for printed in ["/e/work/001-x/a.ts", "e:/Work/001-x/a.ts", "E:\\\\work\\\\001-x/a.ts", "/mnt/e/work/001-x/a.ts"]:
        assert job.publishable(wt, printed, 500) == "./a.ts", (printed, job.publishable(wt, printed, 500))
    assert job.publishable({}, "D:\\Users\\someone\\x /home/other/y", 500) == "D:\\Users\\[user]\\x /home/[user]/y"
    assert job.publishable({}, "a\x00b\x1bc\td", 500) == "abc\td"
    assert job.fenced("~~~~~\nout").startswith("~~~~~~\n")


def test_no_hand_merge_hook():
    hook = ROOT / ".claude" / "hooks" / "no-hand-merge.py"

    def blocked(command):
        res = subprocess.run([sys.executable, str(hook)], input=json.dumps({"tool_input": {"command": command}}),
                             capture_output=True, text=True)
        return res.returncode == 2

    for command in ("gh pr merge 27 --merge", "gh pr view 27 && gh pr merge 27", "gh  pr   merge 3",
                    "gh.exe pr merge 3", "python -c \"run(['gh', 'pr', 'merge', '3'])\"",
                    "gh api -X PUT repos/o/r/pulls/27/merge"):
        assert blocked(command), command
    for command in ("factory/bin/job merge 004-x", "gh pr view 27", "git merge --no-edit origin/main",
                    "gh pr list --search merged"):
        assert not blocked(command), command


def test_one_dev_server_per_review():  # fix 7: one shared server, stopped with its children
    j = {"id": "990-devserver", "worktree": str(TMP), "agents": {"reviewers": {"code": "haiku", "ux": "sonnet", "ui": "haiku"}}}
    (TMP / j["id"]).mkdir()
    port = job.port(j, 1)
    assert not proc.listening(port), f"something already listens on {port}"
    saved = job.CONFIG.get("dev_server")
    job.CONFIG["dev_server"] = [sys.executable, "-m", "http.server", "{port}"]  # stands in for the project's server
    try:
        job.start_dev_server(j)
        first = proc.listening(port)
        assert first, "no dev server after start_dev_server"
        job.start_dev_server(j)  # the second reviewer, or a resume: no second server
        assert proc.listening(port) == first
    finally:
        job.CONFIG["dev_server"] = saved
    stopped = proc.stop_port(port)
    assert gone(port=port), "the dev server is still listening after stop_port"
    assert gone(stopped), f"still alive after stop_port: {stopped}"


def test_no_dev_server_without_config():
    j = {"id": "991-nodev", "worktree": str(TMP), "agents": {"reviewers": {"ui": "haiku"}}}
    saved = job.CONFIG.pop("dev_server", None)
    try:
        job.start_dev_server(j)  # returns at once, starts nothing
        assert not proc.listening(job.port(j, 1))
    finally:
        if saved is not None:
            job.CONFIG["dev_server"] = saved


def test_cleanup_stops_builder_port_without_dev_server():  # the builder's AGENTS.md server is not config dev_server
    j = {"id": "987-builderport", "worktree": str(TMP / "wt" / "987-builderport"), "branch": "factory/987-builderport"}
    port = job.port(j, 0)
    assert not proc.listening(port), f"something already listens on {port}"
    saved = job.CONFIG.pop("dev_server", None)
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    job.run = lambda cmd, cwd=None, check=True: subprocess.CompletedProcess(cmd, 0, "", "")  # no real git
    try:
        for _ in range(50):
            if proc.listening(port):
                break
            time.sleep(0.2)
        assert proc.listening(port), "the stand-in builder server did not start"
        job.remove_worktree(j)
        assert gone(port=port), "the builder's server still listens after remove_worktree"
    finally:
        job.run = REAL_RUN
        server.kill()
        if saved is not None:
            job.CONFIG["dev_server"] = saved


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)")
    print("all passed")
