"""The github-actions deploy adapter (RM-016) against a stand-in gh that gives recorded replies.

Run from anywhere: python factory/test_adapter_github.py
Needs git, but no GitHub access, network or model.
"""

import json
import os
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import adapter_github  # noqa: E402
import proc  # noqa: E402
from adapter_github import AdapterError  # noqa: E402
from testgit import run_git  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"
RID = "20261206021500-0123456789ab"
AT = "2026-12-06T02:16:02Z"  # dispatched_at
TAG = f"{RID}.staging.20261206T021602Z.deploy"  # the release_id input of that deploy, which the run's title repeats
DIGEST = "sha256:" + "ab" * 32
LIVE_AT = "2026-12-06T02:18:30Z"  # when the deployment was made
NONE_YET = {"state": "pending", "run_id": None, "sha": None, "digest": None}

# Records each call, then answers it with the next reply: {"out", "code", "err", "sleep", "child", "flood"}. child starts
# CHILD, which shares gh's output, and waits for its first beat; an "orphan" is started by a process that is gone by
# then. flood names the stream that gets 8 MB before the sleep. While it sleeps, gh adds to `gh.beat`.
FAKE_GH = r"""
import json, os, subprocess, sys, time
from pathlib import Path
here = Path(sys.argv[1])
calls = here / "calls.jsonl"
n = len(calls.read_text(encoding="utf-8").splitlines()) if calls.exists() else 0
call = {"args": sys.argv[2:], "cwd": os.getcwd(), "stdin": sys.stdin.read(),
        "repo": [os.environ.get("GH_REPO"), os.environ.get("GIT_DIR")]}
with calls.open("a", encoding="utf-8") as f:
    f.write(json.dumps(call) + "\n")
reply = json.loads((here / "replies.json").read_text(encoding="utf-8"))[n]
if reply.get("child"):
    child = [sys.executable, str(here / "child.py"), str(here)]
    if reply["child"] == "orphan":
        child = [sys.executable, "-I", "-c", "import subprocess, sys; subprocess.Popen(sys.argv[1:])", *child]
    p = subprocess.Popen(child, cwd=here.parent)
    if reply["child"] == "orphan":
        p.wait()
    while not (here / "child.beat").exists():
        time.sleep(0.05)
if reply.get("flood"):
    getattr(sys, reply["flood"]).buffer.write(b"x" * (8 << 20))
    getattr(sys, reply["flood"]).flush()
ends = time.monotonic() + reply.get("sleep", 0)
while time.monotonic() < ends and not (here / "stop").exists():
    with (here / "gh.beat").open("a") as f:
        f.write(".")
    time.sleep(0.1)
sys.stdout.buffer.write(reply.get("out", "").encode("utf-8", "surrogateescape"))
sys.stderr.buffer.write(reply.get("err", "").encode("utf-8"))
sys.exit(reply.get("code", 0))
"""

# Adds to the file `child.beat` ten times a second, for a minute or until the file `stop` is there.
CHILD = r"""
import sys, time
from pathlib import Path
here, ends = Path(sys.argv[1]), time.monotonic() + 60
while time.monotonic() < ends and not (here / "stop").exists():
    with (here / "child.beat").open("a") as f:
        f.write(".")
    time.sleep(0.1)
"""


def reply(data):
    return {"out": json.dumps(data)}


def survivors(a):
    """Of the last gh and its child, which ran at all and which still run a second after the call."""
    time.sleep(1)
    was = {f: f.stat().st_size for f in a.repo.parent.glob("*.beat")}
    time.sleep(1)
    return {f.stem for f in was}, {f.stem for f in was if f.stat().st_size > was[f]}


def ask(replies, *acts, timeout=60):
    """Run each act(adapter) in turn against a stand-in gh that gives these replies in order. Returns what each act
    returned, or the AdapterError it raised, and the arguments of every gh call. Every reply must be used."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:  # Windows: a stopped gh holds its folder a moment
        d = Path(d)
        (d / "repo" / ".git").mkdir(parents=True)
        (d / "gh.py").write_text(FAKE_GH, encoding="utf-8")
        (d / "child.py").write_text(CHILD, encoding="utf-8")
        (d / "replies.json").write_text(json.dumps(replies), encoding="utf-8")
        was = adapter_github.GH, adapter_github.TIMEOUT
        adapter_github.GH, adapter_github.TIMEOUT = [sys.executable, str(d / "gh.py"), str(d)], timeout
        got = []
        try:
            for act in acts:
                try:
                    got.append(act(adapter_github.Adapter(d / "repo", "deploy.yml", "main")))
                except AdapterError as e:
                    got.append(e)
        finally:
            adapter_github.GH, adapter_github.TIMEOUT = was
            (d / "stop").touch()
        log = d / "calls.jsonl"
        calls = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        assert len(calls) == len(replies), f"{len(calls)} gh calls for {len(replies)} replies: {calls}"
        assert all(Path(c["cwd"]).resolve() == (d / "repo").resolve() for c in calls), calls
        assert all(c["stdin"] == "" for c in calls), calls
        assert all(c["repo"] == [None, str(d / "repo" / ".git")] for c in calls), calls
    return got, [c["args"] for c in calls]


class Recorded(adapter_github.Adapter):
    def __init__(self, replies):  # no clone: this one never starts a gh
        self.workflow, self.base, self.replies = "deploy.yml", "main", list(replies)

    def _gh(self, *args):
        return self.replies.pop(0)["out"].encode("utf-8", "surrogateescape")


def read(replies, act):
    """What act(adapter) returned or raised, as ask() but without a process per call: for the tables of replies."""
    a = Recorded(replies)
    try:
        got = act(a)
    except AdapterError as e:
        got = e
    assert not a.replies, f"{len(a.replies)} replies were not read"
    return got


def refused(got, reason):
    assert isinstance(got, AdapterError) and reason in str(got), f"{got!r} is not an AdapterError with {reason!r}"


def run(**changes):
    """One row of `gh run list`."""
    return {"databaseId": 456, "displayTitle": f"deploy {TAG}", "status": "in_progress", "conclusion": "",
            "createdAt": "2026-12-06T02:17:05Z", **changes}


def deployed(state="success", **changes):
    """The two replies current() reads: the newest deployment and its newest status."""
    row = {"id": 9, "sha": SHA, "environment": "staging", "created_at": LIVE_AT, "payload": {"digest": DIGEST}, **changes}
    return [reply([row]), reply([{"id": 31, "state": state, "created_at": "2026-12-06T02:19:00Z"}])]


def deploy(a):
    return a.deploy("staging", SHA, RID, AT)


def current(a):
    return a.current("staging")


def status(a):
    return a.status("staging", RID, AT)


def test_deploy_dispatches_the_projects_workflow():
    (got,), calls = ask([{"out": ""}], deploy)
    assert got == {"run_id": None}, got
    assert calls == [["workflow", "run", "deploy.yml", "--ref", "main", "-f", f"sha={SHA}", "-f", "environment=staging",
                      "-f", f"release_id={TAG}", "-f", "action=deploy"]], calls


def test_no_run_yet_is_pending_until_the_run_is_listed():
    (first, second), calls = ask([reply([]), reply([run()])], status, status)
    assert first == NONE_YET, first
    assert second == {**NONE_YET, "state": "running", "run_id": 456}, second
    assert calls[0] == ["run", "list", "--workflow", "deploy.yml", "--event", "workflow_dispatch", "--created", f">={AT}",
                        "--limit", "200", "--json", "databaseId,displayTitle,status,conclusion,createdAt"], calls


def test_two_runs_with_one_release_id_are_a_duplicate():
    (got,), _ = ask([reply([run(), run(databaseId=457)])], status)
    assert isinstance(got, AdapterError) and str(got) == "duplicate", got


def test_a_run_created_before_the_dispatch_is_ignored():
    old = run(databaseId=1, status="completed", conclusion="success", createdAt="2026-12-06T02:16:01Z")
    (alone, both), _ = ask([reply([old]), reply([run(), old])], status, status)
    assert alone == NONE_YET, alone
    assert both["run_id"] == 456 and both["state"] == "running", both
    (edge,), _ = ask([reply([run(createdAt=AT)])], status)
    assert edge["run_id"] == 456, "a run created at dispatched_at itself is this dispatch's"


def test_only_the_exact_release_id_matches():
    titles = ["deploy", f"deploy {TAG.replace('9ab.', '9ac.')}", f"deploy 1{TAG}", f"deploy {RID}c",
              f"deploy {TAG.replace('9ab.', '9abc.')}"]
    got = read([reply([run(databaseId=n + 1, displayTitle=t) for n, t in enumerate(titles)])], status)
    assert got == NONE_YET, got
    for title in (TAG, f"release-{TAG}", f"Deploy [{TAG}] to staging"):
        got = read([reply([run(displayTitle=title)])], status)
        assert got["run_id"] == 456, title


ROLLBACK_AT = "2026-12-06T02:16:40Z"  # sent at 02:17:40, less the 60 seconds for clock skew: before the deploy's run
ROLLBACK = run(databaseId=457, displayTitle=f"deploy {RID}.staging.20261206T021640Z.rollback",
               createdAt="2026-12-06T02:17:45Z")


def rolled_back(a):
    return a.status("staging", RID, ROLLBACK_AT)


def test_a_rollback_is_not_mistaken_for_the_deploy_before_it():
    """They share a release id, and the deploy's run may be younger than the rollback's dispatched_at."""
    for state in ({"status": "completed", "conclusion": "failure"}, {"status": "completed", "conclusion": "success"}, {}):
        got = read([reply([run(**state)])], rolled_back)
        assert got == NONE_YET, (state, got)
        got = read([reply([ROLLBACK, run(**state)])], rolled_back)
        assert got == {**NONE_YET, "state": "running", "run_id": 457}, (state, got)
    got = read([reply([ROLLBACK, run(status="completed", conclusion="failure")])], status)
    assert got == {**NONE_YET, "state": "failure", "run_id": 456}, "the deploy can still be asked about"


def test_one_environment_is_not_mistaken_for_another():
    canary = run(databaseId=458, displayTitle=TAG.replace("staging", "canary"))
    earlier = {**canary, "displayTitle": canary["displayTitle"].replace("T0216", "T0215")}
    for listed, state in (([run()], NONE_YET), ([run(), earlier], NONE_YET),
                          ([canary, run()], {**NONE_YET, "state": "running", "run_id": 458})):
        got = read([reply(listed)], lambda a: a.status("canary", RID, AT))
        assert got == state, got


def test_a_second_try_is_a_duplicate_once_both_are_listed():
    """After the grace period the caller sends the same deploy again; the first one's run may still appear."""
    again = run(databaseId=459, displayTitle=TAG.replace("T0216", "T0221"), createdAt="2026-12-06T02:22:05Z")
    first = run(createdAt="2026-12-06T02:22:03Z")

    def second(a):
        return a.status("staging", RID, AT.replace(":16:", ":21:"))

    got = read([reply([first])], second)
    assert got == NONE_YET, got
    for act in (second, status):
        got = read([reply([again, first])], act)
        assert isinstance(got, AdapterError) and str(got) == "duplicate", got


def test_a_run_of_the_release_that_does_not_say_which_it_is_is_refused():
    """A person started it by hand, or the workflow's run-name cuts the release_id input short."""
    for title in (RID, f"deploy {RID} to staging", TAG[:-7], TAG + "ment", TAG.replace("staging", "Staging")):
        got = read([reply([run(databaseId=1, displayTitle=title)])], status)
        refused(got, "does not say which")
        got = read([reply([run(databaseId=1, displayTitle=title), run()])], status)
        assert isinstance(got, AdapterError) and str(got) == "duplicate", (title, got)


def test_status_finds_what_deploy_and_rollback_sent():
    for name in ("deploy", "rollback"):
        _, (sent,) = ask([{"out": ""}], lambda a: getattr(a, name)("canary-2", SHA, RID, AT))
        given = next(x for x in sent if x.startswith("release_id=")).removeprefix("release_id=")
        assert set(given) <= set("0123456789abcdefghijklmnopqrstuvwxyzTZ.-"), "not safe in a file, image or shell word"
        got = read([reply([run(displayTitle=f"Release {given}")])], lambda a: a.status("canary-2", RID, AT))
        assert got["run_id"] == 456, (given, got)


def test_every_conclusion_but_success_is_a_failure():
    for conclusion in ("cancelled", "timed_out", "failure", "action_required", "startup_failure", "stale", "skipped",
                       "neutral", "", "something-new", None):
        got = read([reply([run(status="completed", conclusion=conclusion)])], status)
        assert got == {**NONE_YET, "state": "failure", "run_id": 456}, (conclusion, got)
    got = read([reply([run(status="completed", conclusion="success")]), *deployed()], status)
    assert got["state"] == "success" and got["run_id"] == 456, got


def test_an_unfinished_run_is_running():
    """Whatever its conclusion says: only a completed run has one."""
    for state in ("queued", "requested", "waiting", "pending", "in_progress"):
        for conclusion in ("", None, "success", "failure"):
            got = read([reply([run(status=state, conclusion=conclusion)])], status)
            assert got == {**NONE_YET, "state": "running", "run_id": 456}, (state, conclusion, got)


def test_every_call_acts_on_the_environment_it_is_given():
    done = run(status="completed", conclusion="success", displayTitle=TAG.replace("staging", "canary"))
    got, calls = ask([{"out": ""}, {"out": ""}, *deployed(), reply([done]), *deployed()],
                     lambda a: a.deploy("canary", SHA, RID, AT), lambda a: a.rollback("canary", SHA, RID, AT),
                     lambda a: a.current("canary"), lambda a: a.status("canary", RID, AT))
    assert got[3]["state"] == "success", got
    assert "environment=canary" in calls[0] and "environment=canary" in calls[1], calls
    newest = ["api", "repos/{owner}/{repo}/deployments?environment=canary&per_page=1"]
    assert calls[2] == newest and calls[5] == newest, calls


def test_a_hung_gh_is_a_timeout():
    for act in (deploy, status):
        start = time.monotonic()
        (got,), _ = ask([{"sleep": 60}], act, timeout=10)
        assert isinstance(got, AdapterError) and str(got) == "timeout", got
        assert time.monotonic() - start < 50, "the call was waited for"
    assert adapter_github.TIMEOUT == 60


def test_a_timeout_stops_what_gh_started_too():
    """A child of gh shares its output, so waiting for the end of that output waits for the child."""
    for child in ("own", "orphan"):
        start = time.monotonic()
        (got, (ran, left)), _ = ask([{"child": child, "sleep": 60}], status, survivors, timeout=20)
        assert isinstance(got, AdapterError) and str(got) == "timeout", got
        assert time.monotonic() - start < 50, "the call waited for gh's child"
        assert ran == {"gh", "child"} and not left, f"{ran} ran and {left} still run ({child})"


def test_a_child_gh_leaves_behind_is_stopped_and_does_not_hold_up_the_reply():
    """It could go on writing to gh's output, which nothing reads or measures any more."""
    for child in ("own", "orphan"):
        start = time.monotonic()
        (got, (ran, left)), _ = ask([{**reply([run()]), "child": child}], status, survivors)
        assert got["run_id"] == 456, got
        assert time.monotonic() - start < 50, "the call waited for gh's child"
        assert ran == {"child"} and not left, f"{ran} ran and {left} still run ({child})"


def test_gh_gets_no_input():
    """A gh that asks a question reads end-of-file, not the operator's keyboard."""
    with tempfile.TemporaryFile() as typed:
        typed.write(b"y\n")
        typed.seek(0)
        was = os.dup(0)
        os.dup2(typed.fileno(), 0)
        try:
            ask([reply([])], status)  # ask() checks that nothing was read
        finally:
            os.dup2(was, 0)
            os.close(was)


def test_a_failed_or_missing_gh_is_an_error():
    for act in (deploy, status):
        (got,), _ = ask([{"code": 1, "err": "HTTP 403: Resource not\naccessible"}], act)
        refused(got, "exited 1: HTTP 403: Resource not accessible")

    def no_gh(a):
        adapter_github.GH = ["no-such-gh-program"]  # ask() puts it back
        return status(a)

    def no_temp_folder(a):
        was, tempfile.tempdir = tempfile.tempdir, str(a.repo / "missing")
        try:
            return status(a)
        finally:
            tempfile.tempdir = was

    for act in (no_gh, no_temp_folder):
        (got,), _ = ask([], act)
        refused(got, "did not start (FileNotFoundError)")


def test_the_reason_holds_no_control_characters_and_is_short():
    """It is printed on the operator's terminal and stored, and gh's stderr repeats what GitHub said."""
    err = "HTTP 422\x1b]0;owned\x07\x1b[2J\x1b[1;31mGREEN\x1b[0m \x00\x08\x7f\u009b\u202e\u2028x"
    (got, long), _ = ask([{"code": 1, "err": err}, {"code": 1, "err": "x" * 300}], status, status)
    assert str(got) == "`gh run list` exited 1: HTTP 422 ]0;owned [2J [1;31mGREEN [0m x", got
    assert str(long) == "`gh run list` exited 1: " + "x" * 200, long


def test_a_batch_file_gh_is_refused():
    """Windows: cmd.exe reads the & and > in status()'s and current()'s arguments, so a deploy sent through one could
    never be watched."""
    if not proc.WINDOWS:
        return
    for name in ("gh.cmd", "gh.BAT"):
        def batch(a, name=name):
            (a.repo.parent / name).write_text("@echo ran> ..\\ran.txt\r\n", encoding="utf-8")
            adapter_github.GH = [str(a.repo.parent / name)]  # ask() puts it back
            try:
                return deploy(a)
            finally:
                assert not (a.repo.parent / "ran.txt").exists(), "the batch file ran"
        (got,), _ = ask([], batch)
        refused(got, "batch file")


def test_a_bad_argument_never_reaches_gh():
    bad = [(lambda a, v=v: a.deploy(*v)) for v in [
        ("Staging", SHA, RID, AT), ("staging&x=1", SHA, RID, AT), ("staging", SHA[:12], RID, AT),
        ("staging", SHA + "\n", RID, AT), ("staging", SHA, "release-1", AT), ("staging", SHA, RID, None),
        ("staging", SHA, RID, "2026-12-06 02:16:02")]]
    bad += [(lambda a, v=v: a.status(*v)) for v in [
        ("", RID, AT), ("staging", None, AT), ("staging", RID, "now")]]
    bad += [lambda a: a.rollback("staging", "main", RID, AT), lambda a: a.current("staging&per_page=100")]
    got, calls = ask([], *bad)
    assert calls == []
    for e in got:
        refused(e, "bad ")


def test_an_adapter_needs_a_clone_a_workflow_and_a_branch():
    """gh run anywhere but the clone would dispatch in the repo of whatever folder that is."""
    def made(repo, workflow="deploy.yml", base="main"):
        try:
            return adapter_github.Adapter(repo, workflow, base)
        except AdapterError as e:
            return e

    was = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
        d = Path(d).resolve()
        clone = d / "clone"
        (clone / ".git").mkdir(parents=True)
        (clone / "sub").mkdir()
        os.chdir(clone)  # the engine's own folder is a clone too, so a relative or empty path would find one
        try:
            for repo in (None, "", ".", Path(""), "../clone", 0, True, b"", [str(clone)], d, clone / "sub", d / "missing",
                         str(clone) + "\0"):
                refused(made(repo), "bad repo")
            for repo in (clone, str(clone)):
                assert isinstance(made(repo), adapter_github.Adapter), repo
            (clone / ".git").rmdir()
            (clone / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")  # as in a git worktree
            assert isinstance(made(clone), adapter_github.Adapter)
            for workflow in ("deploy", "../deploy.yml", "a/b.yml", None):
                refused(made(clone, workflow=workflow), "bad workflow")
            for base in (None, 7, True, ["main"], "", "ma\0in", "main\n", "main\n-f\naction=deploy", "--repo=other/repo",
                         "a b", "main&calc", "/main", "main/"):
                refused(made(clone, base=base), "bad base")
            for base in ("main", "release/1.2", "feature_x-y"):
                assert isinstance(made(clone, base=base), adapter_github.Adapter), base
        finally:
            os.chdir(was)


def test_gh_is_kept_to_the_clone():
    """gh takes its repository from GH_REPO, or asks git, which has variables of its own and looks in every folder above
    one that is not a repository. Here git stands in for gh."""
    def asked(repo, *args):
        try:
            return adapter_github.Adapter(repo, "deploy.yml", "main")._gh(*args).decode().split()
        except AdapterError as e:
            return e

    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "GH_REPO"}
    was_env, was_gh = dict(os.environ), adapter_github.GH
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        d = Path(d).resolve()
        ours, other = "https://github.com/your-org/ours.git", "https://github.com/your-org/other.git"
        for name, url in (("ours", ours), ("other", other)):
            run_git(["git", "init", "-q", d / name], env=clean)
            run_git(["git", "remote", "add", "origin", url], cwd=d / name, env=clean)
        me = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
        run_git(["git", *me, "commit", "-q", "--allow-empty", "-m", "x"], cwd=d / "ours", env=clean)
        run_git(["git", "worktree", "add", "-q", d / "tree"], cwd=d / "ours", env=clean)
        (d / "ours" / "inner" / ".git").mkdir(parents=True)
        there = d / "other" / ".git"
        try:
            os.environ.update(  # each of these alone would send gh to the other repository
                GH_REPO="your-org/other", GIT_DIR=str(there), GIT_COMMON_DIR=str(there), GIT_CONFIG=str(there / "config"),
                GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="remote.origin.url", GIT_CONFIG_VALUE_0=other,
                GIT_CONFIG_PARAMETERS=f"'remote.origin.url={other}'")
            ask([reply([])], status)  # ask() checks GH_REPO, which git does not read
            adapter_github.GH = ["git"]
            for name in ("ours", "tree"):  # a clone, and a git worktree, where .git is a file
                got = asked(d / name, "config", "--get-all", "remote.origin.url")
                assert got == [ours], (name, got)
            refused(asked(d / "ours" / "inner", "remote", "-v"), "not a git repository")
        finally:
            adapter_github.GH = was_gh
            os.environ.clear()
            os.environ.update(was_env)


def test_a_full_run_list_is_not_an_answer():
    full = [run(databaseId=n + 1, displayTitle="x") for n in range(200)]
    (got,), _ = ask([reply(full)], status)
    refused(got, "200 runs")


def test_rollback_is_the_same_dispatch_tagged_as_a_rollback():
    (got, _), calls = ask([{"out": ""}, {"out": ""}], lambda a: a.rollback("staging", SHA, RID, AT), deploy)
    assert got == {"run_id": None}, got
    assert calls[0][-1] == "action=rollback" and calls[0][-3] == f"release_id={TAG[:-6]}rollback", calls
    assert [x.replace("rollback", "deploy") for x in calls[0]] == calls[1], calls


def test_current_reads_the_newest_deployment_and_its_newest_status():
    (got,), calls = ask(deployed(), current)
    assert got == {"sha": SHA, "digest": DIGEST, "at": LIVE_AT}, got
    assert calls == [["api", "repos/{owner}/{repo}/deployments?environment=staging&per_page=1"],
                     ["api", "repos/{owner}/{repo}/deployments/9/statuses?per_page=1"]], calls


def test_a_deployment_without_a_digest_has_none():
    for payload in ({}, {"digest": None}, {"note": "x"}, "", None):
        got = read(deployed(payload=payload), current)
        assert got == {"sha": SHA, "digest": None, "at": LIVE_AT}, (payload, got)


def test_current_counts_only_a_success():
    for state in ("inactive", "failure", "error", "in_progress", "queued", "pending", "Success", None):
        got = read(deployed(state), current)
        refused(got, "not a success")
    got = read([deployed()[0], reply([])], current)
    refused(got, "not a success")
    got = read([reply([])], current)
    refused(got, "no deployment")


def test_a_successful_run_reports_what_was_deployed():
    """The run's own head is the base branch's tip, so the sha comes from the deployment."""
    other = "f" * 40
    done = run(status="completed", conclusion="success")
    (got,), calls = ask([reply([done]), *deployed(sha=other)], status)
    assert got == {"state": "success", "run_id": 456, "sha": other, "digest": DIGEST}, got
    assert [c[0] for c in calls] == ["run", "api", "api"], calls
    (got,), _ = ask([reply([done]), *deployed("in_progress")], status)
    refused(got, "not a success")


def test_a_deployment_older_than_the_run_is_not_the_runs():
    done = run(status="completed", conclusion="success")
    (got,), _ = ask([reply([done]), *deployed(created_at="2026-12-06T02:17:04Z")], status)
    refused(got, "made no deployment")
    (got,), _ = ask([reply([done]), *deployed(created_at=done["createdAt"])], status)
    assert got["sha"] == SHA, got


def test_a_malformed_deployment_is_refused():
    for field, kind, values in [
            ("sha", "sha", [SHA[:39], SHA.upper(), SHA + "\n", "main", 7, None]),
            ("payload", "digest", [{"digest": v} for v in (DIGEST[7:], DIGEST[:-1], "sha512:" + "ab" * 64, DIGEST + " ",
                                                           "", 0, [])]),
            ("payload", "payload", [json.dumps({"digest": DIGEST}), [], 5]),
            ("created_at", "time", ["yesterday", LIVE_AT[:-1] + "+01:00", 0, None])]:
        for value in values:
            got = read(deployed(**{field: value}), current)
            refused(got, f"bad {kind}")
    for value in ("9", "9/../../x", True, 0, -1, 1.5, None):
        got = read(deployed(id=value)[:1], current)
        refused(got, "bad deployment id")


def test_a_malformed_run_is_refused():
    for change, kind in [({"databaseId": v}, "run id") for v in ("456", True, 0, None)] + [
            ({"createdAt": v}, "time") for v in ("2026-12-06T02:17:05.123Z", "", None)] + [
            ({"displayTitle": v}, "title") for v in (None, 5, [RID])] + [
            ({"status": v}, "run status") for v in ("COMPLETED", "", None, ["queued"])] + [
            ({"status": "completed", "conclusion": v}, "conclusion") for v in (["success"], 1, {})]:
        got = read([reply([run(**change)])], status)
        refused(got, f"bad {kind}")


def test_a_reply_that_is_not_the_expected_json_is_refused():
    deep = "[" * 60000  # json.loads raises RecursionError, not ValueError
    for out in ("", "not json", "{}", "null", "[1]", '["x"]', '[{"id": 9}', "\udcff\udcfe", deep):
        for act in (status, current):
            got = read([{"out": out}], act)
            refused(got, "did not print")


def test_a_reply_over_64_kb_is_refused():
    pad = 64 * 1024 - len(json.dumps([run(note="")]))
    (at_the_cap, over), _ = ask([reply([run(note="x" * pad)]), reply([run(note="x" * (pad + 1))])], status, status)
    assert at_the_cap["run_id"] == 456, at_the_cap
    refused(over, "64 KB")
    (got,), _ = ask(deployed(payload={"digest": DIGEST, "note": "x" * 65536})[:1], current)
    refused(got, "64 KB")


def test_the_64_kb_cap_stops_gh_and_bounds_what_is_read():
    """gh and its child would go on for a minute, and the timeout is longer: only the cap can have stopped them."""
    for stream in ("stdout", "stderr"):
        tracemalloc.start()
        try:
            (got, (ran, left)), _ = ask([{"flood": stream, "sleep": 60, "child": "own"}], status, survivors, timeout=300)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        refused(got, "64 KB")
        assert "child" in ran and not left, f"{ran} ran and {left} still run after the cap"
        assert peak < 1 << 20, f"{peak} bytes in memory for a reply on {stream}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name, flush=True)
    print("all passed")
