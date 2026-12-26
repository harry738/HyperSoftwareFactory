"""The github-actions deploy adapter (RM-016) against a stand-in gh that gives recorded replies.

Run from anywhere: python factory/test_adapter_github.py
Needs no git, GitHub access, network or model.
"""

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import adapter_github  # noqa: E402
from adapter_github import AdapterError  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"
RID = "20261206021500-0123456789ab"
AT = "2026-12-06T02:16:02Z"  # dispatched_at
DIGEST = "sha256:" + "ab" * 32
LIVE_AT = "2026-12-06T02:18:30Z"  # when the deployment was made
NONE_YET = {"state": "pending", "run_id": None, "sha": None, "digest": None}

# Records each call, then answers it with the next reply: {"out", "code", "err", "sleep"}.
FAKE_GH = r"""
import json, os, sys, time
from pathlib import Path
here = Path(sys.argv[1])
calls = here / "calls.jsonl"
n = len(calls.read_text(encoding="utf-8").splitlines()) if calls.exists() else 0
with calls.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"args": sys.argv[2:], "cwd": os.getcwd()}) + "\n")
reply = json.loads((here / "replies.json").read_text(encoding="utf-8"))[n]
time.sleep(reply.get("sleep", 0))
sys.stdout.buffer.write(reply.get("out", "").encode("utf-8", "surrogateescape"))
sys.stderr.write(reply.get("err", ""))
sys.exit(reply.get("code", 0))
"""


def reply(data):
    return {"out": json.dumps(data)}


def ask(replies, *acts, timeout=60):
    """Run each act(adapter) in turn against a stand-in gh that gives these replies in order. Returns what each act
    returned, or the AdapterError it raised, and the arguments of every gh call. Every reply must be used."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "repo").mkdir()
        (d / "gh.py").write_text(FAKE_GH, encoding="utf-8")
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
        log = d / "calls.jsonl"
        calls = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        assert len(calls) == len(replies), f"{len(calls)} gh calls for {len(replies)} replies: {calls}"
        assert all(Path(c["cwd"]).resolve() == (d / "repo").resolve() for c in calls), calls
    return got, [c["args"] for c in calls]


class Recorded(adapter_github.Adapter):
    def _gh(self, *args):
        return self.replies.pop(0)["out"].encode("utf-8", "surrogateescape")


def read(replies, act):
    """What act(adapter) returned or raised, as ask() but without a process per call: for the tables of replies."""
    a = Recorded("repo", "deploy.yml", "main")
    a.replies = list(replies)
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
    for state in ("queued", "requested", "waiting", "pending", "in_progress"):
        got = read([reply([run(status=state)])], status)
        assert got == {**NONE_YET, "state": "running", "run_id": 456}, (state, got)


def test_a_hung_gh_is_a_timeout():
    for act in (deploy, status):
        start = time.monotonic()
        (got,), _ = ask([{"sleep": 30}], act, timeout=3)
        assert isinstance(got, AdapterError) and str(got) == "timeout", got
        assert time.monotonic() - start < 20, "the call was waited for"
    assert adapter_github.TIMEOUT == 60


def test_a_failed_or_missing_gh_is_an_error():
    for act in (deploy, status):
        (got,), _ = ask([{"code": 1, "err": "HTTP 403: Resource not\naccessible"}], act)
        refused(got, "exited 1: HTTP 403: Resource not accessible")
    was, adapter_github.GH = adapter_github.GH, ["no-such-gh-program"]
    try:
        with tempfile.TemporaryDirectory() as d:
            status(adapter_github.Adapter(d, "deploy.yml", "main"))
    except AdapterError as e:
        refused(e, "did not start")
    else:
        raise AssertionError("a missing gh returned a status")
    finally:
        adapter_github.GH = was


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
    for workflow in ("deploy", "../deploy.yml", "a/b.yml", None):
        try:
            adapter_github.Adapter(".", workflow, "main")
        except AdapterError as e:
            refused(e, "bad workflow")
        else:
            raise AssertionError(f"workflow {workflow!r} was accepted")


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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name, flush=True)
    print("all passed")
