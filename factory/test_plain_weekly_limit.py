"""RM-088: the CLI can report the subscription's weekly limit as plain text, with no "API Error: 429" before it. That is
a quota stop too: `factory run` holds the job until the local reset time it names, and tries no other model.

Run from anywhere: python factory/test_plain_weekly_limit.py
Needs git and bash, and no time-zone database: the zones here are stand-ins.
"""

import importlib.machinery
import importlib.util
import json
import os
import struct
import sys
import tempfile
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import harness  # noqa: E402
import proc  # noqa: E402

proc.setup()  # Windows: loading `run` below calls it too, and outside UTF-8 mode it starts this file again. So first.
import test_run as e2e  # noqa: E402

WEEKLY = "You've hit your weekly limit · resets 7am (Europe/London) · out of usage credits"
FABLE = "You've hit your Fable limit"


class Summer(tzinfo):
    """A stand-in zone: UTC, and an hour ahead from 01:00 UTC on 29 March 2026."""

    def utcoffset(self, at):
        return timedelta(hours=at.replace(tzinfo=None) >= datetime(2026, 3, 29, 2))

    dst = utcoffset


def zones(name):
    if name != "Europe/London":
        raise KeyError(name)  # what zoneinfo raises (ZoneInfoNotFoundError) for an unknown zone, or with no database
    return Summer()


def reset(text, now, is_error=True, zone=zones):
    """retry_not_before for a result read at `now` (UTC), with `zone` in place of the machine's time-zone database."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(tz)

    real = harness.datetime, getattr(harness, "ZoneInfo", None)
    harness.datetime, harness.ZoneInfo = Clock, zone
    try:
        return harness.retry_not_before({"type": "result", "is_error": is_error, "result": text})
    finally:
        harness.datetime, harness.ZoneInfo = real


def test_the_reset_is_the_next_time_in_the_named_zone():
    assert reset(WEEKLY, "2026-07-01T01:06:00Z") == "2026-07-01T06:00:00Z"
    assert reset(WEEKLY, "2026-07-01T20:00:00Z") == "2026-07-02T06:00:00Z"  # today's has long passed: tomorrow's
    assert reset(WEEKLY, "2026-01-01T01:06:00Z") == "2026-01-01T07:00:00Z"
    assert reset(WEEKLY, "2026-03-28T20:00:00Z") == "2026-03-29T06:00:00Z"  # the clocks change before it
    at = lambda when: WEEKLY.replace("7am", when)
    assert reset(at("7:30pm"), "2026-07-01T01:06:00Z") == "2026-07-01T18:30:00Z"
    assert reset(at("12am"), "2026-07-01T01:06:00Z") == "2026-07-01T23:00:00Z"
    assert reset(at("12pm"), "2026-07-01T01:06:00Z") == "2026-07-01T11:00:00Z"
    assert reset(WEEKLY.replace(" · out of usage credits", ""), "2026-07-01T01:06:00Z") == "2026-07-01T06:00:00Z"


def test_a_time_that_has_only_just_passed_is_not_tomorrows():
    assert reset(WEEKLY, "2026-07-01T06:00:20Z") == "2026-07-01T06:00:00Z"
    assert reset(WEEKLY, "2026-07-01T06:14:00Z") == "2026-07-01T06:00:00Z"
    assert reset(WEEKLY.replace("7am", "11:55pm"), "2026-07-01T23:01:00Z") == "2026-07-01T22:55:00Z"  # over midnight


class Autumn(tzinfo):
    """A stand-in zone: an hour ahead of UTC until 01:00 UTC on 25 October 2026, so 1am to 2am comes twice that day."""

    def utcoffset(self, at):
        return timedelta(hours=at.replace(tzinfo=None, fold=0) < datetime(2026, 10, 25, 2 - at.fold))

    dst = utcoffset


def test_a_time_that_comes_twice_when_the_clocks_go_back_is_not_tomorrows():
    at = lambda now: reset(WEEKLY.replace("7am", "1:30am"), now, zone=lambda name: Autumn())
    assert at("2026-10-24T23:50:00Z") == "2026-10-25T00:30:00Z"  # both are ahead: the first
    assert at("2026-10-25T01:20:00Z") == "2026-10-25T01:30:00Z"  # the second is ten minutes ahead
    assert at("2026-10-25T02:00:00Z") == "2026-10-26T01:30:00Z"  # both have passed: tomorrow's
    skipped = reset(WEEKLY.replace("7am", "1:30am"), "2026-03-29T00:10:00Z")  # no 1:30am that day: not an hour early
    assert skipped == "2026-03-29T01:30:00Z"


def test_an_unknown_zone_or_form_gives_no_reset():
    now = "2026-07-01T01:06:00Z"

    def refused(name):
        raise ValueError(name)

    assert reset(WEEKLY, now, zone=lambda name: zones("no database")) is None
    assert reset(WEEKLY, now, zone=refused) is None  # a malformed key
    for text in ("7am", "7am (Mars/Base)", "7am ()", "13am (Europe/London)", "0am (Europe/London)", "19:00 (Europe/London)",
                 "7:75am (Europe/London)", "Jul 3, 7am (Europe/London)", "7am (Europe/London) on Friday", "soon"):
        assert reset(f"You've hit your weekly limit · resets {text}", now) is None, text
    assert reset("You've hit your weekly limit", now) is None
    assert reset(WEEKLY, now, is_error=False) is None
    assert reset("The log says: " + WEEKLY, now) is None
    assert reset(FABLE + " · resets 7am (Europe/London)", now) is None


STAND_IN = r'''import json, sys
event = json.loads(sys.stdin.read())
print(json.dumps({"type": "result", "subtype": "success", "session_id": "s-q", **event}))
sys.exit(1 if event.get("is_error") else 0)
'''


def test_execute_calls_only_the_plain_weekly_error_a_quota_stop():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "claude.py").write_text(STAND_IN, encoding="utf-8")

    def ends(text, is_error=True):
        event = json.dumps({"is_error": is_error, "result": text})
        return harness.execute("claude", event, tmp, ["Read"], "opus", {"max_turns": 3, "max_budget_usd": 1, "timeout": 30},
                               cli=[sys.executable, str(tmp / "claude.py")])["exit_class"]

    assert ends(WEEKLY) == "quota", ends(WEEKLY)
    assert ends(WEEKLY.replace("'", "\u2019")) == "quota"
    assert ends(WEEKLY, is_error=False) == "ok"
    assert ends("The log says: " + WEEKLY) == "failed"
    assert ends(FABLE + ", resets 7am") == ends(FABLE + " · resets 7am (Europe/London)") == ends(FABLE) == "failed"


def test_run_reads_the_phrase_only_at_the_start_of_what_was_said():
    assert not proc.WINDOWS or sys.flags.utf8_mode, "loading run would start this whole file again"
    # run's failure_class never sees is_error: for a failed stage the start anchor is its only guard.
    os.environ.update(FACTORY_HOME=str(e2e.HOME), FACTORY_PROJECT="demo")
    loader = importlib.machinery.SourceFileLoader("run_script", str(e2e.BIN / "run"))
    run = importlib.util.module_from_spec(importlib.util.spec_from_loader("run_script", loader))
    loader.exec_module(run)
    assert run.failure_class("failed", {"result": WEEKLY}, []) == "quota"
    assert run.failure_class("ok", {"result": WEEKLY}, []) == "ok"
    assert run.failure_class("failed", {"result": "The log says: " + WEEKLY}, []) == "failed"
    assert run.failure_class("failed", {}, ["building", WEEKLY]) == "failed"  # no result text: the output's tail
    assert run.failure_class("failed", {}, [WEEKLY]) == "quota"  # all the CLI printed


def zone_folder():
    """A time-zone folder whose Europe/London is a fixed offset that makes it 3-something am now, so that the next 7am is
    3 to 4 hours ahead whenever this runs. Returns the folder and that 7am as a retry_not_before."""
    now = datetime.now(timezone.utc)
    hours = (3 - now.hour + 12) % 24 - 12
    path = Path(tempfile.mkdtemp()) / "Europe" / "London"
    path.parent.mkdir()
    path.write_bytes(b"TZif" + bytes(16) + struct.pack(">6l", 0, 0, 0, 0, 1, 4) + struct.pack(">lBB", hours * 3600, 0, 0) + b"TST\0")
    seven = (now + timedelta(hours=hours)).replace(hour=7, minute=0, second=0) - timedelta(hours=hours)
    return str(path.parent.parent), seven.strftime("%Y-%m-%dT%H:%M:%SZ")


def rows(n):
    return [json.loads(line) for line in (e2e.JOBS / e2e.job_for_issue(n)["id"] / "usage.jsonl").read_text().splitlines()]


def test_run_still_moves_down_the_ladder_for_a_models_own_limit():  # before the next test, whose hold halts every run
    e2e.label(92)
    res = e2e.factory("run", "demo", FAKE_UNAVAILABLE="opus", FAKE_UNAVAILABLE_SAYS=FABLE + " · resets 7am (Europe/London)")
    assert res.returncode == 0, res.stdout + res.stderr
    built = [(r["model"], r["class"]) for r in rows(92) if r["agent"] == "builder"]
    assert built[-1] == ("sonnet", "ok") and "quota" not in [r["class"] for r in rows(92)], rows(92)


def test_run_holds_the_job_until_the_reset_and_tries_no_other_model():
    folder, seven = zone_folder()
    e2e.label(91)
    res = e2e.factory("run", "demo", FAKE_RESULT="builder=" + WEEKLY, PYTHONTZPATH=folder)
    assert res.returncode == 0, res.stdout + res.stderr
    held, job = rows(91), e2e.job_for_issue(91)
    built = [(r["model"], r["class"], r["retry_not_before"]) for r in held if r["agent"] == "builder"]
    assert built == [("opus", "quota", seven)], (built, seven)  # one attempt, and not sonnet or haiku after it
    assert (job["stage"], job["round"]) == ("build", 1), job
    calls = len(e2e.calls())
    res = e2e.factory("run", "demo")  # a pass before the reset starts no model and writes no row
    assert res.returncode == 0 and f"until {seven}" in res.stdout, res.stdout + res.stderr
    assert len(e2e.calls()) == calls and rows(91) == held and e2e.job_for_issue(91)["stage"] == "build"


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
