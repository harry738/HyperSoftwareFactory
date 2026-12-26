"""One step of the post-merge watch (RM-062, slice 4, not wired into the engine): every commit that lands on the base
gets a release whoever merged it, only green required checks end its watch, and what can't be read or opened stops
everything instead of passing. A real git origin, stand-ins for `gh` and for the reader of a commit's checks.

Run from anywhere: python factory/test_release_step.py
"""

import json
import subprocess
import time
from datetime import datetime, timedelta, timezone

from test_release import cli, factory, load, pull, record, refused, rows

release = load()
WATCH = {"required_checks": ["tests"], "ci_minutes": 60}
GREEN = [("tests", "completed", "success")]
RED = [("tests", "completed", "failure")]
PENDING = [("tests", "in_progress", None)]


class Checks:
    """Stands in for factory/bin/job's commit_checks: (name, status, outcome) for each check, None when unreadable."""

    def __init__(self, default=None, **by_sha):
        self.default, self.by_sha, self.asked = default, by_sha, []

    def __call__(self, sha):
        self.asked.append(sha)
        found = self.by_sha.get(sha, self.default)
        if isinstance(found, Exception):
            raise found
        return found


def push(f, *names):
    """Commit each file straight to main and push. The new commits."""
    shas = [f.commit(name) for name in names]
    f.git("push", "-q", "origin", "main")
    return shas


def states(p):
    return {r["merge_sha"]: r["state"] for r in release.releases(p)}


def later(minutes):
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def test_every_commit_on_the_base_opens_a_release_whoever_merged_it():
    with factory() as f:
        p = release.project()
        release.start(p)
        assert json.loads((f.folder / "cursor.json").read_text())["sha"] == f.first
        release.step(p, WATCH, Checks())
        assert states(p) == {}, "nothing older than the start is watched"
        f.git("checkout", "-q", "-b", "feature")
        inner = f.commit("b.txt")
        f.git("checkout", "-q", "main")
        f.git("merge", "-q", "--no-ff", "-m", "Merge pull request", "feature")
        merged, (direct,) = f.git("rev-parse", "HEAD"), push(f, "c.txt")
        f.github(pulls=[pull(7, inner, merged)])
        release.step(p, WATCH, Checks())
        opened = release.releases(p)
        assert [(r["merge_sha"], r["pr"], r["state"]) for r in opened] == [
            (merged, 7, "watching-ci"), (direct, None, "watching-ci")], opened
        assert json.loads((f.folder / "cursor.json").read_text())["sha"] == direct
        release.step(p, WATCH, Checks())
        assert len(rows(f)) == 2, "a second step opens nothing again"
        assert "already" in refused(release.start, p), "a restart would skip what landed since"


def test_only_a_success_of_every_required_check_is_green():
    both, lint = ["tests", "lint"], [("lint", "completed", "success")]
    unread = [("(checks not read)", "pending", "pending")]
    for checks, verdict, named in (
            (GREEN + lint, "green", ""),
            (GREEN + lint + [("docs", "completed", "failure"), ("slow", "queued", None)], "green", ""),
            ([], "waiting", "tests, lint"),
            (GREEN, "waiting", "lint"),
            (PENDING + lint, "waiting", "tests"),
            (GREEN + PENDING + lint, "waiting", "tests"),  # two checks with one name: both have to pass
            (None, "unread", ""),
            (GREEN + lint + unread, "unread", ""),
            (PENDING + unread, "unread", ""),
            (RED + unread, "red", "tests failure"),
            (GREEN + RED + lint, "red", "tests failure"),
            (RED + [("lint", "pending", "pending")], "red", "tests failure"),
            (RED + [("lint", "completed", "error")], "red", "lint error, tests failure")):
        assert release.judge(checks, both) == (verdict, named), (checks, release.judge(checks, both))
    for outcome in ("failure", "timed_out", "error", "cancelled", "startup_failure", "action_required", "stale",
                    "neutral", "skipped", None, "an outcome GitHub adds later"):
        assert release.judge([("tests", "completed", outcome)], ["tests"])[0] == "red", outcome


def test_a_watch_ends_watched_or_red():
    with factory() as f:
        p = release.project()
        release.start(p)
        good, bad = push(f, "b.txt", "c.txt")
        checks = Checks(PENDING)
        release.step(p, WATCH, checks)
        assert states(p) == {good: "watching-ci", bad: "watching-ci"} and checks.asked == [good, bad]
        checks = Checks(**{good: GREEN, bad: RED})
        release.step(p, WATCH, checks)
        assert states(p) == {good: "watched", bad: "ci-red"}
        assert [r["reason"] for r in release.releases(p)] == [None, "ci: tests failure"]
        assert [(x["merge_sha"], x["from"], x["to"]) for x in rows(f)[2:]] == [
            (good, "watching-ci", "watched"), (bad, "watching-ci", "ci-red")]
        checks = Checks(GREEN)
        release.step(p, WATCH, checks)
        assert checks.asked == [] and states(p) == {good: "watched", bad: "ci-red"}, "a red commit stays red"
        assert not [c for c in f.calls() if c[0] == "pr"], "opening the revert is slice 7"


def test_commits_that_land_together_are_judged_on_their_own():
    with factory() as f:
        p = release.project()
        release.start(p)
        waiting, bad, good = push(f, "b.txt", "c.txt", "d.txt")
        release.step(p, WATCH, Checks(**{waiting: PENDING, bad: RED, good: GREEN}))
        assert states(p) == {waiting: "watching-ci", bad: "ci-red", good: "watched"}


def test_checks_that_never_turn_green_are_red_when_the_time_is_up():
    with factory() as f:
        p = release.project()
        release.start(p)
        slow, none = push(f, "b.txt", "c.txt")
        checks = Checks(**{slow: PENDING, none: []})
        release.step(p, WATCH, checks, later(58))
        assert states(p) == {slow: "watching-ci", none: "watching-ci"}
        release.step(p, WATCH, checks, later(61))
        assert states(p) == {slow: "ci-red", none: "ci-red"}
        assert {r["reason"] for r in release.releases(p)} == {"ci-timeout: tests"}


def test_checks_that_cannot_be_read_decide_nothing():
    with factory() as f:
        p = release.project()
        release.start(p)
        gone, hung, part = push(f, "b.txt", "c.txt", "d.txt")
        checks = Checks(**{gone: None, hung: subprocess.TimeoutExpired("gh", 60),
                           part: GREEN + [("(checks not read)", "pending", "pending")]})  # a later page was not read
        release.step(p, WATCH, checks, later(600))
        assert set(states(p).values()) == {"watching-ci"} and checks.asked == [gone, hung, part], states(p)


def test_a_run_killed_after_a_merge_or_after_an_open_loses_nothing():
    with factory() as f:
        p, real = release.project(), release.write
        release.start(p)
        first, second = push(f, "b.txt", "c.txt")

        def dies(path, data):
            if path.name == "cursor.json":
                raise KeyboardInterrupt
            real(path, data)

        release.write = dies
        try:
            release.step(p, WATCH, Checks())
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError("the step went on")
        finally:
            release.write = real
        assert states(p) == {first: "watching-ci"}, "the first is open, and the cursor never says more than that"
        assert json.loads((f.folder / "cursor.json").read_text())["sha"] == f.first
        release.step(p, WATCH, Checks())
        assert states(p) == {first: "watching-ci", second: "watching-ci"} and len(rows(f)) == 2


def test_an_operator_hold_stops_every_step_before_anything_else():
    with factory() as f:
        p = release.project()
        release.start(p)
        push(f, "b.txt")
        hold, checks = f.folder / "hold.json", Checks(GREEN)
        for held in ({"why": "rollback-failed", "operator_only": True}, {"why": "x", "operator_only": "no"}):
            hold.write_text(json.dumps(held))
            for _ in range(2):
                assert held["why"] in refused(release.step, p, WATCH, checks)
            assert held["why"] in refused(release.step, p, None, checks), "with the watch off too"
        for broken in ('{"why": "half', "[]"):
            hold.write_text(broken)
            assert "hold.json" in refused(release.step, p, WATCH, checks)
        assert checks.asked == [] and states(p) == {}
        hold.write_text(json.dumps({"why": "ci-red"}))
        release.step(p, WATCH, checks)
        assert list(states(p).values()) == ["watched"], "a hold on merges alone does not stop the watch"


def test_an_open_that_fails_stops_this_step_and_the_next():
    with factory() as f:
        p, real, checks = release.project(), release.write, Checks(GREEN)
        release.start(p)
        sha, = push(f, "b.txt")

        def full(path, data):
            if path.name == "release.json" or not hold_fits:
                raise OSError("disk full")
            real(path, data)

        for hold_fits in (False, True):  # the hold itself may not be writable either
            release.write = full
            try:
                why = refused(release.step, p, WATCH, checks)
            finally:
                release.write = real
            assert sha in why and "disk full" in why, why
            assert (f.folder / "hold.json").exists() == hold_fits
            assert json.loads((f.folder / "cursor.json").read_text())["sha"] == f.first, "still to be opened"
        held = json.loads((f.folder / "hold.json").read_text())
        assert (held["release"], held["why"], held["revert_pr"], held["operator_only"]) == (
            None, "open-failed", None, True), held
        assert "open-failed" in refused(release.step, p, WATCH, checks) and checks.asked == [] and states(p) == {}
        assert "open-failed" in cli("status").stdout and sha in cli("status").stdout


def test_a_base_that_was_rewritten_is_held_for_a_person():
    with factory() as f:
        p = release.project()
        push(f, "b.txt")
        release.start(p)
        f.git("reset", "-q", "--hard", f.first)
        f.commit("c.txt")
        f.git("push", "-q", "origin", "+HEAD:main")
        assert "rewritten" in refused(release.step, p, WATCH, Checks(GREEN)) and states(p) == {}
        assert json.loads((f.folder / "hold.json").read_text())["why"] == "open-failed"


def test_without_a_watch_block_nothing_opens_and_an_open_watch_stays():
    with factory() as f:
        p = release.project()
        push(f, "b.txt")
        release.step(p, None, Checks(GREEN))
        assert states(p) == {} and not (f.folder / "hold.json").exists()
        release.open_release(p, f.first)
        release.step(p, None, Checks(GREEN), later(600))
        assert states(p) == {f.first: "watching-ci"}, "no rule says what green is"


def test_a_watch_that_was_not_started_or_could_not_judge_is_refused():
    with factory() as f:
        p = release.project()
        assert "start" in refused(release.step, p, WATCH, Checks(GREEN))
        release.start(p)
        push(f, "b.txt")
        for bad in ({}, {**WATCH, "required_checks": []}, {**WATCH, "required_checks": "tests"},
                    {**WATCH, "required_checks": [""]}, {**WATCH, "required_checks": [7]}, {**WATCH, "ci_minutes": 0},
                    {**WATCH, "ci_minutes": "60"}, {**WATCH, "ci_minutes": True}, {"required_checks": ["tests"]}, []):
            assert "watch" in refused(release.step, p, bad, Checks(GREEN)), bad
        assert states(p) == {}, "an empty list of required checks would call every commit green"
        for broken in ('{"sha": "half', "{}", '{"sha": "main"}'):
            (f.folder / "cursor.json").write_text(broken)
            assert "cursor.json" in refused(release.step, p, WATCH, Checks(GREEN)), broken
            refused(release.start, p)  # a cursor that can't be read is not a watch that never started
            assert (f.folder / "cursor.json").read_text() == broken


def test_a_pull_request_github_could_not_name_is_filled_in_later():
    with factory() as f:
        p = release.project()
        release.start(p)
        sha, = push(f, "b.txt")
        (f.jobs / "004-dark-mode").mkdir()
        (f.jobs / "004-dark-mode" / "job.json").write_text(json.dumps({"id": "004-dark-mode", "pr": 7}))
        f.github(down=["commits"])
        release.step(p, WATCH, Checks(PENDING))
        assert json.loads(record(f, sha).read_text())["pr"] is None
        f.github(pulls=[pull(7, sha)])
        release.step(p, WATCH, Checks(GREEN))
        r = json.loads(record(f, sha).read_text())
        assert (r["pr"], r["job"], r["state"], rows(f)[-1]["job"]) == (7, "004-dark-mode", "watched", "004-dark-mode"), r


def test_a_gh_that_hangs_is_stopped_and_counts_as_no_answer():
    with factory() as f:
        p, limit = release.project(), release.TIMEOUT
        f.github(hang=True)
        started, release.TIMEOUT = time.monotonic(), 3
        try:
            res = release.call([*p.gh, "api", "x"], p.repo)
        finally:
            release.TIMEOUT = limit
        assert res.returncode == 124 and "no answer" in res.stderr and time.monotonic() - started < 50, res


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
