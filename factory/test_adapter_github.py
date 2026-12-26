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


def refused(got, reason):
    assert isinstance(got, AdapterError) and reason in str(got), f"{got!r} is not an AdapterError with {reason!r}"


def run(**changes):
    """One row of `gh run list`."""
    return {"databaseId": 456, "displayTitle": f"deploy {RID}", "status": "in_progress", "conclusion": "",
            "createdAt": "2026-12-06T02:17:05Z", **changes}


def deploy(a):
    return a.deploy("staging", SHA, RID, AT)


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
    (got,), _ = ask([reply([run(databaseId=n + 1, displayTitle=t) for n, t in enumerate(titles)])], status)
    assert got == NONE_YET, got
    for title in (RID, f"release-{RID}", f"Deploy [{RID}] to staging"):
        (got,), _ = ask([reply([run(displayTitle=title)])], status)
        assert got["run_id"] == 456, title


def test_every_conclusion_but_success_is_a_failure():
    for conclusion in ("cancelled", "timed_out", "failure", "action_required", "startup_failure", "stale", "skipped",
                       "neutral", "", "something-new", None):
        (got,), _ = ask([reply([run(status="completed", conclusion=conclusion)])], status)
        assert got == {**NONE_YET, "state": "failure", "run_id": 456}, (conclusion, got)
    (got,), _ = ask([reply([run(status="completed", conclusion="success")])], status)
    assert got["state"] == "success" and got["run_id"] == 456, got


def test_an_unfinished_run_is_running():
    for state in ("queued", "requested", "waiting", "pending", "in_progress"):
        (got,), _ = ask([reply([run(status=state)])], status)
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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name, flush=True)
    print("all passed")
