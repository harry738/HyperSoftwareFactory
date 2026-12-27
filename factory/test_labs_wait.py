"""RM-074, multi-lab design slice 7a (sections 5.4 to 5.7): what a stage on a lab other than claude does when it starts
and ends. labs.stage_start() says run, wait or stop; the wait is bounded (labs.wait_expired) and counted from the
first `wait` row since the job entered its stage; labs.stage_end() settles the slot, marks a lab down on a refused
login and holds the stage on a usage limit; labs.flat_row() keeps dollars off such a row.

Run from anywhere: python factory/test_labs_wait.py
Temporary FACTORY_HOME and quota folders, in-memory event rows, proc.LAB_ADAPTERS patched to let the stand-in lab
run. No factory command, no model, no network.
"""

import copy
import json
import shutil
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import labs  # noqa: E402
import proc  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="test-labs-wait-")  # every test's folders; removed when the run ends
NOW = 1_800_000_000.0
HOUR, DAY = 3600, 86400
LAB = {"family": "openai", "models": {"gpt-x": "openai"}, "roles": ["reviewer-code"],
       "projects": ["project-alpha", "project-beta"], "credential": "static", "max_stages_5h": 1, "max_stages_7d": 10,
       "max_stages_per_job": 5, "quota_5h_pct": 90, "quota_7d_pct": 90}
CLAUDE = {"family": "anthropic", "models": {"sonnet": "anthropic"}, "roles": "*"}
CENTRAL = {"runner": "docker", "labs": {"claude": CLAUDE, "codex": LAB}}


def at(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Job:
    """One job in review, with the rows run and job would log for it, on a fresh home."""

    def __init__(self, project="project-alpha", home=None, **limits):
        self.project, self.central, self.config = project, copy.deepcopy(CENTRAL), {}
        self.central["labs"]["codex"].update(limits)
        self.home = home or Path(tempfile.mkdtemp(dir=ROOT))
        self.quota = self.home / "quota"
        self.quota.mkdir(exist_ok=True)
        self.events = []
        self.enter("gate", "review", NOW)

    def enter(self, old, new, when, rnd=1):
        self.events.append({"at": at(when), "job": "001", "from": old, "to": new, "round": rnd})

    def start(self, when=NOW, lab="codex", agent="reviewer-code", stage="review"):
        """One attempt's start, its `wait` row logged as run would."""
        what, got = labs.stage_start(self.central, self.config, self.project, lab, "001", stage, agent, self.events,
                                     home=self.home, quota_dir=self.quota, now=when)
        if what == "wait":
            self.events.append({"at": at(when), "job": "001", "type": "wait", **got})
        return what, got

    def end(self, ids, when=NOW, **row):
        got = labs.stage_end("codex", ids, row, "review", "reviewer-code", home=self.home, now=when)
        if got:
            self.events.append({"at": at(when), "job": "001", "type": "wait", **got})
        return got

    def ledger(self):
        path = self.home / "labs" / "ledger.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def fill(self, when, job="009", state="used", n=1):
        """Other jobs' slots, taken at `when`."""
        (self.home / "labs").mkdir(exist_ok=True)
        with (self.home / "labs" / "ledger.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            for _ in range(n):
                f.write(json.dumps({"id": "x", "lab": "codex", "project": "project-beta", "job": job, "agent": "a",
                                    "at": when, "state": state}) + "\n")

    def reading(self, window, used, reset):
        (self.quota / "codex.json").write_text(json.dumps({window: {"utilization": used, "reset_at": at(reset)}}),
                                               encoding="utf-8")


# ---- wait_expired: the bound ------------------------------------------------------------------------------------

def test_the_bound_and_either_side_of_it():
    entry = {"max_wait_hours": 2}
    for age, want in ((0, False), (2 * HOUR - 1, False), (2 * HOUR, False), (2 * HOUR + 1, True)):
        assert labs.wait_expired(at(NOW), entry, now=NOW + age) is want, age
    assert labs.wait_expired(at(NOW), {}, now=NOW + 24 * HOUR) is False  # proc.LAB_DEFAULTS
    assert labs.wait_expired(at(NOW), {}, now=NOW + 24 * HOUR + 1) is True


def test_a_later_reset_moves_the_bound_to_an_hour_after_it():
    entry, reset = {"max_wait_hours": 2}, at(NOW + 3 * DAY)
    for resets in ([reset], [None, reset], [reset, at(NOW + HOUR)]):  # the latest, wherever it stands
        assert labs.wait_expired(at(NOW), entry, resets, now=NOW + 3 * DAY + HOUR) is False, resets
        assert labs.wait_expired(at(NOW), entry, resets, now=NOW + 3 * DAY + HOUR + 1) is True, resets
    assert labs.wait_expired(at(NOW), entry, [at(NOW + 60)], now=NOW + 2 * HOUR) is False  # early: it shortens nothing
    assert labs.wait_expired(at(NOW), entry, [at(NOW + 60)], now=NOW + 2 * HOUR + 1) is True


def test_a_reset_past_the_longest_window_is_not_believed():
    for reset in (at(NOW + 7 * DAY + 1), "9999-01-01T00:00:00Z", "soon", None, 5):
        assert labs.wait_expired(at(NOW), {"max_wait_hours": 2}, [reset], now=NOW + 2 * HOUR + 1) is True, reset
        # and it does not hide one that is
        assert labs.wait_expired(at(NOW), {"max_wait_hours": 2}, [reset, at(NOW + DAY)], now=NOW + DAY) is False, reset


def test_a_wait_whose_start_or_limit_cannot_be_read_is_over():
    for first in (None, "", "yesterday", 5, at(NOW + DAY)):  # the last one is in the future: it would never run out
        assert labs.wait_expired(first, {}, now=NOW) is True, first
    for hours in ("24", None, float("nan"), float("inf"), 10 ** 400, 10 ** 307):  # the last two are past a float
        assert labs.wait_expired(at(NOW), {"max_wait_hours": hours}, now=NOW) is True, hours


# ---- waits: where the count starts ------------------------------------------------------------------------------

def test_waits_count_from_the_last_time_the_job_entered_its_stage():
    j = Job()
    wait = {"job": "001", "type": "wait", "stage": "review", "lab": "codex"}
    j.events += [{**wait, "at": "a"}, {**wait, "at": "b"}, {**wait, "at": "c", "job": "002"},
                 {**wait, "at": "d", "stage": "build"}, {"job": "001", "type": "mcp", "stage": "review"}, "junk", None]
    assert [w["at"] for w in labs.waits(j.events, "001", "review")] == ["a", "b"]
    j.enter("review", "needs-human", NOW)
    j.enter("needs-human", "review", NOW)  # job retry
    assert labs.waits(j.events, "001", "review") == []
    j.events.append({**wait, "at": "e"})
    j.events.append({"job": "002", "from": "gate", "to": "review"})  # another job's move resets nothing
    assert [w["at"] for w in labs.waits(j.events, "001", "review")] == ["e"]


# ---- stage_start ------------------------------------------------------------------------------------------------

def test_room_reserves_one_slot_and_runs():
    j = Job()
    what, ids = j.start()
    assert what == "run" and [r["id"] for r in j.ledger()] == ids and len(ids) == 1
    r = j.ledger()[0]
    assert (r["project"], r["job"], r["agent"], r["state"]) == ("project-alpha", "001", "reviewer-code", "reserved")


def test_a_full_window_waits_and_the_bound_stops_the_job():
    j = Job(max_wait_hours=2, max_stages_7d=2)
    j.fill(NOW - DAY, n=2)
    what, row = j.start()
    assert what == "wait" and "max_stages_7d" in row["reason"], row
    assert set(row) == {"stage", "agent", "lab", "reason", "reset_at", "hold_until"}, row
    assert (row["stage"], row["agent"], row["lab"], row["reset_at"]) == ("review", "reviewer-code", "codex", None)
    assert j.start(NOW + 2 * HOUR)[0] == "wait"  # the later rows do not restart the count
    what, why = j.start(NOW + 2 * HOUR + 1)
    assert what == "stop" and "waited 2 hours in review for codex" in why and "max_stages_7d" in why, why
    assert len(j.ledger()) == 2  # no refusal wrote a slot
    j.enter("review", "needs-human", NOW + 3 * HOUR)
    j.enter("needs-human", "review", NOW + 3 * HOUR)  # job retry starts a fresh wait
    assert j.start(NOW + 3 * HOUR)[0] == "wait"


def test_room_after_a_long_wait_runs():
    j = Job(max_wait_hours=2, max_stages_7d=2)
    j.fill(NOW - 7 * DAY + 3 * HOUR, n=2)
    assert j.start()[0] == "wait"
    assert j.start(NOW + 3 * HOUR)[0] == "run"  # the slots aged out: the wait is over, whatever its age


def test_a_reset_that_slides_past_the_longest_window_is_not_waited_for():
    j = Job(max_wait_hours=2)
    j.reading("7d", 0.95, NOW + 2 * DAY)
    what, row = j.start()
    assert what == "wait" and row["reset_at"] == at(NOW + 2 * DAY) and "quota_7d_pct" in row["reason"], row
    j.reading("7d", 0.95, NOW + 9 * DAY)  # the window filled again: a reset that slides on must not wait for ever
    assert j.start(NOW + 2 * DAY + HOUR)[0] == "wait"
    assert j.start(NOW + 2 * DAY + HOUR + 1)[0] == "stop"


def test_the_latest_reset_the_lab_reported_is_waited_for():
    """The first `wait` row can name the shorter window, or no reset at all."""
    j = Job()  # max_wait_hours 24
    both = {"5h": {"utilization": 0.99, "reset_at": at(NOW + 2 * HOUR)},
            "7d": {"utilization": 0.99, "reset_at": at(NOW + 3 * DAY)}}
    (j.quota / "codex.json").write_text(json.dumps(both), encoding="utf-8")
    assert j.start()[1]["reset_at"] == at(NOW + 2 * HOUR)
    what, row = j.start(NOW + 3 * HOUR)
    assert what == "wait" and row["reset_at"] == at(NOW + 3 * DAY), row
    assert j.start(NOW + 25 * HOUR)[0] == "wait" and j.start(NOW + 3 * DAY)[0] == "run"
    j = Job()
    (j.quota / "codex.json").write_text(json.dumps(both), encoding="utf-8")
    j.start()
    assert j.start(NOW + 25 * HOUR)[0] == "wait"  # the refusal in hand counts too, before any row names it
    j = Job()
    j.fill(NOW - 4 * HOUR)
    assert j.start()[1]["reset_at"] is None  # full by its stage cap: the lab said nothing yet
    ids = j.start(NOW + 2 * HOUR)[1]
    assert j.end(ids, NOW + 2 * HOUR, **{"class": "quota", "retry_not_before": at(NOW + 3 * DAY)})["reset_at"]
    assert j.start(NOW + 25 * HOUR)[0] == "wait" and j.start(NOW + 3 * DAY)[0] == "run"


def test_a_window_that_never_empties_still_ends_the_wait():
    j, when = Job(), NOW
    while True:
        j.reading("5h", 0.95, when + 5 * HOUR)  # filled again before every look
        what, _ = j.start(when)
        if what != "wait":
            break
        when += 4 * HOUR
        assert when < NOW + 8 * DAY, "the wait slides on for ever"
    assert what == "stop" and when > NOW + DAY, (what, when - NOW)


def test_a_wait_row_ahead_of_the_clock_does_not_stop_the_job():
    """The clock was set back after the row was logged: the wait is counted from the next row, not stopped."""
    for ahead in (50 * 60, 2 * HOUR, 9 * DAY):
        for until in (None, NOW + ahead + HOUR):
            j = Job(max_wait_hours=3, max_stages_5h=9, max_stages_7d=1)
            j.fill(NOW - 60)
            j.events.append({"at": at(NOW + ahead), "job": "001", "type": "wait", "stage": "review", "lab": "codex",
                             "reason": "the lab's hold", "reset_at": None, "hold_until": until and at(until)})
            for when in (NOW, NOW + 3 * HOUR):
                what, row = j.start(when)
                named = "the lab's hold" if until and until > when else "max_stages_7d"  # its hold is still the lab's
                assert what == "wait" and named in row["reason"], (ahead, until, when - NOW, row)
            what, why = j.start(NOW + 3 * HOUR + 1)
            assert what == "stop" and "waited 3 hours" in why, (ahead, until, why)


def test_a_job_at_its_own_cap_stops_at_once():
    j = Job(max_stages_per_job=1)
    ids = j.start()[1]
    j.end(ids, **{"class": "ok"})
    what, why = j.start()  # the 5-hour window is full too: waiting for it could never help this job
    assert what == "stop" and "max_stages_per_job" in why, why


def test_a_slot_that_was_never_settled_still_counts():
    """Its run died, or its stage is still going: either way the lab was used."""
    j = Job(max_stages_7d=1, max_stages_per_job=1)
    assert j.start()[0] == "run"
    for when in (7801, 8 * DAY):
        what, why = j.start(NOW + when)
        assert what == "stop" and "max_stages_per_job" in why, (when, what, why)
    a = Job()
    b = Job("project-beta", home=a.home)
    assert a.start()[0] == "run"
    assert b.start(NOW + 7801)[0] == "wait" and b.start(NOW + 5 * HOUR)[0] == "run"
    assert labs.counts("codex", a.home, NOW + 5 * HOUR) == {"5h": 1, "7d": 2}


def test_a_damaged_ledger_line_never_stops_a_job_as_its_own():
    torn = '{"id": "abc", "lab": "codex", "proj\n' * 5
    j = Job(max_stages_5h=100, max_stages_7d=100, max_wait_hours=2)  # max_stages_per_job 5
    (j.home / "labs").mkdir()
    (j.home / "labs" / "ledger.jsonl").write_text(torn, encoding="utf-8", newline="\n")
    for when in (NOW, NOW + 2 * HOUR):  # it still holds the slots, and says why
        what, row = j.start(when)
        assert what == "wait" and "max_stages_per_job" in row["reason"], row
        assert "ledger.jsonl" in row["reason"] and "cannot be read" in row["reason"], row
    what, why = j.start(NOW + 2 * HOUR + 1)
    assert what == "stop" and "waited 2 hours" in why and "cannot be read" in why, why
    j = Job(max_stages_per_job=1)  # a job at its own cap by rows that can be read still stops at once
    j.end(j.start()[1], **{"class": "ok"})
    with (j.home / "labs" / "ledger.jsonl").open("a", encoding="utf-8", newline="\n") as f:
        f.write(torn)
    what, why = j.start()
    assert what == "stop" and "has 1 stages" in why and "waited" not in why, why


def test_a_removed_lab_stops_and_never_waits():
    drops = (lambda j: j.central["labs"].pop("codex"),
             lambda j: j.central["labs"]["codex"].update(projects=["project-beta"]),
             lambda j: j.central["labs"]["codex"].update(roles=["reviewer-redteam"]),
             lambda j: j.config.update(labs={"codex": False}),
             lambda j: j.config.update(labs={"codex": {"roles": []}}),
             lambda j: j.central.update(runner="local"))
    for i, drop in enumerate(drops):
        j = Job()
        drop(j)
        what, why = j.start()
        assert what == "stop" and "codex" in why, (i, what, why)
        assert not (j.home / "labs").exists(), i


def test_a_lab_with_no_adapter_never_runs():
    saved, proc.LAB_ADAPTERS = proc.LAB_ADAPTERS, {"claude"}  # what this version ships
    try:
        what, why = Job().start()
    finally:
        proc.LAB_ADAPTERS = saved
    assert what == "stop" and "no adapter for lab codex" in why, why


def test_claude_never_comes_here():
    """A full claude window still ends the run through run's own gate: a wait here would change that."""
    for lab in ("claude", "../x", "Codex"):
        try:
            Job().start(lab=lab)
        except ValueError:
            continue
        raise AssertionError(f"{lab} was accepted")


def test_an_unreadable_ledger_waits():
    j = Job()
    (j.home / "labs" / "ledger.jsonl").mkdir(parents=True)
    what, row = j.start()
    assert what == "wait" and "cannot be read" in row["reason"], row
    j = Job()
    (j.home / "labs").mkdir()
    (j.home / "labs" / "ledger.jsonl").write_bytes(b"\xff\xfe torn\n")
    what, row = j.start()
    assert what == "wait" and "cannot be read" in row["reason"], row
    j = Job()
    (j.home / "labs" / "labs.lock").mkdir(parents=True)  # nor locked
    assert j.start()[0] == "wait"
    j = Job()
    (j.home / "labs").write_text("not a folder")
    assert j.start()[0] == "wait"


def test_another_labs_wait_counts_but_its_reset_does_not():
    """The count is per stage, as the design has it, so two labs cannot take turns to make a job wait longer. A reset
    belongs to the lab that reported it."""
    j = Job(max_wait_hours=2, max_stages_7d=1)
    j.fill(NOW - 60)
    j.events.append({"at": at(NOW), "job": "001", "type": "wait", "stage": "review", "lab": "gemini", "reason": "x",
                     "reset_at": at(NOW + 6 * DAY), "hold_until": None})
    assert j.start(NOW + 2 * HOUR)[0] == "wait"
    what, why = j.start(NOW + 2 * HOUR + 1)
    assert what == "stop" and "waited 2 hours in review for codex" in why, why
    j = Job(max_wait_hours=2)  # codex's own reset counts, though gemini's wait came first
    j.reading("7d", 0.95, NOW + 2 * DAY)
    j.events.append({"at": at(NOW), "job": "001", "type": "wait", "stage": "review", "lab": "gemini", "reason": "x",
                     "reset_at": None, "hold_until": None})
    assert j.start(NOW + 3 * HOUR)[0] == "wait"
    j.reading("7d", 0.95, NOW + 10 * DAY)
    assert j.start(NOW + 2 * DAY + HOUR)[0] == "wait"
    assert j.start(NOW + 2 * DAY + HOUR + 1)[0] == "stop"


def test_two_projects_race_for_the_last_slot():
    a = Job("project-alpha")
    b = Job("project-beta", home=a.home)
    barrier, got = threading.Barrier(2), []

    def go(j):
        barrier.wait()
        got.append(j.start()[0])
    threads = [threading.Thread(target=go, args=(j,)) for j in (a, b)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sorted(got) == ["run", "wait"] and len(a.ledger()) == 1, got


# ---- stage_end --------------------------------------------------------------------------------------------------

def test_an_attempt_that_ran_uses_its_slot_and_goes_on():
    for cls in ("ok", "failed", "timeout", "stall", "limit", "transient", "lost"):
        j = Job()
        ids = j.start()[1]
        assert j.end(ids, **{"class": cls}) is None, cls
        assert [r["state"] for r in j.ledger()] == ["used"], cls
        assert labs.down("codex", home=j.home) is None, cls


def test_a_refused_login_marks_the_lab_down_for_every_job():
    j = Job(max_stages_5h=9, max_wait_hours=2)
    row = j.end(j.start()[1], **{"class": "config"})
    assert row["lab"] == "codex" and "lab-reset codex" in row["reason"] and row["hold_until"] is None, row
    first = labs.down("codex", home=j.home)
    assert first["reason"] and [r["state"] for r in j.ledger()] == ["used"]
    other = Job("project-beta", home=j.home, max_stages_5h=9)
    what, row = other.start(NOW + 60)
    assert what == "wait" and "codex.down" in row["reason"], row
    assert len(j.ledger()) == 1  # the bad credential was not tried again
    assert j.start(NOW + 2 * HOUR + 1)[0] == "stop"
    labs.reset("codex", home=j.home)
    assert other.start(NOW + 120)[0] == "run"


def test_a_ledger_that_cannot_be_settled_loses_neither_the_marker_nor_the_wait():
    def torn(folder):
        (folder / "ledger.jsonl").write_bytes(b"\xff\xfe\n")

    def not_replaced(folder):  # a full disk, or on Windows any other open handle
        (folder / "ledger.part").mkdir()
    for damage in (torn, not_replaced):
        for cls in ("config", "quota", "ok"):
            j = Job()
            ids = j.start()[1]
            before = (j.home / "labs" / "ledger.jsonl").read_bytes()
            damage(j.home / "labs")
            row = j.end(ids, **{"class": cls, "retry_not_before": at(NOW + 4 * HOUR)})
            assert (labs.down("codex", j.home) is not None) == (cls == "config"), (damage, cls)
            assert (row is None) == (cls == "ok"), (damage, cls, row)
            assert cls != "quota" or row["hold_until"] == at(NOW + 4 * HOUR), row
            (j.home / "labs" / "ledger.jsonl").write_bytes(before)  # mended: the stage that ran is still counted
            assert labs.counts("codex", j.home, NOW + 3 * HOUR) == {"5h": 1, "7d": 1}, (damage, cls)


def test_a_far_usage_limit_holds_the_stage_until_its_reset():
    j = Job(max_stages_5h=9)
    reset = NOW + 4 * HOUR
    row = j.end(j.start()[1], **{"class": "quota", "retry_not_before": at(reset)})
    assert row["reset_at"] == row["hold_until"] == at(reset), row
    for when in (NOW + 60, reset - 1):  # not retried: a retry would only take another slot
        what, again = j.start(when)
        assert what == "wait" and again["reason"] == row["reason"] and again["reset_at"] == at(reset), again
    assert len(j.ledger()) == 1
    assert j.start(reset)[0] == "run"


def test_a_clock_set_back_does_not_drop_the_labs_hold():
    """Its row is ahead of the clock then: it starts no wait, and still says when the lab has room again."""
    j, reset = Job(max_stages_5h=9, max_wait_hours=1), NOW + 5 * HOUR
    j.end(j.start()[1], **{"class": "quota", "retry_not_before": at(reset)})
    for when in (NOW - 2 * HOUR, NOW - 60, NOW + 60, reset - 1):
        what, row = j.start(when)
        assert what == "wait" and row["hold_until"] == row["reset_at"] == at(reset), (when - NOW, what, row)
    assert len(j.ledger()) == 1  # no other slot was taken
    assert j.start(reset)[0] == "run"
    j = Job(max_stages_5h=9, max_wait_hours=1)  # and the hold is bounded as any other, from the first row behind it
    j.events.append({"at": at(NOW + 9 * DAY), "job": "001", "type": "wait", "stage": "review", "lab": "codex",
                     "reason": "x", "reset_at": None, "hold_until": at(NOW + 90 * DAY)})
    assert j.start()[0] == j.start(NOW + HOUR)[0] == "wait" and j.start(NOW + HOUR + 1)[0] == "stop"


def test_a_usage_limit_with_no_believable_reset_holds_for_an_hour():
    for reset in (None, "tomorrow", at(NOW - 60), at(NOW + 8 * DAY)):
        j = Job(max_stages_5h=9)
        row = j.end(j.start()[1], **{"class": "quota", "retry_not_before": reset})
        assert row["reset_at"] is None and row["hold_until"] == at(NOW + HOUR), (reset, row)
        assert j.start(NOW + HOUR - 1)[0] == "wait" and j.start(NOW + HOUR)[0] == "run", reset


def test_a_hold_is_for_its_own_lab_and_ends_at_the_bound():
    j = Job(max_stages_5h=9, max_wait_hours=1)
    j.events.append({"at": at(NOW), "job": "001", "type": "wait", "stage": "review", "lab": "gemini", "reason": "x",
                     "reset_at": None, "hold_until": at(NOW + DAY)})
    assert j.start()[0] == "run"
    j = Job(max_stages_5h=9, max_wait_hours=1)
    j.events.append({"at": at(NOW), "job": "001", "type": "wait", "stage": "review", "lab": "codex", "reason": "x",
                     "reset_at": None, "hold_until": at(NOW + 90 * DAY)})
    assert j.start(NOW + HOUR)[0] == "wait"
    assert j.start(NOW + HOUR + 1)[0] == "stop"


# ---- flat_row: no dollars ---------------------------------------------------------------------------------------

def test_a_flat_rate_row_costs_no_dollars():
    claude = {"agent": "builder", "lab": "claude", "cost_usd": 1.5, "cost_status": "reported"}
    old = {"agent": "builder", "cost_usd": 0.5}  # a row without `lab` is claude's
    flat = {"agent": "reviewer-code", "lab": "codex", "cost_usd": 4.0, "cost_status": "estimated", "estimated": True,
            "class": "ok"}
    assert labs.flat_row(claude) == claude and labs.flat_row(old) == old
    got = labs.flat_row(flat)
    assert got == {"agent": "reviewer-code", "lab": "codex", "cost_usd": 0, "cost_status": "none", "class": "ok"}, got
    assert flat["cost_usd"] == 4.0  # the caller's row is not changed
    # the sum run and intake take of a job's rows, as they are written today
    assert sum(r["cost_usd"] for r in map(labs.flat_row, (claude, old, flat))) == 2.0


if __name__ == "__main__":
    proc.LAB_ADAPTERS = {"claude", "codex"}
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    print("all passed")
