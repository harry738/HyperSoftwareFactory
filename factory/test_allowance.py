"""The merge allowance (RM-063, RM-064; RM-021 design, slice 5): sequences of merges, grades, policy revisions and
operator rows against the expected fold. An escape lowers it at once, only graded clean merges raise it, nothing rises
before an ack, and anything missing or unreadable gives L0. The report writes nothing: the tests append the rows it
says are due, as a later slice's run will.

Run from anywhere: python factory/test_allowance.py
Needs no git, Docker, network or model.
"""

import ast
import copy
import json
import random
import re
import sys
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import allowance  # noqa: E402
import autonomy  # noqa: E402
import test_autonomy as ta  # noqa: E402  its fixture home, and at()

at, REPO = ta.at, "your-org/project-alpha"


def moment(day, hour=0):
    return ta.DAY0 + timedelta(days=day, hours=hour)


def revision(day, before, after, hour=0):
    level = lambda x: None if x is None else {"merge": {"level": x}}  # noqa: E731
    return {"time": at(day, hour), "file": "projects/demo/config.json", "before": level(before), "after": level(after)}


class Log:
    """One project's rows, and run(): what a run does with them, which is to append what is due."""

    def __init__(self, start=True):
        self.engine, self.operator, self.grades, self.events = [], [], [], []
        self.revisions, self.ceiling, self.promote_after = [revision(0, "L0", "L3")], "L3", 20
        if start:
            assert [r["kind"] for r in self.run(1)] == ["start"]

    def merge(self, pr, day, hour=0, grade=None, **more):
        self.events.append({"at": at(day, hour), "job": f"{pr:03}-x", "from": "merging", "to": "merged", "pr": pr,
                            "authority": {"unattended": True}, **more})
        if grade:
            self.grades.append({"at": at(day + 14), "pr": pr, "grade": grade, "by": []})

    def streak(self, count, day=2, first=1):
        for n in range(count):
            self.merge(first + n, day, hour=n, grade="clean")

    def fold(self, engine=None):
        merges = allowance.factory_merges(self.events, [])
        return allowance.fold(self.engine if engine is None else engine, self.operator, self.grades, merges,
                              self.revisions, self.ceiling)

    def due(self, day, found=(), hour=0):
        return allowance.due(self.fold(), list(found) if isinstance(found, tuple) else found, moment(day, hour), REPO,
                             self.promote_after, "abc.def")

    def run(self, day, found=(), hour=0):
        rows = self.due(day, found, hour)
        self.engine += rows
        return rows

    def level(self):
        state = self.fold()
        assert not state["problems"], state["problems"]
        return state["level"]

    def ack(self, pr, day, hour=0):
        self.operator.append({"at": at(day, hour), "kind": "ack", "pr": pr, "root_cause": "no test for empty input"})

    def release(self, hold, day, hour=0):
        self.operator.append({"at": at(day, hour), "kind": "release", "hold_at": hold["at"]})


def merged_pr(number, title, day, body="", hour=0):
    return {"number": number, "title": title, "body": body, "mergedAt": at(day, hour)}


def may_merge(level):
    return autonomy.lowest(level, "L3-probation") == "L3-probation"


def test_an_empty_log_is_l0_and_only_a_raised_grant_starts_it():
    log = Log(start=False)
    assert log.level() == "L0", "a grant alone is no allowance"
    log.revisions = []
    assert log.run(1) == [] and log.level() == "L0"
    for before, after in (("L0", "L2"), ("L3", "L3"), ("L4", "L3"), (None, "L3"), ("L0", "l3"), ("L0", "L3-probation"),
                          ("L0", None)):
        log.revisions = [revision(0, before, after)]  # (None, "L3"): no revision before it shows a raise
        assert log.run(1) == [], (before, after)
    log.revisions = [revision(0, "L0", "L3")]
    assert log.run(1) == [{"at": at(1), "kind": "start", "from": "L0", "to": "L3-probation",
                           "because": {"source": "grant"}, "who": "engine", "policy_id": "abc.def"}]
    assert log.level() == "L3-probation" and may_merge(log.level())
    assert log.run(2) == [], "started once"


def test_the_allowance_is_never_above_the_ceiling():
    log = Log()
    for ceiling, want in (("L3", "L3-probation"), ("L4", "L3-probation"), ("L2", "L2"), ("L0", "L0"), ("bad", "L0"), (None, "L0")):
        log.ceiling = ceiling
        assert log.level() == want, ceiling
    merges = allowance.factory_merges(log.events, [])
    assert allowance.fold(log.engine, [], [], merges, log.revisions)["level"] == "L0", "no ceiling given is L0"
    low = Log(start=False)
    low.ceiling = "L2"  # the grant was lowered again, or the project has not earned L3
    assert low.run(1) == [] and low.level() == "L0"


def test_the_ceiling_is_the_lowest_of_grant_central_and_earned():
    def ceiling(level, top, earned):
        return allowance.ceiling({"merge": {"level": level}}, {"merge": {"max_level": top}}, earned)

    assert ceiling("L3", "L3", "L3") == ("L3", None) and ceiling("L3", "L4", "L1") == ("L1", None)
    assert ceiling("L1", "L3", "L3") == ("L1", None)
    level, why = ceiling("L3", "L2", "L3")
    assert level == "L0" and "max_level" in why, "a grant above the central one is invalid, not clipped"
    for level, top in (("l3", "L3"), ("L3-probation", "L3"), (3, "L3"), ("L3", "all"), (["L3"], "L3")):
        got, why = ceiling(level, top, "L3")
        assert got == "L0" and why, (level, top)
    for config, central in (({}, {}), ({"merge": "L3"}, {"merge": {"max_level": "L3"}}), ({"merge": {"level": "L3"}}, {})):
        assert allowance.ceiling(config, central, "L3")[0] == "L0", (config, central)
    assert allowance.ceiling({}, {}, "L3") == ("L0", None), "no grant is not a problem"


def test_a_revert_on_day_2_drops_the_allowance_that_day_and_blocks_the_next_merge():
    log = Log()
    log.merge(123, 2)
    assert log.run(2, hour=1) == [] and may_merge(log.level())
    rows = log.run(2, [merged_pr(130, "Revert #123: main is red", 2, hour=5)], hour=6)
    assert rows == [{"at": at(2, 6), "kind": "drop", "from": "L3-probation", "to": "L2",
                     "because": {"source": "early-escape", "pr": 123, "grade": "reverted", "by": [130]},
                     "who": "engine", "policy_id": "abc.def"}], rows
    assert log.level() == "L2" and not may_merge(log.level())
    assert log.run(2, [merged_pr(130, "Revert #123: main is red", 2, hour=5)], hour=7) == [], "dropped for once"
    log.grades.append({"pr": 123, "grade": "reverted", "by": [130]})
    assert log.run(17) == [], "the 14-day grade confirms it, and does not drop again"


def test_a_graded_escape_drops_and_a_full_allowance_drops_below_merging():
    for grade in ("reverted", "hot-fixed"):
        log = Log()
        log.streak(20)
        assert [r["kind"] for r in log.run(20)] == ["promote"] and log.level() == "L3"
        log.merge(50, 21, grade=grade)
        rows = log.run(40)
        assert [(r["kind"], r["from"], r["to"], r["because"]["source"]) for r in rows] == [("drop", "L3", "L2", "grade")]
        assert log.level() == "L2"


def test_two_escapes_in_one_run_each_need_their_ack():
    log = Log()
    log.merge(1, 2)
    log.merge(2, 2, hour=1)
    rows = log.run(3, [merged_pr(9, "Revert two", 3, "Reverts #1 and your-org/project-alpha#2")])
    assert [(r["from"], r["to"], r["because"]["pr"]) for r in rows] == [("L3-probation", "L2", 1), ("L2", "L1", 2)]
    log.ack(1, 4)
    log.revisions += [revision(5, "L3", "L0"), revision(6, "L0", "L3")]
    assert log.fold()["unacked"] == [2] and log.run(7) == []
    log.ack(2, 8)
    assert [r["kind"] for r in log.run(9)] == ["start"]


def test_nothing_rises_before_the_ack_whatever_the_grant_does():
    log = Log()
    log.merge(1, 2)
    log.run(3, [merged_pr(9, "Fix the crash from #1", 3)])
    assert log.level() == "L2"
    log.revisions += [revision(4, "L3", "L0"), revision(5, "L0", "L3")]  # lowered and raised to skip the ack
    log.streak(20, day=6, first=100)
    assert log.run(30) == [] and log.level() == "L2"
    for bad in ({"pr": 2}, {"pr": "1"}, {"pr": True}, {"root_cause": ""}, {"root_cause": None}, {"root_cause": "  "}):
        log.ack(1, 31)
        log.operator[-1].update(bad)
        assert log.fold()["unacked"] == [1] and log.run(32) == [], bad
    log.operator = []
    log.ack(1, 2, hour=12)  # dated before the drop: it cannot be about it
    assert log.run(32) == []
    log.ack(1, 33)
    assert log.level() == "L2", "an ack alone gives nothing back"
    assert [(r["kind"], r["to"]) for r in log.run(34)] == [("start", "L3-probation")]


def test_a_lost_log_does_not_forget_an_escape():
    log = Log()
    log.merge(1, 2, grade="reverted")
    log.run(20)
    log.ack(1, 21)
    log.engine = []  # allowance.jsonl is gone, and the raise of the grant is newer than any start on record
    assert log.level() == "L0"
    assert [(r["kind"], r["to"]) for r in log.run(22)] == [("drop", "L0")] and log.run(23) == []
    log.ack(1, 24)
    log.revisions += [revision(25, "L3", "L0"), revision(26, "L0", "L3")]
    assert [r["kind"] for r in log.run(27)] == ["start"]


def test_a_raise_older_than_the_drop_does_not_restart_it():
    log = Log()
    log.revisions.append(revision(2, "L3", "L4"))  # raised while on probation: nothing to start
    assert log.run(3) == []
    log.merge(1, 3)
    log.run(4, [merged_pr(9, "Revert #1", 4)])
    log.ack(1, 5)
    assert log.run(6) == [] and log.level() == "L2", "the operator's last raise came before the escape"
    log.revisions += [revision(7, "L4", "L0"), revision(8, "L0", "L3")]
    assert [r["kind"] for r in log.run(9)] == ["start"]
    log = Log()
    log.merge(1, 3)
    log.run(4, [merged_pr(9, "Revert #1", 4)])
    log.ack(1, 5)
    log.revisions.append(revision(4, "L0", "L3"))
    assert log.run(6) == [], "nothing says a raise in the drop's own second came after it"


def test_the_grant_cannot_restart_an_allowance_that_stands():
    log = Log()
    log.streak(20)
    log.run(20)
    log.revisions += [revision(21, "L3", "L0"), revision(22, "L0", "L3")]
    log.ceiling = "L0"
    assert log.level() == "L0"
    log.ceiling = "L3"
    assert log.run(23) == [] and log.level() == "L3"


def test_twenty_clean_graded_merges_end_probation():
    log = Log()
    log.streak(19)
    assert log.fold()["streak"] == 19 and log.run(20) == []
    log.merge(20, 3, grade="clean")
    log.ceiling = "L2"
    assert log.run(20) == [], "never above the ceiling"
    log.ceiling = "L3"
    rows = log.run(20)
    assert [(r["kind"], r["from"], r["to"], r["because"]) for r in rows] == [
        ("promote", "L3-probation", "L3", {"source": "streak", "count": 20})], rows
    assert log.level() == "L3" and log.fold()["streak"] == 0, "the count starts again"
    log.streak(40, day=21, first=100)
    log.ceiling = "L4"
    assert log.run(60) == [], "nothing promotes to L4: no evidence for it is computed"


def test_an_ungraded_merge_in_the_middle_stops_the_streak():
    log = Log()
    log.streak(5)
    log.merge(50, 3)  # no grading row yet
    log.streak(20, day=4, first=100)
    assert log.fold()["streak"] == 5 and log.run(30) == [] and log.level() == "L3-probation"
    log.grades.append({"pr": 50, "grade": "clean"})
    assert log.fold()["streak"] == 26 and [r["kind"] for r in log.run(31)] == ["promote"]


def test_an_ungraded_merge_stops_the_streak_wherever_the_clock_put_it():
    for day, hour in ((1, 0), (0, 23)):  # in the start row's own second, and before it: the clock was set back
        log = Log()
        log.merge(500, day, hour)
        log.streak(20)
        state = log.fold()
        assert state["streak"] == 0 and [m["pr"] for m in state["ungraded"]] == [500], (day, hour, state["streak"])
        assert log.run(30) == [] and log.level() == "L3-probation"
        log.grades.append({"pr": 500, "grade": "clean"})
        assert log.fold()["streak"] == 20, "graded clean: it is not one of the 20, and no longer stops them"
    log = Log()
    log.merge(500, 1, authority=None)  # in the start's own second it may have been made under the allowance
    log.streak(20)
    assert log.fold()["streak"] == 0 and log.run(30) == []


def test_the_streak_is_in_merge_order_not_in_the_order_of_the_logs():
    log = Log()
    log.streak(3, day=5, first=10)
    log.merge(1, 2)  # merged first, logged last and not graded
    assert log.fold()["streak"] == 0
    log.grades = [{"pr": 1, "grade": "clean"}, *log.grades]
    assert log.fold()["streak"] == 4


def test_a_grade_it_does_not_know_or_two_that_differ_are_not_clean():
    for rows in ([{"pr": 1, "grade": "good"}], [{"pr": 1, "grade": None}], [{"pr": "1", "grade": "clean"}],
                 [{"pr": True, "grade": "clean"}], [{"pr": 1, "grade": ["clean"]}]):
        log = Log()
        log.merge(1, 2)
        log.grades = rows
        assert log.fold()["streak"] == 0 and log.fold()["scan_since"] == at(2), rows  # and it is still scanned
    log.grades = [{"pr": 1, "grade": "clean"}, {"pr": 1, "grade": "reverted"}]
    assert [r["kind"] for r in log.run(20)] == ["drop"]


def test_only_the_factorys_own_unattended_merges_count():
    log = Log()
    log.merge(1, 2, grade="clean", authority={"unattended": False, "reasons": ["merged by hand"]})
    log.merge(2, 2, grade="reverted", authority={"unattended": False})
    log.merge(3, 2, grade="reverted", **{"from": "needs-human", "authority": None})
    log.merge(4, 2, grade="clean", type="note")
    assert log.fold()["streak"] == 0 and log.run(20) == [], "a person's merges neither count nor drop"
    log.merge(5, 3, grade="clean")
    log.merge(5, 3, hour=1)  # one PR is one merge
    assert log.fold()["streak"] == 1
    log.merge(6, 4, grade="clean", authority=None)  # the factory merged it, and nothing says under what authority
    log.merge(7, 5, grade="clean")
    assert log.fold()["streak"] == 1, "an unrecorded authority ends the streak"
    log.grades[-2]["grade"] = "reverted"
    assert [r["because"]["pr"] for r in log.run(30)] == [6], "and its escape drops"
    old = Log(start=False)
    old.merge(1, 0, grade="reverted", authority=None)  # from before there was an allowance at all
    assert [r["kind"] for r in old.run(1)] == ["start"]
    assert old.run(2) == [] and old.fold()["merges"] == [], "nor does the start make it the allowance's own"


def test_a_merge_with_no_pr_or_time_is_a_problem():
    for bad in ({"pr": None}, {"pr": "7"}, {"at": None}, {"at": "2026-01-02"}):
        log, problems = Log(), []
        log.merge(7, 2)
        log.events[-1].update(bad)
        allowance.factory_merges(log.events, problems)
        assert len(problems) == 1 and "007-x" in problems[0], (bad, problems)


def test_an_unreadable_scan_holds_once_until_the_operator_releases_it():
    full = [merged_pr(1000 + n, "Docs", 3) for n in range(allowance.LIMIT)]
    for found in (None, {}, "[]", full, [{"number": 9}], [None], [{**merged_pr(9, "Docs", 3), "number": "9"}],
                  [{**merged_pr(9, "Docs", 3), "mergedAt": None}], [{**merged_pr(9, "Docs", 3), "title": None}],
                  [{**merged_pr(9, "Docs", 3), "body": 5}], [{**merged_pr(9, "Docs", 3), "body": []}],
                  [{k: v for k, v in merged_pr(9, "Docs", 3).items() if k != "body"}]):  # nobody asked for the body
        log = Log()
        assert log.run(2, found) == [], "no ungraded merge: nothing to scan for"
        log.merge(1, 2)
        assert log.fold()["scan_since"] == at(2)
        rows = log.run(3, found)
        assert [(r["kind"], r["from"], r["to"], r["because"]) for r in rows] == [
            ("hold", "L3-probation", "L3-probation", {"source": "escape-scan-unreadable"})], (str(found)[:60], rows)
        assert log.fold()["holds"] == rows and log.level() == "L3-probation"
        assert log.run(4, found) == [], "one hold, not one per run"
    assert log.run(4) == [] and log.fold()["holds"] == rows, "a scan that works does not lift it"
    log.release(rows[0], 5)
    assert log.fold()["holds"] == []
    assert [r["kind"] for r in log.run(6, None)] == ["hold"], "and a new failure holds again"


def test_a_pr_with_no_body_is_still_readable():
    log = Log()
    log.merge(1, 2)
    assert log.run(3, [{**merged_pr(9, "Docs", 3), "body": None}]) == []


def test_release_lifts_only_the_hold_it_names_and_never_a_drop():
    log = Log()
    first = {"at": at(2), "kind": "hold", "from": "L3-probation", "to": "L3-probation", "because": {"source": "watch", "pr": 1}}
    second = {**first, "at": at(3), "because": {"source": "watch", "pr": 2}}
    log.engine += [first, second]
    log.release(second, 4)
    assert log.fold()["holds"] == [first], "the older hold still stands"
    log.operator.append({"at": at(4, 1), "kind": "release", "hold_at": at(2, 1)})
    log.operator.append({"at": at(1, 1), "kind": "release", "hold_at": at(2)})  # dated before the hold
    state = log.fold()
    assert state["holds"] == [first] and len(state["notes"]) == 2, state
    log.merge(1, 2)
    log.run(5, [merged_pr(9, "Revert #1", 5)])
    log.release(first, 6)
    state = log.fold()
    assert state["holds"] == [first] and "outstanding" in state["notes"][-1], "ignored while a drop has no ack"
    log.ack(1, 7)
    assert log.fold()["holds"] == [first], "the ack does not make the earlier release good"
    log.release(first, 8)
    assert log.fold()["holds"] == [] and log.level() == "L2", "released, and as low as the drop left it"


def test_two_holds_of_one_second_are_told_apart_by_their_pr():
    log = Log()
    holds = [{"at": at(2), "kind": "hold", "because": {"source": "watch", "pr": n}} for n in (1, 2)]
    log.engine += holds
    log.release(holds[0], 3)  # names the second, and so neither of them
    assert log.fold()["holds"] == holds
    log.operator[-1]["pr"] = 2
    assert log.fold()["holds"] == holds[:1]
    log.operator[-1]["pr"] = 3
    assert log.fold()["holds"] == holds


def test_nothing_rises_while_held():
    log = Log()
    log.streak(20)
    log.engine.append({"at": at(3), "kind": "hold", "from": "L3-probation", "to": "L3-probation", "because": {}})
    assert log.run(20) == []
    log.release(log.engine[-1], 21)
    assert [r["kind"] for r in log.run(22)] == ["promote"]


def test_a_rise_never_shares_a_second_with_the_newest_row():
    log = Log()
    log.merge(1, 2)
    log.run(3, [merged_pr(9, "Revert #1", 3)])
    log.revisions += [revision(4, "L3", "L0"), revision(5, "L0", "L3")]
    log.ack(1, 6)
    assert log.run(6) == [], "in the same second the start would sort before the ack, and the log would not add up"
    assert [r["kind"] for r in log.run(6, hour=1)] == ["start"] and log.level() == "L3-probation"


def test_a_run_whose_clock_was_set_back_adds_rows_the_log_accepts():
    second = 1 / 3600
    for newest in (0, 0.5 * second):  # a person may write a time with a fraction of a second
        log = Log()  # started at day 1
        log.merge(1, 1, hour=5 * second)
        if newest:
            log.operator.append({"at": moment(1, newest).isoformat(), "kind": "ack", "pr": 7, "root_cause": "x"})
        rows = log.run(1, [merged_pr(9, "Revert #1", 1, hour=6 * second)], hour=-10 * second)
        assert [(r["kind"], r["at"]) for r in rows] == [("drop", at(1, second))], (newest, rows)
        assert log.level() == "L2" and log.fold()["unacked"] == [1], "it follows the newest row, so the escape is on record"
        assert log.run(2) == []
        log.ack(1, 3)
        log.revisions += [revision(4, "L3", "L0"), revision(5, "L0", "L3")]
        assert [r["kind"] for r in log.run(6)] == ["start"] and log.level() == "L3-probation"
    log = Log()
    log.merge(1, 1, hour=5 * second)
    hold = log.run(1, None, hour=-10 * second)
    log.release(hold[0], 1, hour=second)  # the release shares the hold's second, and the clock is still behind
    assert log.fold()["holds"] == []
    again = log.run(1, None, hour=-9 * second)
    assert [r["kind"] for r in again] == ["hold"] and log.fold()["holds"] == again, "a second hold, not the released one"
    log.release(again[0], 2)
    assert log.fold()["holds"] == [], "each hold has a second of its own, so its release can name it"
    log = Log(start=False)
    log.engine = [{"at": at(1), "kind": "hold", "because": {"source": "watch"}}]
    log.release(log.engine[0], 1, hour=second)
    assert log.run(1) == [], "a rise waits until the clock has passed the newest row"
    assert [r["kind"] for r in log.run(2)] == ["start"]


def test_a_recorded_start_needs_a_raise_of_the_grant_on_record():
    for revisions in ([], [revision(0, None, "L3")], [revision(0, "L0", "L2")], [revision(0, "L4", "L3")],
                      [revision(2, "L0", "L3")],  # made the day after the start
                      [{**revision(0, "L0", "L3"), "time": None}]):
        log = Log()
        log.revisions = revisions
        state = log.fold()
        assert (state["level"], state["recorded"]) == ("L0", "L0") and "start" in state["problems"][0], (revisions, state)
        assert log.due(3) == [], revisions
    log = Log()
    log.merge(1, 2)
    log.run(3, [merged_pr(9, "Revert #1", 3)])
    log.ack(1, 4)
    log.engine.append({**log.engine[0], "at": at(5), "from": "L2"})  # a second start on the first raise
    assert log.fold()["level"] == "L0" and log.fold()["problems"]
    log.revisions += [revision(4, "L3", "L0"), revision(4, "L0", "L3", hour=1)]
    assert log.level() == "L3-probation"


def test_a_recorded_promote_needs_the_clean_merges_it_names():
    def promoted(change, count=20, grade="clean"):
        log = Log()
        log.streak(20)
        log.engine.append({"at": at(17), "kind": "promote", "from": "L3-probation", "to": "L3",
                           "because": {"source": "streak", "count": count}})
        change(log)
        state = log.fold()
        assert (state["level"] == "L3") == (state["problems"] == []), state
        return state["level"]

    assert promoted(lambda log: None) == "L3"
    assert promoted(lambda log: log.merge(50, 16)) == "L3", "a merge that came after the twenty"
    assert promoted(lambda log: log.grades.append({"at": at(40), "pr": 3, "grade": "reverted"})) == "L3", "it was clean then"
    assert promoted(lambda log: None, count=5) == "L3", "the project may have asked for fewer that day"
    for change in (lambda log: log.events.clear(), lambda log: log.grades.clear(), lambda log: log.events.pop(),
                   lambda log: log.grades[7].update(grade="hot-fixed"), lambda log: log.grades[7].update(at=at(18)),
                   lambda log: log.grades[7].pop("at"), lambda log: log.events[7].update(authority=None),
                   lambda log: log.engine[1].update(at=at(3)), lambda log: log.engine[1].update(because={"source": "streak"})):
        assert promoted(change) == "L0", log_line(change)
    for count in (21, 4, 0, -1, None, "20", True, 20.0):  # more than there are, or fewer than any project may ask for
        assert promoted(lambda log: None, count=count) == "L0", count


def log_line(change):
    return change.__code__.co_firstlineno, change.__code__.co_names


def test_a_grade_or_a_raise_from_a_fast_clock_backs_the_row_that_rested_on_it():
    log = Log()
    log.streak(20)
    ahead = autonomy.SKEW.total_seconds() / 3600  # the reader takes a row up to that far ahead
    log.grades[-1]["at"] = at(20, ahead)
    assert [r["kind"] for r in log.run(20)] == ["promote"] and log.level() == "L3"
    log = Log(start=False)
    log.revisions = [revision(1, "L0", "L3", hour=ahead)]
    assert log.run(1) == [], "a start dated before its raise would leave the raise newer than a drop"
    assert [r["kind"] for r in log.run(1, hour=ahead)] == ["start"]
    h = home(log)
    h.revisions[-1]["time"] = log.revisions[0]["time"]
    rep = allowance.report(h.write().path, "demo", [], moment(1))  # and then the clock is set back
    assert (rep["recorded"], rep["due"]) == ("L3-probation", []) and not [p for p in rep["problems"] if "start" in p], rep


def test_whatever_the_clock_does_the_log_accepts_every_row_that_is_due():
    second, kinds = 1 / 3600, set()
    for seed in range(300):
        rng, log, now, grant, pr, reverted = random.Random(seed), Log(start=False), 24.0, "L0", 0, []
        log.promote_after, log.revisions, merged = 5, [], []

        def clock():  # up to half of autonomy.SKEW off, either way
            return now + rng.choice((0, 0, -25, -3, 3, 25)) * second

        for _ in range(60):  # every other history within minutes, where a step of the clock changes the order of the rows
            now += rng.choice((0, 0, second, 20 * second, *((1, 24, 120) if seed % 2 else ())))
            what = rng.choice(("merge", "merge", "grade", "grade", "revert", "ack", "release", "grant", "run", "run", "run"))
            if what == "merge":
                pr += 1
                log.merge(pr, 0, hour=clock())
                merged.append((pr, now))
            elif what == "grade":
                log.grades += [{"at": at(0, clock()), "pr": n, "grade": "reverted" if n in reverted else "clean"}
                               for n, then in merged if now - then >= 14 * 24 and n not in {g["pr"] for g in log.grades}]
            elif what == "revert" and pr and rng.random() < 0.3:
                reverted.append(pr)
            elif what == "ack":
                for n in log.fold()["unacked"]:
                    log.ack(n, 0, hour=clock())
            elif what == "release":
                for hold in log.fold()["holds"]:
                    log.release(hold, 0, hour=clock())
            elif what == "grant":
                log.revisions += [revision(0, grant, "L0", hour=clock()), revision(0, "L0", "L3", hour=clock())]
                grant = "L3"
            elif what == "run":
                found = None if rng.random() < 0.1 else tuple(merged_pr(9000 + n, f"Revert #{n}", 0, hour=now) for n in reverted)
                kinds |= {r["kind"] for r in log.run(0, found, hour=clock())}
                assert log.fold()["problems"] == [], (seed, log.fold()["problems"])
    assert kinds == {"start", "drop", "promote", "hold"}, kinds


def test_a_log_that_does_not_add_up_is_l0():
    start = Log().engine[0]
    row = lambda kind, old, new, day=2, **because: {  # noqa: E731
        "at": at(day), "kind": kind, "from": old, "to": new, "because": because}
    drop = row("drop", "L3-probation", "L2", pr=1)
    for engine in ([row("promote", "L0", "L3")], [row("start", "L0", "L3")], [start, {**start, "at": at(2)}],
                   [start, drop, row("start", "L2", "L3-probation", 3)],  # before the ack
                   [start, drop, row("promote", "L2", "L3", 3)], [start, row("promote", "L3-probation", "L4")],
                   [start, row("promote", "L2", "L3")], [start, row("drop", "L3-probation", "L3", pr=1)],
                   [start, row("drop", "L3-probation", "L2")], [start, row("drop", "L3-probation", "L2", pr="1")],
                   [start, {**drop, "because": None}], [start, {**drop, "from": "L3"}], [start, row("raise", "L0", "L3")],
                   [start, {**drop, "kind": None}], [{**start, "at": None}], [{**start, "at": "soon"}]):
        log = Log()
        log.revisions += [revision(2, "L3", "L0", hour=1), revision(2, "L0", "L3", hour=2)]  # so a second start has its raise
        state = log.fold(engine)
        assert state["level"] == "L0" and state["problems"], (engine[-1], state)
        assert "does not follow" in state["problems"][0] or "no `at` time" in state["problems"][0], (engine[-1], state["problems"])
        assert allowance.due(state, [], moment(9), REPO, 20, None) == [], "nothing is added to a log that is wrong"
    log = Log()
    log.operator = [{"kind": "ack", "pr": 1, "root_cause": "x"}]  # no time: it cannot be placed
    assert log.fold()["level"] == "L0"


def test_promote_after_is_the_projects_or_twenty():
    for merge, want in (({}, 20), ({"promote_after": 5}, 5), ({"promote_after": 100}, 100), ({"promote_after": 4}, None),
                        ({"promote_after": 101}, None), ({"promote_after": True}, None), ({"promote_after": "20"}, None),
                        ("x", None)):
        assert allowance.promote_after({"merge": merge}) == want, merge
    assert allowance.promote_after({}) == 20
    log = Log()
    log.promote_after = None  # an invalid value never promotes
    log.streak(100)
    assert log.run(30) == []


def grade_script():
    """The rules of factory/bin/grade as functions. The script reads its project when imported, so only they are taken."""
    names = {"when", "_normalize_repo", "cites_pr", "grade"}
    tree = ast.parse((HERE / "bin" / "grade").read_text(encoding="utf-8"))
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in tree.body} == names
    hits = []
    fake = types.SimpleNamespace(run=lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=json.dumps(hits)))
    space = {"re": re, "json": json, "sys": sys, "datetime": datetime, "timedelta": timedelta, "subprocess": fake, "GH": [],
             "REPO": None, "LIMIT": 100, "WINDOW": timedelta(days=14), "PROJECT_REPO": f"https://github.com/{REPO}.git"}
    exec(compile(tree, "grade", "exec"), space)  # noqa: S102 - this repo's own file
    return space, hits


def test_the_early_scan_uses_grades_rules():
    space, hits = grade_script()
    merge = {"at": at(2, 12), "pr": 10, "unattended": True}
    texts = ["#10", "#100", "x#10", "your-org/project-alpha#10", "Your-Org/Project-Alpha#10", "other/repo#10",
             "https://github.com/your-org/project-alpha/pull/10", "https://github.com/other/repo/pull/10", "/pull/10",
             "/pull/101", "10", ""]
    seen = set()
    for title in ("Revert the change", "revert", "Fix the crash", "Prefix it", "Docs", "A hotfix", "Undo and FIXES"):
        for text in texts:
            for day, hour in ((2, 13), (2, 11), (16, 12), (16, 13), (30, 0)):
                hits[:] = [merged_pr(20, title, day, text, hour)]
                want = space["grade"](merge, merge["at"])
                got = allowance.escape(merge, hits, f"git@github.com:{REPO}.git")
                assert (got or ("clean", [])) == want, (title, text, day, hour, got, want)
                seen.add(want[0])
    assert seen == {"clean", "reverted", "hot-fixed"}
    hits[:] = [merged_pr(10, "Revert #10", 3)]
    assert allowance.escape(merge, hits, REPO) is None, "a PR does not revert itself"
    for repo in (REPO, f"https://github.com/{REPO}", f"https://github.com/{REPO}.git/", f"git@github.com:{REPO}.git",
                 f"ssh://git@github.com/{REPO}.git", "Your-Org/Project-Alpha", "", None, "project-alpha"):
        for text in texts:
            assert allowance.cites(text, 10, repo) == space["cites_pr"](text, 10, repo), (repo, text)
    for text in ("a" * 50 + "#10", "a/b/c#10", "x/your-org/project-alpha#10", "a/b#1010 a/b#10", "a/b#10 #10", "-/-#10",
                 "your-org/project-alpha/pull/10/files", "other/repo/pull/10#10", "http://h/your-org/project-alpha/pull/10"):
        assert allowance.cites(text, 10, REPO) == space["cites_pr"](text, 10, REPO), text
    # the scan asks once for every merge, so it also sees PRs from before this one: grade's search never does
    assert allowance.escape(merge, [merged_pr(9, "Revert x, as #10 will", 1)], REPO) is None


def test_a_long_word_in_a_pr_body_does_not_stall_the_scan():
    n = 65536  # the longest body GitHub takes; quadratic, one of these takes over a minute
    for word in ("a" * n, "a/" * (n // 2), "a" * (n // 2) + "/" + "b" * (n // 2), "a/b" * (n // 3), "#" * n, "/pull/" * (n // 6)):
        began = time.monotonic()
        assert not allowance.cites(f"Docs 10\n{word}", 10, REPO), word[:20]
        assert time.monotonic() - began < 5, (word[:20], time.monotonic() - began)


def home(log):
    """A fixture home that has earned L3, with log's rows in it."""
    h = ta.full()
    h.config.update({"repo": REPO, "merge": {"level": "L3"}})
    h.central = {"merge": {"max_level": "L3"}}
    h.revisions.append({"rev": 2, **revision(31, "L0", "L3")})
    h.operator += log.operator
    h.events += log.events
    h.grading += log.grades
    h.write()
    (h.folder / "allowance.jsonl").write_text("".join(json.dumps(r) + "\n" for r in log.engine), encoding="utf-8")
    return h


def started():
    log = Log(start=False)
    log.revisions = [revision(31, "L0", "L3")]
    log.run(32)
    return log


def test_the_report_puts_the_pieces_together():
    rep = allowance.report(home(started()).path, "demo", [], ta.NOW)
    assert (rep["earned"], rep["allowance"], rep["due"], rep["problems"]) == ("L3", "L3-probation", [], []), rep
    assert (rep["version"], rep["project"], rep["computed_at"], rep["holds"], rep["unacked"], rep["streak"]) == (
        1, "demo", at(90), [], [], 0), rep
    json.dumps(rep, allow_nan=False)
    h = home(started())
    del h.central["merge"]
    h.write()
    assert allowance.report(h.path, "demo", [], ta.NOW)["allowance"] == "L0", "no central max_level"


def test_the_report_shows_each_ack_and_release_it_counts_and_who_wrote_it():
    log = started()
    log.merge(900, 40)
    log.run(41, [merged_pr(901, "Revert #900", 41)])
    log.engine.append({"at": at(42), "kind": "hold", "from": "L2", "to": "L2", "because": {"source": "watch", "pr": 900}})
    assert allowance.report(home(log).path, "demo", [], ta.NOW)["operator"] == []
    ack = {"at": at(43), "kind": "ack", "pr": 900, "root_cause": "no test", "who": "someone@host"}
    release = {"at": at(44), "kind": "release", "hold_at": at(42), "pr": 900, "who": "op@host"}
    log.operator = [ack, {**release, "nonce": "n"}, {**ack, "at": at(45), "who": "late@host"}]
    rep = allowance.report(home(log).path, "demo", [], ta.NOW)
    assert (rep["unacked"], rep["holds"], rep["problems"], rep["allowance"]) == ([], [], [], "L2"), rep
    assert rep["operator"] == [{**ack, "via": "hand edit"}, {**release, "via": "factory record"}], rep["operator"]
    assert len(rep["notes"]) == 1 and at(45) in rep["notes"][0], "one that lifts nothing is not counted"
    del log.operator[0]["who"]
    assert allowance.report(home(log).path, "demo", [], ta.NOW)["operator"][0]["who"] is None, "it says nobody signed it"


def test_the_report_rests_on_one_state_of_the_home():
    h, read, configs, real = home(Log(start=False)), [], [], (autonomy.read, autonomy.read_config, autonomy.report)
    ungranted = {k: v for k, v in h.config.items() if k != "merge"}

    def note(seen, fn):
        return lambda path, *a, **k: (seen.append(path), fn(path, *a, **k))[1]

    def racing(*a, **k):
        got = real[2](*a, **k)
        (h.path / "projects/demo/config.json").write_text(json.dumps(granted), encoding="utf-8")  # the operator saves L3
        return got

    granted, h.config = h.config, ungranted
    h.write()
    before = autonomy.report(h.path, "demo", ta.NOW)["policy_id"]
    autonomy.read, autonomy.read_config, autonomy.report = note(read, real[0]), note(configs, real[1]), racing
    try:
        rep = allowance.report(h.path, "demo", [], ta.NOW)
    finally:
        autonomy.read, autonomy.read_config, autonomy.report = real
    assert (rep["policy_id"], rep["ceiling"], rep["due"]) == (before, "L0", []), "a start under a policy with no grant"
    assert len(read) == len(set(read)) == 7 and len(configs) == len(set(configs)) == 2, (read, configs)
    rep = allowance.report(h.path, "demo", [], ta.NOW)
    assert rep["policy_id"] != before and [r["policy_id"] for r in rep["due"]] == [rep["policy_id"]], rep
    assert set(rep["inputs"]) == {Path(p).name for p in ta.FILES.values()} | {"allowance.jsonl"}, rep["inputs"]


def test_nothing_is_due_while_there_is_a_problem():
    log = started()
    log.merge(900, 40)
    h, revert = home(log), [merged_pr(901, "Revert #900", 41)]
    assert [r["kind"] for r in allowance.report(h.path, "demo", revert, ta.NOW)["due"]] == ["drop"]
    h.central["merge"]["max_level"] = "all"
    rep = allowance.report(h.write().path, "demo", revert, ta.NOW)
    assert rep["problems"] and (rep["allowance"], rep["due"]) == ("L0", []), "a person repairs what is wrong first"


def test_a_due_drop_or_hold_counts_at_once_and_a_due_rise_only_when_recorded():
    rep = allowance.report(home(Log(start=False)).path, "demo", [], ta.NOW)
    assert [r["kind"] for r in rep["due"]] == ["start"] and rep["allowance"] == "L0", rep
    h = home(Log(start=False))
    h.revisions[-1]["time"] = at(91)  # a raise dated after now would stay newer than any drop
    assert allowance.report(h.write().path, "demo", [], ta.NOW)["due"] == []
    h.revisions.insert(1, {"rev": 2, **revision(31, "L0", "L3")})  # nor does it hold back the raise that is due
    assert [r["kind"] for r in allowance.report(h.write().path, "demo", [], ta.NOW)["due"]] == ["start"]
    h = home(started())
    h.revisions.pop()  # the log says it started, and no raise is on record
    rep = allowance.report(h.write().path, "demo", [], ta.NOW)
    assert (rep["allowance"], rep["daily_cap"], len(rep["problems"])) == ("L0", 0, 1) and "start" in rep["problems"][0], rep
    h = home(Log(start=False))
    h.revisions[-1]["file"] = "projects/other/config.json"  # another project's grant was raised, not this one's
    assert allowance.report(h.write().path, "demo", [], ta.NOW)["due"] == []
    log = started()
    log.merge(900, 40)
    h = home(log)
    revert = [merged_pr(901, "Revert #900", 41)]
    rep = allowance.report(h.path, "demo", revert, ta.NOW)
    assert [r["kind"] for r in rep["due"]] == ["drop"] and rep["allowance"] == "L2" and rep["unacked"] == [900], rep
    assert rep["due"][0]["policy_id"] == rep["policy_id"] and rep["due"][0]["at"] == at(90), rep
    rep = allowance.report(h.path, "demo", now=ta.NOW)  # nobody asked GitHub: not the same as finding nothing
    assert [r["kind"] for r in rep["due"]] == ["hold"] and len(rep["holds"]) == 1, rep
    assert rep["scan_since"] == at(40), rep


def test_a_scan_for_a_repo_it_cannot_name_holds():
    """GitHub's Revert button cites the PR as owner/name#N. Without the project's own owner/name that could be any repo's."""
    log = started()
    log.merge(900, 40)
    h, button = home(log), merged_pr(901, 'Revert "Add the pager"', 41, f"Reverts {REPO}#900")

    def report(repo, found):
        h.config["repo"] = repo
        return allowance.report(h.write().path, "demo", found, ta.NOW)

    for repo in (REPO, f"https://github.com/{REPO}", f"https://github.com/{REPO}.git/", f"git@github.com:{REPO}.git",
                 f"ssh://git@github.com:22/{REPO}", "Your-Org/Project-Alpha"):
        rep = report(repo, [button])
        assert ([r["kind"] for r in rep["due"]], rep["allowance"], rep["unacked"]) == (["drop"], "L2", [900]), (repo, rep)
    for repo in (None, "", 5, [REPO], "/srv/git/project-alpha", "C:\\src\\project-alpha", "C:/src/project-alpha",
                 "../project-alpha", "project-alpha", "https://github.com/project-alpha", f"https://github.com/{REPO}/tree/main",
                 f"{REPO}/.git", f"{REPO} or so"):
        for found in ([button], []):
            rep = report(repo, found)
            assert [(r["kind"], r["because"]["source"]) for r in rep["due"]] == [("hold", "escape-scan-unreadable")], (repo, rep)
            assert len(rep["holds"]) == 1 and "repo" in rep["due"][0]["because"]["why"], (repo, rep["due"])
        rep = report(repo, [merged_pr(901, "Revert #900", 41)])  # no repo named, so it is this one's
        assert [r["kind"] for r in rep["due"]] == ["drop", "hold"] and rep["allowance"] == "L2", (repo, rep)
    h = home(started())  # nothing merged, so nothing to scan for
    del h.config["repo"]
    assert allowance.report(h.write().path, "demo", [], ta.NOW)["due"] == []


def test_the_report_gives_the_probation_cap_and_the_merges_of_the_day():
    log = started()
    log.merge(899, 89, hour=23)
    for n in range(5):
        log.merge(900 + n, 90, hour=n)
    h, late = home(log), moment(90, 12)
    rep = allowance.report(h.path, "demo", [], late)
    assert (rep["allowance"], rep["daily_cap"], rep["merged_today"]) == ("L3-probation", 1, 5), rep
    assert allowance.report(h.path, "demo", [], moment(91))["merged_today"] == 0
    assert [allowance.daily_cap(x) for x in autonomy.LEVELS] == [0, 0, 0, 1, None, None]
    assert [allowance.daily_cap(x) for x in ("l3", None, ["L3"])] == [0, 0, 0], "no level is no merge"
    h.central = {}
    rep = allowance.report(h.write().path, "demo", [], late)
    assert (rep["allowance"], rep["daily_cap"]) == ("L0", 0), rep


def test_a_grading_row_with_no_pr_or_no_grade_is_a_problem():
    log = started()
    log.merge(900, 40, grade="clean")
    assert allowance.report(home(log).path, "demo", [], ta.NOW)["streak"] == 1
    for bad in ("900", None, True, [900]):  # a grade that says reverted, and of what is lost
        log.grades = [log.grades[0], {**log.grades[0], "pr": bad, "grade": "reverted"}]
        rep = allowance.report(home(log).path, "demo", [], ta.NOW)
        assert rep["allowance"] == "L0" and rep["problems"][0].startswith("grading.jsonl:"), (bad, rep["problems"])
    for bad in ("rever", None, ["reverted"]):  # it was graded, and nobody can tell how: not the same as not graded yet
        log.grades = [{**log.grades[0], "grade": bad}]
        rep = allowance.report(home(log).path, "demo", [], ta.NOW)
        assert rep["allowance"] == "L0" and rep["problems"][0].startswith("grading.jsonl:"), (bad, rep["problems"])


def test_no_value_in_any_field_stops_the_report():
    log = started()
    log.merge(900, 40, grade="clean")
    log.merge(901, 41)
    log.operator = [{"at": at(50), "kind": "ack", "pr": 7, "root_cause": "x"}, {"at": at(51), "kind": "release", "hold_at": at(50)}]
    h = ta.fresh(jobs=3, reviews=2, issues=2, councils=2)
    h.config.update({"repo": REPO, "merge": {"level": "L3"}})
    h.central = {"merge": {"max_level": "L3"}}
    h.rehearsals = [{"at": at(30), "project": "demo", "result": "pass"}]
    h.revisions.append({"rev": 2, **revision(31, "L0", "L3")})
    h.operator, h.events, h.grading = h.operator + log.operator, h.events + log.events, log.grades
    h.write()
    files = {**{name: (h.path / file, getattr(h, name)) for name, file in ta.FILES.items()},
             "allowance": (h.folder / "allowance.jsonl", log.engine)}
    found = [merged_pr(950, "Docs", 42)]
    for name, (file, rows) in files.items():
        file.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    for name, (file, rows) in files.items():
        good, shapes = file.read_bytes(), {}
        for n, row in enumerate(rows):  # one row of each shape the code tells apart
            shapes.setdefault((row.get("kind"), row.get("to") in ("build", "needs-human", "merged") and row["to"]), n)
        for n in shapes.values():
            for field in [*rows[n], "type"]:
                for junk in (None, ["x"], "\0"):
                    spoilt = copy.deepcopy(rows)
                    spoilt[n][field] = junk
                    file.write_text("".join(json.dumps(r) + "\n" for r in spoilt), encoding="utf-8")
                    rep = allowance.report(h.path, "demo", found, ta.NOW)  # raises nothing
                    assert (rep["earned"], rep["allowance"]) == ("L0", "L0"), (name, n, field, junk, rep)
        file.write_bytes(good)


def test_the_report_is_l0_on_a_corrupt_line_and_names_it():
    paths = {**ta.FILES, "allowance": "work/demo/jobs/allowance.jsonl"}
    for name in ("allowance", "operator", "events", "grading", "revisions"):
        h = home(started())
        with (h.path / paths[name]).open("a", encoding="utf-8") as f:
            f.write("{\n")
        rep = allowance.report(h.path, "demo", [], ta.NOW)
        file = Path(paths[name]).name
        assert rep["allowance"] == "L0" and rep["due"] == [], (name, rep)
        assert sum(p.startswith(f"{file}:") for p in rep["problems"]) == 1, (name, rep["problems"])


def test_the_report_names_a_bad_grant_and_takes_the_lower_level():
    for project, central in (({"level": "L4"}, {"max_level": "L3"}), ({"level": "all"}, {"max_level": "L3"}),
                             ({"level": "L3", "promote_after": 1}, {"max_level": "L3"})):
        h = home(started())
        h.config["merge"], h.central["merge"] = project, central
        h.write()
        rep = allowance.report(h.path, "demo", [], ta.NOW)
        assert rep["problems"] and (rep["allowance"], rep["daily_cap"], rep["due"]) == ("L0", 0, []), (project, rep)


def test_the_report_writes_nothing():
    log = started()
    log.merge(900, 40)
    h = home(log)
    before = {p: p.read_bytes() for p in h.path.rglob("*") if p.is_file()}
    assert allowance.report(h.path, "demo", None, ta.NOW)["due"]
    assert before == {p: p.read_bytes() for p in h.path.rglob("*") if p.is_file()}, "the report changed the home"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
