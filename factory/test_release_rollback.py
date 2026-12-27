"""Taking a deploy back (RM-071, slice 17, not wired into the engine): an environment that is not healthy goes back to its
known-good release once, the merges are held and one revert is asked for; a rollback that fails stops everything for a
person. A real git origin and the stand-ins of test_release_deploy.py.

Run from anywhere: python factory/test_release_rollback.py
"""

from contextlib import contextmanager

from test_release import cli, pull, refused, swapped
from test_release_deploy import API, D1, D2, GONE, HOME, AdapterError, release, site
from test_release_hold import all_rows, created, held, merge_revert
from test_release_step import GREEN, PENDING, Checks, push, states

SICK = {HOME["url"]: GONE, API["url"]: GONE}


def deployed(f, s, *names):
    """A new commit, deployed and being verified at minute 1 in staging. Its sha."""
    sha, = push(f, *(names or ["b.txt"]))
    f.github(count=True, pulls=[pull(7, sha)])
    s.step(0)
    s.step(1)
    assert s.state == "verifying-staging", s.last
    return sha


def failed(f, s):
    """The same, found unhealthy at minute 15 when its deadline came, and its rollback asked for."""
    sha = deployed(f, s)
    s.prober.bad = dict(SICK)
    s.step(2)
    s.step(15)
    assert s.state == "rolling-back" and s.platform.sent[-1] == ("rollback", "staging", f.first), s.last
    return sha


def test_an_unhealthy_staging_goes_back_to_known_good_and_asks_for_a_revert():
    with site("staging") as (f, s):
        before = s.good()
        sha = failed(f, s)
        assert "15 minutes" in s.last["reason"] and held(f) is None and s.last["dispatched_at"] > f"{s.at(13):%Y-%m-%dT%H:%M:%SZ}"
        s.prober.bad = {}
        asked = len(s.prober.asked)
        s.step(16)
        assert s.state == "rolling-back" and s.platform.live["staging"] == (f.first, D1) and len(s.prober.asked) == asked
        for minute in (17, 18):
            s.step(minute)
            assert s.state == "rolling-back" and s.last["health"]["home"]["passes"] == minute - 16
        s.step(19)
        r = s.last
        assert (r["state"], r["revert_pr"]) == ("rolled-back", 99) and "15 minutes" in r["reason"], r
        hold = held(f)
        assert (hold["why"], hold["release"], hold["revert_pr"]) == ("rolled-back", r["id"], 99), hold
        assert "operator_only" not in hold and s.good() == before
        assert [x["--title"] for x in created(f)] == ['Revert "Add dark mode" (#7)']
        assert [x[0] for x in s.platform.sent] == ["deploy", "rollback"]
        assert [x["to"] for x in all_rows(f) if x["kind"] == "release"] == [
            "watching-ci", "deploying-staging", "verifying-staging", "rolling-back", "rolled-back"]
        s.step(20)
        assert held(f) == hold and len(created(f)) == 1
        undo = merge_revert(f, 99, f"factory/revert-{r['id']}", [pull(7, sha)])
        s.step(21)
        assert held(f) is None and states(s.p) == {sha: "rolled-back", undo: "watching-ci"}, "held until the revert is seen"
        s.step(22)
        assert states(s.p) == {sha: "rolled-back", undo: "deploying-staging"} and s.platform.sent[-1][2] == undo


def test_a_canary_that_fails_takes_staging_back_too_and_last():
    with site("staging", "canary") as (f, s):
        deployed(f, s)
        for minute in (2, 3, 4, 5):
            s.step(minute)
        assert s.state == "verifying-canary"
        s.prober.bad = {HOME["url"]: {**GONE, "error": "not-allowed"}}
        s.step(6)
        assert s.state == "rolling-back" and s.last["env"] == "canary"
        s.prober.bad = {}
        seen = []
        for minute in range(7, 20):
            s.step(minute)
            seen.append((s.state, s.last["env"]))
            if s.state == "rolled-back":
                break
        assert s.platform.sent[2:] == [("rollback", "canary", f.first), ("rollback", "staging", f.first)], s.platform.sent
        assert list(dict.fromkeys(seen)) == [
            ("rolling-back", "canary"), ("rolling-back", "staging"), ("rolled-back", "staging")], seen
        assert s.platform.live == {"staging": (f.first, D1), "canary": (f.first, D1)}
        back = [(x["env"], x["health"]["home"]["passes"]) for x in all_rows(f) if x["from"] == "rolling-back"]
        assert back == [("canary", 3), ("staging", 3)], back


def rollbacks(s):
    return [x for x in s.platform.sent if x[0] == "rollback"]


def test_a_rollback_that_fails_in_any_way_stops_everything_and_is_not_tried_again():
    def run_fails(f, s):
        s.platform.says["rollback"] = "failure"

    def never_done(f, s):
        s.platform.says["rollback"] = "running"

    def unreadable(f, s):
        s.platform.says["rollback"] = AdapterError("HTTP 502")

    def twice(f, s):
        s.platform.says["rollback"] = AdapterError("duplicate")

    def other_sha(f, s):
        s.platform.gives = lambda env, sha: ("a" * 40, D1)

    def other_artifact(f, s):
        s.platform.gives = lambda env, sha: (sha, D2)

    def still_sick(f, s):
        s.prober.bad = dict(SICK)

    def nothing_to_go_back_to(f, s):
        (f.folder / "known-good.json").unlink()

    def unreadable_known_good(f, s):
        (f.folder / "known-good.json").write_text("{")

    for breaks, why in ((run_fails, "failed"), (never_done, "deadline"), (unreadable, "deadline"), (twice, "two runs"),
                        (other_sha, "a" * 12), (other_artifact, "artifact"), (still_sick, "15 minutes"),
                        (nothing_to_go_back_to, "known-good"), (unreadable_known_good, "known-good")):
        with site("staging") as (f, s):
            failed(f, s)
            s.prober.bad = {}
            breaks(f, s)
            said = None
            for minute in (16, 17, 18, 19, 29.9, 30, 31):
                try:
                    s.step(minute)
                except release.Refused as e:
                    said = str(e)
                    break
            assert said and why in said and s.state == "rollback-failed", (breaks.__name__, said, s.last)
            assert why in s.last["reason"] and "15 minutes" in s.last["reason"], s.last
            hold = held(f)
            assert (hold["why"], hold["operator_only"], hold["release"]) == ("rollback-failed", True, s.last["id"]), hold
            asked = s.platform.asked
            for later in (40, 60, 500):
                assert "rollback" in refused(s.step, later), breaks.__name__
            assert len(rollbacks(s)) == 1 and s.platform.asked == asked and not created(f), breaks.__name__


def test_a_person_clears_a_failed_rollback_and_the_merges_wait_for_the_revert():
    for merged in (True, False):
        with site("staging") as (f, s):
            sha = failed(f, s)
            s.platform.says["rollback"] = "failure"
            refused(s.step, 16)
            r = s.last
            assert cli("clear-hold", stdin="put staging right by hand").returncode == 0
            assert (held(f)["why"], held(f)["release"]) == ("rollback-failed", r["id"]) and "operator_only" not in held(f)
            s.step(17)
            assert s.last["revert_pr"] == 99 == held(f)["revert_pr"] and len(created(f)) == 1 == len(rollbacks(s))
            if merged:
                merge_revert(f, 99, f"factory/revert-{r['id']}", [pull(7, sha)])
                s.step(18, Checks())
            else:
                assert cli("clear-hold", stdin="the commit is fine").returncode == 0
                assert cli("clear-hold", stdin="again").returncode == 1
                s.step(18)
                row = next(x for x in all_rows(f) if x["reason"] == "the commit is fine")
                assert (row["kind"], row["release"], row["operator"]) == ("clear-hold", r["id"], "octo-operator"), row
            assert held(f) is None and states(s.p)[sha] == "rollback-failed" and len(created(f)) == 1


def test_a_rollback_that_was_never_listed_is_sent_once_more():
    with site("staging") as (f, s):
        sha = deployed(f, s)
        s.prober.bad = {HOME["url"]: {**GONE, "error": "not-allowed"}}
        real = s.platform._send

        def dies(*args):
            raise KeyboardInterrupt

        s.platform._send = dies
        try:
            s.step(2)
        except KeyboardInterrupt:
            pass
        s.platform._send, s.prober.bad = real, {}
        assert s.state == "rolling-back" and not rollbacks(s)
        s.step(4)
        assert not rollbacks(s), "it may be there and not listed yet"
        for minute in (6.5, 7, 8, 9, 10):
            s.step(minute)
        assert s.state == "rolled-back" and len(rollbacks(s)) == 1 and states(s.p) == {sha: "rolled-back"}
    with site("staging") as (f, s):
        failed(f, s)
        s.platform.says["rollback"] = "pending"
        s.step(19.5)
        assert len(rollbacks(s)) == 2
        assert "twice" in refused(s.step, 24) and s.state == "rollback-failed" and len(rollbacks(s)) == 2


def test_an_outage_of_the_prober_does_not_fail_a_rollback():
    with site("staging") as (f, s):
        failed(f, s)
        s.step(16)
        s.prober.bad = {HOME["url"]: OSError("no socket"), API["url"]: OSError("no socket")}
        s.step(17)
        s.step(40)
        assert s.state == "rolling-back" and s.last["infra_since"] and held(f) is None
        assert "prober" in refused(s.step, 47) and (held(f)["why"], s.state) == ("infra", "rolling-back")
        s.prober.bad = {}
        for minute in (48, 49, 50):
            assert "prober" in refused(s.step, minute)
        assert s.state == "rolled-back" and held(f)["why"] == "infra", "taking a deploy back does not wait for a person"
        assert cli("clear-hold", stdin="the prober is back").returncode == 0 and held(f)["why"] == "rolled-back"


def test_a_deploy_that_nobody_can_follow_is_taken_back_under_the_hold():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.platform.refuses["deploy"], s.platform.says["deploy"] = "timeout", AdapterError("timeout")
        s.step(0)
        refused(s.step, 4.5)
        assert s.state == "rolling-back" and rollbacks(s) == [("rollback", "staging", f.first)]
        for minute in (5, 6, 7, 8):
            assert "timeout" in refused(s.step, minute)
        assert s.state == "rolled-back" and held(f)["why"] == "adapter" and held(f)["operator_only"] is True
        push(f, "c.txt")
        refused(s.step, 9)
        assert len(s.releases()) == 1, "and nothing else goes on"
        (f.folder / "hold.json").write_text("{")
        assert "hold.json" in refused(s.step, 10)


def test_a_deploy_that_ends_after_the_rollback_is_noticed():
    with site("staging") as (f, s):
        sha = failed(f, s)
        s.prober.bad = {}
        for minute in (16, 17, 18):
            s.step(minute)
        s.platform.live["staging"] = (sha, D2)
        assert sha[:12] in refused(s.step, 19) and s.state == "rollback-failed"


def test_an_environment_that_cannot_be_read_is_asked_again_until_the_deadline():
    with site("staging") as (f, s):
        failed(f, s)
        s.prober.bad, real = {}, s.platform.current

        def down(env):
            raise AdapterError("HTTP 502")

        s.platform.current = down
        s.step(16)
        s.step(17)
        assert s.state == "rolling-back" and s.last["rolled"] is False
        s.platform.current = real
        for minute in (18, 19, 20):
            s.step(minute)
        s.platform.current = down
        s.step(21)
        assert s.state == "rolling-back" and held(f) is None
        assert "15 minutes" in refused(s.step, 30) and s.state == "rollback-failed"


def test_a_person_takes_an_environment_back_at_any_time():
    with site("staging") as (f, s):
        sha = deployed(f, s)
        for minute in (2, 3, 4):
            s.step(minute)
        assert s.state == "healthy"
        s.good_now = s.good()["staging"]
        s.platform.live["staging"] = ("b" * 40, D1)  # someone deployed by hand
        cli("hold", stdin="staging looks wrong")
        r = release.roll_back(s.p, "staging", s.tools, s.at(5))
        assert (r["kind"], r["state"], r["env"], r["merge_sha"]) == ("rollback", "rolling-back", "staging", sha), r
        assert rollbacks(s) == [("rollback", "staging", sha)] and all_rows(f)[-1]["operator"] == "octo-operator"
        assert r["id"] in refused(release.roll_back, s.p, "staging", s.tools, s.at(5)), "it is on its way"
        for minute in (6, 7, 8, 9):
            s.step(minute)
        assert s.state == "rolled-back" and s.platform.live["staging"] == (sha, D2) and s.good()["staging"] == s.good_now
        assert not created(f) and held(f)["why"] == "operator", "there is no commit to revert"
        s.platform.says["rollback"] = "failure"
        release.roll_back(s.p, "staging", s.tools, s.at(10))
        assert "failed" in refused(s.step, 11) and held(f)["operator_only"] is True
        assert cli("clear-hold", stdin="done by hand").returncode == 0
        assert (held(f)["why"], held(f)["reason"]) == ("operator", "staging looks wrong"), "that is still so"
        assert cli("clear-hold", stdin="it is right again").returncode == 0 and held(f) is None
        release.halt(s.p, "infra", "a test")
        f.github(down=["user"])
        s.platform.says["rollback"] = "success"
        release.roll_back(s.p, "staging", s.tools, s.at(12))
        assert all_rows(f)[-1]["operator"] is None, "it does not wait for GitHub, or for a hold to be cleared"
        for minute in (13, 14, 15, 16):
            refused(s.step, minute)
        assert s.state == "rolled-back"


BACK = [("rollback", "canary"), ("rollback", "staging")]


def until_ended(s, minute, last=60):
    """Steps, a minute apart, until the newest release has ended, whatever stops them. The minute after."""
    for minute in range(minute, last):
        try:
            s.step(minute)
        except release.Refused:
            pass
        if s.state in release.TERMINAL:
            return minute + 1
    raise AssertionError(f"it never ended: {s.last}")


def test_a_person_takes_back_a_release_that_is_on_its_way():
    with site("staging", "canary") as (f, s):
        sha = deployed(f, s)
        s.platform.live["canary"] = ("b" * 40, D1)  # someone deployed by hand, which is what the person saw
        r = release.roll_back(s.p, "canary", s.tools, s.at(2))
        assert (r["kind"], r["merge_sha"], r["env"], r["state"]) == ("release", sha, "canary", "rolling-back"), r
        assert rollbacks(s) == [("rollback", "canary", f.first)] and "octo-operator" == all_rows(f)[-1]["operator"]
        until_ended(s, 3)
        assert [x[:2] for x in rollbacks(s)] == BACK and s.platform.live == {"staging": (f.first, D1), "canary": (f.first, D1)}
        assert s.state == "rolled-back" and held(f)["release"] == r["id"] and len(created(f)) == 1


def test_a_person_takes_another_environment_back_while_one_is_on_its_way_back():
    with site("staging", "canary") as (f, s):
        deployed(f, s)
        release.roll_back(s.p, "staging", s.tools, s.at(2))
        s.platform.live["canary"] = ("b" * 40, D1)
        r = release.roll_back(s.p, "canary", s.tools, s.at(3))
        assert r["env"] == "staging" and "canary" in r["reason"] and all_rows(f)[-1]["operator"] == "octo-operator", r
        assert "canary" in refused(release.roll_back, s.p, "canary", s.tools, s.at(3)), "it is on its way"
        until_ended(s, 4)
        assert [x[1] for x in rollbacks(s)] == ["staging", "canary"] and s.state == "rolled-back"
        assert s.platform.live == {"staging": (f.first, D1), "canary": (f.first, D1)}
        s.platform.live = {"staging": ("b" * 40, D1), "canary": ("b" * 40, D1)}
        release.roll_back(s.p, "canary", s.tools, s.at(30))  # the same on top of a rollback that has no commit
        release.roll_back(s.p, "staging", s.tools, s.at(30))
        until_ended(s, 31)
        assert s.platform.live == {"staging": (f.first, D1), "canary": (f.first, D1)} and s.last["kind"] == "rollback"


def in_canary(f, s):
    """A new commit that is being verified in canary at minute 5, and found unhealthy at minute 6. Its sha."""
    sha = deployed(f, s)
    for minute in (2, 3, 4, 5):
        s.step(minute)
    assert s.state == "verifying-canary"
    s.prober.bad = {HOME["url"]: {**GONE, "error": "not-allowed"}}
    s.step(6)
    s.prober.bad = {}
    assert (s.state, s.last["env"]) == ("rolling-back", "canary")
    return sha


def test_staging_is_taken_back_also_when_the_canarys_rollback_fails():
    with site("staging", "canary") as (f, s):
        sha = in_canary(f, s)
        s.platform.says["rollback"] = "failure"
        said = refused(s.step, 7)
        assert "canary" in said and "failed" in said and s.state == "rolling-back", (said, s.last)
        assert (held(f)["why"], held(f)["operator_only"], held(f)["release"]) == ("rollback-failed", True, s.last["id"])
        s.platform.says["rollback"] = "success"
        for minute in (8, 9, 10):
            assert "canary" in refused(s.step, minute), "nothing else goes on"
        until_ended(s, 11)
        assert [x[:2] for x in rollbacks(s)] == BACK and s.platform.live["staging"] == (f.first, D1), s.platform.sent
        assert s.state == "rollback-failed" and "canary failed" in s.last["reason"] and "not-allowed" in s.last["reason"]
        assert held(f)["operator_only"] is True and not created(f) and states(s.p) == {sha: "rollback-failed"}
    with site("staging", "canary") as (f, s):
        in_canary(f, s)
        s.platform.says["rollback"] = "failure"
        refused(s.step, 7)
        assert "staging" in refused(s.step, 8) and s.state == "rollback-failed" and len(rollbacks(s)) == 2
        assert "canary failed" in held(f)["reason"] and "staging failed" in held(f)["reason"], held(f)
    with site("staging", "canary") as (f, s):
        in_canary(f, s)
        s.platform.says["rollback"] = "failure"
        refused(s.step, 7)
        s.platform.says["rollback"] = "success"
        assert cli("clear-hold", stdin="canary is put right by hand").returncode == 0
        until_ended(s, 8)
        assert s.state == "rollback-failed" and held(f)["operator_only"] is True, "it ends as a rollback that failed"


@contextmanager
def no_hold_unread(f):
    (f.folder / "hold.json").write_text("{ not json")
    yield
    assert cli("clear-hold", stdin="nobody could read it").returncode == 0


@contextmanager
def no_hold_unwritten(f):
    def write(path, data):
        if path.name == "hold.json":
            raise PermissionError("hold.json is read-only")
        real["write"](path, data)

    with swapped(release, write=write) as real:
        yield


def test_staging_is_taken_back_also_when_the_stop_cannot_be_written():
    for no_hold in (no_hold_unread, no_hold_unwritten):
        with site("staging", "canary") as (f, s):
            in_canary(f, s)
            with no_hold(f):
                s.platform.says["rollback"] = "failure"
                said = refused(s.step, 7)
                assert "rollback of canary failed" in said and "could not be written" in said, said
                s.platform.says["rollback"] = "success"
                for minute in range(8, 20):
                    assert "rollback of canary failed" in refused(s.step, minute), "and no job may run meanwhile"
                assert [x[:2] for x in rollbacks(s)] == BACK and s.platform.live["staging"] == (f.first, D1)
                assert s.state == "rolling-back" and s.last["env"] == "staging", "it does not end before its stop is there"
            assert "rollback of canary failed" in refused(s.step, 20)
            assert (held(f)["why"], held(f)["operator_only"], held(f)["release"]) == ("rollback-failed", True, s.last["id"])
            assert s.state == "rollback-failed" and s.last["reason"].count("rollback of canary failed") == 1, s.last
            assert len(rollbacks(s)) == 2


def test_a_deploy_that_nobody_can_follow_is_taken_back_also_when_the_stop_cannot_be_written():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.platform.refuses["deploy"], s.platform.says["deploy"] = "HTTP 403", AdapterError("timeout")
        s.step(0)
        with no_hold_unwritten(f):
            assert "HTTP 403" in refused(s.step, 4.5) and s.state == "rolling-back"
            for minute in range(5, 15):
                assert "HTTP 403" in refused(s.step, minute)
            assert rollbacks(s) == [("rollback", "staging", f.first)] and s.state == "rolling-back", s.last
            assert s.platform.live["staging"] == (f.first, D1)
        assert "HTTP 403" in refused(s.step, 15) and s.state == "rolled-back"
        assert (held(f)["why"], held(f)["operator_only"], held(f)["release"]) == ("adapter", True, s.last["id"]), held(f)


def test_a_rollback_that_fails_under_another_stop_is_a_stop_of_its_own():
    def an_outage(f, s):
        failed(f, s)
        s.step(16)
        s.prober.bad = {HOME["url"]: OSError("no socket"), API["url"]: OSError("no socket")}
        s.step(17)
        refused(s.step, 47)
        s.prober.bad = {HOME["url"]: {**GONE, "error": "not-allowed"}}
        return "infra", "the prober has given no answer", 48

    def a_dispatch_nobody_can_follow(f, s):
        push(f, "b.txt")
        s.platform.refuses["deploy"], s.platform.says["deploy"] = "HTTP 403", AdapterError("timeout")
        s.step(0)
        refused(s.step, 4.5)
        s.platform.says["rollback"] = "failure"
        return "adapter", "HTTP 403", 5

    def a_typo(f, s):
        failed(f, s)
        cli("open", "a" * 40)
        s.platform.says["rollback"] = "failure"
        return "open-failed", "a" * 40, 16

    for breaks in (an_outage, a_dispatch_nobody_can_follow, a_typo):
        with site("staging") as (f, s):
            why, first, minute = breaks(f, s)
            assert (held(f)["why"], s.state) == (why, "rolling-back"), breaks.__name__
            refused(s.step, minute)
            hold = held(f)
            assert s.state == "rollback-failed" and (hold["why"], hold["operator_only"], hold["release"]) == (
                "rollback-failed", True, s.last["id"]), (breaks.__name__, hold)
            assert first in hold["reason"] and "rollback of staging failed" in hold["reason"], hold
            assert "rollback of staging failed" in refused(s.step, minute + 1), "each later step says so"
            assert held(f) == hold


def test_a_commit_that_still_has_what_was_rolled_back_is_not_deployed_after_the_revert():
    with site("staging") as (f, s):
        bad = failed(f, s)
        s.prober.bad = {}
        minute = until_ended(s, 16)
        top, = push(f, "c.txt")  # a person merged it while the merges of the factory were held
        s.step(minute)
        assert states(s.p)[top] == "watching-ci" and held(f)["why"] == "rolled-back"
        undo = merge_revert(f, 99, f"factory/revert-{s.releases()[0]['id']}", [pull(7, bad)])
        checks, sent = Checks(GREEN, **{undo: PENDING}), len(s.platform.sent)
        for later in range(1, 4):
            s.step(minute + later, checks)
            assert len(s.platform.sent) == sent, "what failed on staging is in it still"
        assert held(f) is None and states(s.p) == {bad: "rolled-back", top: "superseded", undo: "watching-ci"}
        s.step(minute + 4)
        assert states(s.p)[undo] == "deploying-staging" and s.platform.sent[-1] == ("deploy", "staging", undo)


def test_clearing_a_persons_hold_says_nothing_about_the_commit_that_was_rolled_back():
    with site("staging") as (f, s):
        failed(f, s)
        s.prober.bad = {}
        minute = until_ended(s, 16)
        before = held(f)
        assert cli("hold", stdin="an audit").returncode == 0 and held(f)["release"] == s.last["id"]
        assert cli("clear-hold", stdin="the audit is over").returncode == 0 and held(f) == before and not s.last.get("settled")
        s.step(minute)
        assert held(f)["why"] == "rolled-back"
        assert cli("clear-hold", stdin="the commit is fine").returncode == 0 and held(f) is None and s.last["settled"]


def test_a_person_cannot_take_an_environment_back_to_nothing():
    with site("staging", baseline=False) as (f, s):
        assert "known-good" in refused(release.roll_back, s.p, "staging", s.tools, s.at(0))
        assert "elsewhere" in refused(release.roll_back, s.p, "elsewhere", s.tools, s.at(0))
        assert "adapter" in refused(release.roll_back, s.p, "staging", None, s.at(0))
        assert not s.releases() and not s.platform.sent


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
