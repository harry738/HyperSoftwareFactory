"""Issue #363 (RM-088, slice 5): a usage-limit stop carries `retry_not_before`, the reset time the CLI reported,
and `factory run` records it on the usage row and does not restart the stage before it.

Run from anywhere: python factory/test_i363_retry_not_before.py
"""

import json
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import harness  # noqa: E402
import test_run as e2e  # noqa: E402

LIMIT = 'API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":"Claude AI usage limit reached%s"}}'


def iso(epoch):
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def quota(text, is_error=True):
    return harness.retry_not_before({"type": "result", "is_error": is_error, "result": text})


def test_the_helper_reads_only_a_reported_reset_from_the_result():
    soon = int(time.time()) + 3600
    assert quota(LIMIT % f"|{soon}") == iso(soon)
    assert quota(LIMIT % " resets 2026-12-11T05:00:00Z") == "2026-12-11T05:00:00Z"
    assert quota(LIMIT % " resets 2026-12-11T05:00:00.123+00:00") == "2026-12-11T05:00:00Z"
    past = int(time.time()) - 600
    assert quota(LIMIT % f"|{past}") == iso(past)  # a past time is returned as reported
    assert quota(LIMIT % "") is None  # no time
    assert quota(LIMIT % " resets 3pm (Europe/London)") is None  # local time with no date
    assert quota(LIMIT % "|12345") is None and quota(LIMIT % " 2026-13-45T99:00:00Z") is None  # garbage
    assert quota(LIMIT % f"|{int(time.time()) + 8 * 86400}") is None  # further out than the 7-day window
    assert quota(LIMIT % f"|{soon}", is_error=False) is None  # not an error
    assert quota(f"API Error: 429 rate limit exceeded|{soon}") is None  # a passing rate limit, not the usage limit
    assert harness.retry_not_before({}) is None and harness.retry_not_before(None) is None


STAND_IN = r'''import json, sys
event = json.loads(sys.stdin.read())
print(json.dumps({"type": "user", "message": "API Error: 429 usage limit|%d" % (event.pop("tail_epoch", 0))}))
print(json.dumps({"type": "result", "subtype": "success", "session_id": "s-q", **event}))
sys.exit(1 if event.get("is_error") else 0)
'''


def execute(event):
    tmp = Path(tempfile.mkdtemp())
    (tmp / "claude.py").write_text(STAND_IN, encoding="utf-8")
    return harness.execute("claude", json.dumps(event), tmp, ["Read"], "opus",
                           {"max_turns": 3, "max_budget_usd": 1, "timeout": 30},
                           cli=[sys.executable, str(tmp / "claude.py")])


def test_execute_returns_quota_and_the_reset_time():
    soon = int(time.time()) + 3600
    r = execute({"is_error": True, "result": LIMIT % f"|{soon}"})
    assert r["exit_class"] == "quota" and r["retry_not_before"] == iso(soon) and not r["ok"], r
    r = execute({"is_error": True, "result": LIMIT % ""})
    assert r["exit_class"] == "quota" and r["retry_not_before"] is None, r
    r = execute({"is_error": True, "result": "bad", "tail_epoch": soon})  # a reset only in the output: not believed
    assert r["exit_class"] == "failed" and r["retry_not_before"] is None, r
    r = execute({"is_error": True, "subtype": "error_max_turns", "result": LIMIT % f"|{soon}"})  # the CLI's cap first
    assert r["exit_class"] == "limit" and r["retry_not_before"] is None, r
    r = execute({"result": "done"})
    assert r["exit_class"] == "ok" and r["retry_not_before"] is None, r
    assert "quota" in harness.EXIT_CLASSES


def rows(n):
    return [json.loads(line) for line in (e2e.JOBS / e2e.job_for_issue(n)["id"] / "usage.jsonl").read_text().splitlines()]


def builder_calls(n):
    return [c["args"] for c in e2e.calls() if c["agent"] == "builder" and f"Issue: #{n}." in c["args"][c["args"].index("-p") + 1]]


def cut(n, suffix):
    """Issue n's builder is cut by the usage limit; the usage row says when it resets."""
    e2e.label(n)
    res = e2e.factory("run", "demo", FAKE_RESULT="builder=" + LIMIT % suffix)
    assert res.returncode == 0 and "usage limit" in res.stdout and e2e.job_for_issue(n)["stage"] == "build", res.stdout + res.stderr
    last = rows(n)[-1]
    assert last["agent"] == "builder" and last["class"] == "quota", last
    return res, last


def resumes(n):
    res = e2e.factory("run", "demo")
    assert res.returncode == 0 and e2e.job_for_issue(n)["stage"] == "needs-human", res.stdout + res.stderr
    again = builder_calls(n)[-1]
    assert again[again.index("--resume") + 1] == "s-cut-builder", again  # the session the limit cut


def test_a_reported_reset_ahead_holds_the_stage_until_it():
    soon = int(time.time()) + 3600
    res, last = cut(91, f"|{soon}")
    assert last["retry_not_before"] == iso(soon) and iso(soon) in res.stdout, (last, res.stdout)
    before, n_rows = len(builder_calls(91)), len(rows(91))
    res = e2e.factory("run", "demo")  # the next run halts before the builder starts, and writes no row
    assert res.returncode == 0 and f"until {iso(soon)}" in res.stdout, res.stdout + res.stderr
    assert len(builder_calls(91)) == before and len(rows(91)) == n_rows and e2e.job_for_issue(91)["stage"] == "build"
    kept = rows(91)  # the reset passes
    kept[-1]["retry_not_before"] = iso(time.time() - 60)
    (e2e.JOBS / e2e.job_for_issue(91)["id"] / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in kept))
    resumes(91)


def test_a_missing_reset_records_null_and_resumes_as_today():
    _, last = cut(92, "")
    assert "retry_not_before" in last and last["retry_not_before"] is None, last
    resumes(92)


def test_a_reset_already_past_resumes_at_once():
    past = int(time.time()) - 600
    _, last = cut(93, f"|{past}")
    assert last["retry_not_before"] == iso(past), last
    resumes(93)

def test_a_hand_edited_far_or_malformed_reset_holds_nothing():
    assert harness.reset_at("zzz") is None and harness.reset_at(None) is None
    assert harness.reset_at("9999-12-31T00:00:00Z") is None  # past the 7-day bound
    assert harness.reset_at(iso(time.time() + 60)) is not None
    _, last = cut(95, f"|{int(time.time()) + 3600}")
    kept = rows(95)
    kept[-1]["retry_not_before"] = "9999-12-31T00:00:00Z"  # a hand edit run itself never writes
    (e2e.JOBS / e2e.job_for_issue(95)["id"] / "usage.jsonl").write_text("".join(json.dumps(r) + chr(10) for r in kept))
    resumes(95)


def clear():
    """A fresh reading with both windows under their thresholds: the 429 is then not the subscription's."""
    return e2e.quota_file(0.5, 3600, iso(time.time() + 3600))


def builder_starts(n):
    """When each of issue n's builder calls started, in seconds since the epoch (the call log is named by time_ns)."""
    return [int(f.name.split("-")[0]) / 1e9 for f in sorted((e2e.TMP / "claude-calls").glob("*.json"))
            if (c := json.loads(f.read_text()))["agent"] == "builder" and f"Issue: #{n}." in c["args"][c["args"].index("-p") + 1]]


def test_a_clear_reading_with_a_far_reset_still_holds_and_a_near_one_waits_for_it():
    far = int(time.time()) + 3600
    e2e.label(94)
    res = e2e.factory("run", "demo", FAKE_RESULT="builder=" + LIMIT % f"|{far}", QUOTA_FILE=clear())
    assert res.returncode == 0 and f"at {iso(far)}" in res.stdout, res.stdout + res.stderr
    last = rows(94)[-1]  # more than 480 s ahead: a hold, not a transient retry, even with room in both windows
    assert (last["agent"], last["class"], last["retry_not_before"]) == ("builder", "quota", iso(far)), last
    assert e2e.job_for_issue(94)["stage"] == "build", e2e.job_for_issue(94)
    kept = rows(94)  # that reset passes; the next cut reports one a few seconds ahead
    kept[-1]["retry_not_before"] = iso(time.time() - 60)
    (e2e.JOBS / e2e.job_for_issue(94)["id"] / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in kept))
    n_rows, n_calls = len(kept), len(builder_starts(94))
    near = int(time.time()) + 30  # the run starts up first (checkout, policy, frontier)
    res = e2e.factory("run", "demo", FAKE_RESULT="builder=" + LIMIT % f"|{near}", QUOTA_FILE=clear())
    assert "passing reason" in res.stdout and "trying again" in res.stdout, res.stdout + res.stderr  # retried, not held
    first, second = rows(94)[n_rows:n_rows + 2]
    assert (first["class"], first["retry_not_before"]) == ("transient", iso(near)), first  # a passing wait
    assert second["agent"] == "builder", second  # the retry, in the same run
    starts = builder_starts(94)[n_calls:]
    print(f"   cut {near - starts[0]:.1f} s before the reset", flush=True)
    assert len(starts) >= 2 and starts[0] < near, starts  # the cut came before the reset, so the wait is real
    assert starts[1] >= near - 0.1, (starts, near)  # Windows: a little slack for the Windows clock


if __name__ == "__main__":
    e2e.set_up()
    e2e.test_onboard_registers_clones_and_reports()
    e2e.config(stage_budget_usd=1)  # a cut reports no cost and is charged the stage budget: keep inside the job's
    res = e2e.factory("run", "demo")  # issue 1, labelled by set_up, out of the way first
    assert res.returncode == 0, res.stdout + res.stderr
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
