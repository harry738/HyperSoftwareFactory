"""When the prober gives no answer (RM-071, slice 16, not wired into the engine): that says nothing about the app, so it
neither counts nor rolls back, the time it takes is added to the deadline, and after 30 minutes a person is needed.

Run from anywhere: python factory/test_release_infra.py
"""

import json
from datetime import timedelta

from test_release import cli, refused
from test_release_deploy import API, DOWN, HOME, release, site
from test_release_hold import held
from test_release_step import push

DEAD = FileNotFoundError("no socket")
GOOD = {"ok": True, "status": 200, "ms": 12, "matched": True, "error": None}


def verifying(f, s, *minutes):
    """A release of a new commit that is being verified, after one probe at each of these minutes."""
    sha, = push(f, "b.txt")
    for minute in (0, 1, *minutes):
        s.step(minute)
    assert s.state == "verifying-staging", s.last
    return sha


def due(s):
    return release.moment(s.last["deadline"])


def passes(s):
    return s.last["health"]["home"]["passes"], s.last["health"]["api"]["passes"]


def test_a_prober_that_is_gone_neither_counts_nor_rolls_back():
    with site("staging") as (f, s):
        verifying(f, s, 2, 3)
        before = s.last
        assert passes(s) == (2, 2) and before["infra_since"] is None
        s.prober.bad = {HOME["url"]: DEAD, API["url"]: DEAD}
        for minute in (4, 14, 16, 33):  # its deadline was minute 15
            s.step(minute)
            assert (s.state, s.last["health"]) == ("verifying-staging", before["health"]), minute
            assert s.last["infra_since"] == f"{s.at(4):%Y-%m-%dT%H:%M:%SZ}" and held(f) is None
        s.prober.bad = {}
        s.step(33.5)
        assert s.state == "healthy" and [x[0] for x in s.platform.sent] == ["deploy"], s.last


def test_the_deadline_moves_by_the_outage_and_no_more():
    with site("staging") as (f, s):
        verifying(f, s, 2)
        deadline = due(s)
        s.prober.bad = {HOME["url"]: DEAD, API["url"]: DEAD}
        s.step(5)
        s.step(20)
        assert due(s) == deadline
        s.prober.bad = {HOME["url"]: {**DOWN, "matched": False}}
        s.step(25)
        assert due(s) == deadline + timedelta(minutes=20) and s.last["infra_since"] is None
        s.step(34.9)
        assert s.state == "verifying-staging"
        s.prober.bad = {HOME["url"]: DEAD, API["url"]: DEAD}
        s.step(35.1)
        assert s.state == "rolling-back" and "15 minutes" in s.last["reason"], "an outage after it comes too late"


def test_whatever_is_no_answer_about_the_app_is_the_probers():
    with site("staging") as (f, s):
        verifying(f, s, 2)
        minute = 3
        for bad in (ConnectionRefusedError("refused"), TimeoutError("no answer"), json.JSONDecodeError("no", "", 0),
                    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), RecursionError(),
                    None, [], "ok", True, {"ok": True}, {**GOOD, "body": "<html>"}, {**GOOD, "ok": 1},
                    {**GOOD, "ok": "true"}, {**GOOD, "status": True}, {**GOOD, "status": "200"}, {**GOOD, "ms": None},
                    {**GOOD, "ms": 1.5}, {**GOOD, "matched": 1}, {**GOOD, "error": "internal", "ok": False},
                    {**GOOD, "error": "gremlins", "ok": False}, {**GOOD, "error": ["dns"], "ok": False},
                    {**GOOD, "status": 503}, {**GOOD, "ms": 2001}, {**GOOD, "ms": -1}, {**GOOD, "matched": False},
                    {**GOOD, "matched": None}, {**GOOD, "error": "dns"}, {**GOOD, "ok": False}):
            s.tools = s.tools._replace(probe=lambda request: answer(bad))
            s.step(minute)
            assert (s.state, passes(s)[0]) == ("verifying-staging", 1) and s.last["infra_since"], bad
            minute += 0.9
        assert minute < 33, "the last of them was still inside the 30 minutes"


def answer(it):
    if isinstance(it, Exception):
        raise it
    return it


def test_what_the_other_checks_say_still_counts():
    with site("staging") as (f, s):
        verifying(f, s)
        s.prober.bad = {HOME["url"]: DEAD}
        for minute in (2, 3, 4):
            s.step(minute)
        assert s.last["health"]["api"]["passes"] == 3 and "home" not in s.last["health"] and s.last["infra_since"]
        s.prober.bad = {API["url"]: DEAD}
        for minute in (5, 6, 7):
            s.step(minute)
        assert passes(s) == (3, 3) and s.state == "verifying-staging", "it is not found healthy during an outage"
        s.prober.bad = {API["url"]: {"status": None, "matched": None, "error": "not-allowed"}, HOME["url"]: DEAD}
        s.step(8)
        assert s.state == "rolling-back" and "not-allowed" in s.last["reason"], "nor is it waited for to say no"


def test_after_30_minutes_a_person_has_to_look():
    with site("staging") as (f, s):
        verifying(f, s, 2, 3)
        s.prober.bad = {HOME["url"]: DEAD, API["url"]: DEAD}
        s.step(4)
        s.step(33.9)
        assert held(f) is None
        why = refused(s.step, 34)
        assert "prober" in why and s.last["id"] in why and s.state == "verifying-staging" and passes(s) == (2, 2)
        hold = held(f)
        assert (hold["why"], hold["operator_only"], hold["release"]) == ("infra", True, s.last["id"]), hold
        asked = len(s.prober.asked)
        s.prober.bad = {}
        assert "prober" in refused(s.step, 40) and len(s.prober.asked) == asked, "it goes on when a person says so"
        assert cli("clear-hold", stdin="the prober is back").returncode == 0
        s.prober.bad = {HOME["url"]: DEAD, API["url"]: DEAD}
        assert "prober" in refused(s.step, 41) and held(f)["why"] == "infra", "it was not"
        assert cli("clear-hold", stdin="now it is").returncode == 0
        s.prober.bad = {}
        s.step(42)
        assert s.state == "healthy" and [x[0] for x in s.platform.sent] == ["deploy"]


def test_a_clock_that_steps_back_ends_no_outage():
    with site("staging") as (f, s):
        verifying(f, s, 2)
        deadline, s.prober.bad = due(s), {HOME["url"]: DEAD, API["url"]: DEAD}
        s.step(3.5)
        since = s.last["infra_since"]
        assert since == f"{s.at(3.5):%Y-%m-%dT%H:%M:%SZ}"
        for minute in (2.1, 3.4, 0):
            s.step(minute)
            assert (s.last["infra_since"], due(s)) == (since, deadline), "nobody gave an answer"
        assert "prober" in refused(s.step, 33.5), "the 30 minutes run from the same moment"
    with site("staging") as (f, s):
        verifying(f, s, 2)
        deadline, s.prober.bad = due(s), {HOME["url"]: DEAD, API["url"]: DEAD}
        s.step(3.5)
        s.prober.bad = {}
        s.step(2.1)
        assert s.last["infra_since"] is None and due(s) == deadline, "it is back, and the deadline is never earlier"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
