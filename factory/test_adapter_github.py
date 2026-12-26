"""The github-actions deploy adapter (RM-016) against a stand-in gh that gives recorded replies.

Run from anywhere: python factory/test_adapter_github.py
Needs no git, GitHub access, network or model.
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

SHA = "0123456789abcdef0123456789abcdef01234567"
RID = "20261206021500-0123456789ab"
AT = "2026-12-06T02:16:02Z"  # dispatched_at
DIGEST = "sha256:" + "ab" * 32
LIVE_AT = "2026-12-06T02:18:30Z"  # when the deployment was made
NONE_YET = {"state": "pending", "run_id": None, "sha": None, "digest": None}

# Records each call, then answers it with the next reply: {"out", "code", "err", "sleep", "child", "flood"}. child starts
# CHILD, which shares gh's output; flood names the stream that gets 8 MB before the sleep.
FAKE_GH = r"""
import json, os, subprocess, sys, time
from pathlib import Path
here = Path(sys.argv[1])
calls = here / "calls.jsonl"
n = len(calls.read_text(encoding="utf-8").splitlines()) if calls.exists() else 0
with calls.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"args": sys.argv[2:], "cwd": os.getcwd(), "stdin": sys.stdin.read()}) + "\n")
reply = json.loads((here / "replies.json").read_text(encoding="utf-8"))[n]
if reply.get("child"):
    subprocess.Popen([sys.executable, str(here / "child.py"), str(here)], cwd=here.parent)
if reply.get("flood"):
    getattr(sys, reply["flood"]).buffer.write(b"x" * (8 << 20))
    getattr(sys, reply["flood"]).flush()
time.sleep(reply.get("sleep", 0))
sys.stdout.buffer.write(reply.get("out", "").encode("utf-8", "surrogateescape"))
sys.stderr.buffer.write(reply.get("err", "").encode("utf-8"))
sys.exit(reply.get("code", 0))
"""

# Adds to the file `beat` ten times a second, for 30 seconds or until the file `stop` is there.
CHILD = r"""
import sys, time
from pathlib import Path
here, ends = Path(sys.argv[1]), time.monotonic() + 30
while time.monotonic() < ends and not (here / "stop").exists():
    with (here / "beat").open("a") as f:
        f.write(".")
    time.sleep(0.1)
"""


def reply(data):
    return {"out": json.dumps(data)}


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
    return {"databaseId": 456, "displayTitle": f"deploy {RID}", "status": "in_progress", "conclusion": "",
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
                      "-f", f"release_id={RID}", "-f", "action=deploy"]], calls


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
    titles = ["deploy", "deploy 20261206021500-0123456789ac", f"deploy 1{RID}", f"deploy {RID}c"]
    got = read([reply([run(databaseId=n + 1, displayTitle=t) for n, t in enumerate(titles)])], status)
    assert got == NONE_YET, got
    for title in (RID, f"release-{RID}", f"Deploy [{RID}] to staging"):
        got = read([reply([run(displayTitle=title)])], status)
        assert got["run_id"] == 456, title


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
    done = run(status="completed", conclusion="success")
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
        (got,), _ = ask([{"sleep": 30}], act, timeout=3)
        assert isinstance(got, AdapterError) and str(got) == "timeout", got
        assert time.monotonic() - start < 20, "the call was waited for"
    assert adapter_github.TIMEOUT == 60


def test_a_timeout_stops_what_gh_started_too():
    """A child of gh shares its output, so waiting for the end of that output waits for the child."""
    def stopped(a):
        beat = a.repo.parent / "beat"
        time.sleep(1)
        size = beat.stat().st_size
        time.sleep(1)
        return beat.stat().st_size == size

    start = time.monotonic()
    (got, quiet), _ = ask([{"child": True, "sleep": 30}], status, stopped, timeout=6)
    assert isinstance(got, AdapterError) and str(got) == "timeout", got
    assert time.monotonic() - start < 20, "the call waited for gh's child"
    assert quiet, "gh's child is still running"


def test_a_child_gh_leaves_behind_does_not_hold_up_the_reply():
    start = time.monotonic()
    (got,), _ = ask([{**reply([run()]), "child": True}], status)
    assert got["run_id"] == 456, got
    assert time.monotonic() - start < 20, "the call waited for gh's child"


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


def test_a_full_run_list_is_not_an_answer():
    full = [run(databaseId=n + 1, displayTitle="x") for n in range(200)]
    (got,), _ = ask([reply(full)], status)
    refused(got, "200 runs")


def test_rollback_is_the_same_dispatch_tagged_as_a_rollback():
    (got, _), calls = ask([{"out": ""}, {"out": ""}], lambda a: a.rollback("staging", SHA, RID, AT), deploy)
    assert got == {"run_id": None}, got
    assert calls[0][-1] == "action=rollback" and calls[0][:-1] == calls[1][:-1], calls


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
    for stream in ("stdout", "stderr"):
        start = time.monotonic()
        tracemalloc.start()
        try:
            (got,), _ = ask([{"flood": stream, "sleep": 30}], status)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        refused(got, "64 KB")
        assert time.monotonic() - start < 20, "gh was not stopped at the cap"
        assert peak < 1 << 20, f"{peak} bytes in memory for a reply on {stream}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name, flush=True)
    print("all passed")
