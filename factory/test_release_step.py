"""One step of the post-merge watch (RM-062, slice 4, not wired into the engine): every commit that lands on the base
gets a release whoever merged it, only green required checks end its watch, and what can't be read or opened stops
everything instead of passing. A real git origin, stand-ins for `gh` and for the reader of a commit's checks.

Run from anywhere: python factory/test_release_step.py
"""

import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone

from test_release import cli, disk_full, factory, load, no_answer, pull, record, refused, rows, swapped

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


def cursor(f):
    return json.loads((f.folder / "cursor.json").read_text())["sha"]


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


def test_the_base_is_the_branch_on_origin_whatever_else_has_its_name():
    with factory() as f:
        p = release.project()
        f.git("tag", "origin/main", f.first)  # `git fetch` brings such a tag from origin too
        f.git("branch", "origin/main", f.first)
        started, = push(f, "b.txt")
        f.git("reset", "-q", "--hard", f.first)  # nor does the clone's own main have to be where origin's is
        release.start(p)
        assert cursor(f) == started
        f.git("reset", "-q", "--hard", started)
        shas = push(f, "c.txt", "d.txt")
        f.git("reset", "-q", "--hard", f.first)
        release.step(p, WATCH, Checks())
        assert list(states(p)) == shas and cursor(f) == shas[-1], "a commit nobody watches would go unsaid"
        assert cli("open", started).returncode == 0 and len(states(p)) == 3


def test_a_start_leaves_a_row_that_says_who_started_the_watch():
    with factory() as f:
        p, log = release.project(), f.folder / "releases.jsonl"
        f.github(down=["user"])
        assert "502" in refused(release.start, p) and not (f.folder / "cursor.json").exists() and not log.exists()
        f.github()
        for login in ("\n", "two words\n", "a\nb\n", "\u0661\n"):
            with swapped(release, gh=lambda p, *args: login):
                assert "who" in refused(release.start, p), login
            assert not (f.folder / "cursor.json").exists() and not log.exists(), "nobody is not who started it"
        release.start(p)
        row, = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
        assert (row["kind"], row["operator"], row["merge_sha"], row["release"]) == (
            "start", "octo-operator", f.first, None), row
        release.open_release(p, f.first)
        assert set(row) == {*rows(f)[0], "operator"}, "one shape of row for whoever reads the file"


def test_a_git_that_gives_no_answer_is_asked_again_not_held_for_a_person():
    with factory() as f:
        p = release.project()
        release.start(p)
        for code in (1, 124, 128):  # 1: what Windows ends a git with when someone stops it
            before, at = states(p), cursor(f)
            sha, = push(f, f"{code}.txt")
            for nth in range(1, 20):  # each git call of a step in turn
                with no_answer(release, "git", nth=nth, code=code) as asked:
                    try:
                        release.step(p, WATCH, Checks())
                    except release.Refused as e:
                        assert "no answer" in str(e) and states(p) == before and cursor(f) == at, (code, nth, str(e))
                        assert not (f.folder / "hold.json").exists(), (code, nth, str(e))
                        continue
                assert len(asked) < nth, asked
                break
            assert nth > 2 and states(p) == {**before, sha: "watching-ci"} and cursor(f) == sha


def test_a_gh_that_cannot_be_started_does_not_stop_the_watch():
    with factory() as f:
        os.environ["FACTORY_GH"] = "gh-that-is-not-installed"
        p, gone = release.project(), Checks(FileNotFoundError("no gh"))
        (f.folder).mkdir()
        (f.folder / "cursor.json").write_text(json.dumps({"sha": f.first, "at": "x"}))  # start() asks gh who it is
        sha, = push(f, "b.txt")
        release.step(p, WATCH, gone, later(600))
        assert states(p) == {sha: "watching-ci"} and not (f.folder / "hold.json").exists()
        assert json.loads(record(f, sha).read_text())["pr"] is None and gone.asked == [sha]


def test_a_step_holds_the_lock_the_operators_commands_take():
    with factory() as f:
        p, free = release.project(), []
        release.start(p)
        push(f, "b.txt")

        def checks(sha):
            with (f.folder / "release.lock").open("w") as other:
                free.append(release.proc.try_lock(other))

        release.step(p, WATCH, checks)
        assert free == [False]


def test_only_a_success_of_every_required_check_is_green():
    both, lint = ["tests", "lint"], [("lint", "completed", "success")]
    unread = [("(checks not read)", "pending", "pending")]  # as factory/bin/job adds it for pages it could not read
    namesake = [("(checks not read)", "completed", "success")]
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
            (PENDING + lint + namesake, "waiting", "tests"),
            (GREEN + lint + namesake, "green", ""),
            (GREEN + lint + [("(checks not read)", "queued", None)], "green", ""),
            (RED + unread, "red", "tests failure"),
            (GREEN + RED + lint, "red", "tests failure"),
            (RED + [("lint", "pending", "pending")], "red", "tests failure"),
            (RED + [("lint", "completed", "error")], "red", "lint error, tests failure")):
        assert release.judge(checks, both) == (verdict, named), (checks, release.judge(checks, both))
        if checks:  # the same answer after a trip through JSON, or as something that is read only once
            for same in (json.loads(json.dumps(checks)), iter(checks)):
                assert release.judge(same, both) == (verdict, named), (checks, "in another shape")
    for no_checks in (5, True, "tests", {"tests": "success"}, [None], [("tests",)], GREEN + lint + [("a", "b")],
                      [("tests", "completed", "success", "more")]):
        assert release.judge(no_checks, both) == ("unread", ""), no_checks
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
        assert len([c for c in f.calls() if c[:2] == ["pr", "create"]]) == 1, "one revert, of the red one"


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


def test_the_time_runs_from_the_open_whatever_was_written_since():
    with factory() as f:
        p = release.project()
        r = release.open_release(p, f.first)
        release.write(record(f, f.first), {**r, "opened": later(-61).strftime("%Y-%m-%dT%H:%M:%SZ")})
        release.start(p)
        f.github(pulls=[pull(7, f.first)])
        release.step(p, WATCH, Checks(None))  # writes the release again, with the pull request it had not found
        r, = release.releases(p)
        assert (r["pr"], r["state"]) == (7, "watching-ci") and r["updated"] > r["opened"], r
        release.write(record(f, f.first), {**r, "opened": "9999-12-31T23:59:59Z"})  # a clock that was wrong, no crash
        release.step(p, WATCH, Checks(PENDING))
        release.write(record(f, f.first), r)
        release.step(p, WATCH, Checks(PENDING))
        assert states(p) == {f.first: "ci-red"}


def test_checks_that_cannot_be_read_decide_nothing():
    with factory() as f:
        p = release.project()
        release.start(p)
        gone, hung, part = push(f, "b.txt", "c.txt", "d.txt")
        some = GREEN + [("(checks not read)", "pending", "pending")]  # a later page was not read
        for answer in (some, json.loads(json.dumps(some))):
            checks = Checks(**{gone: None, hung: subprocess.TimeoutExpired("gh", 60), part: answer})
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
        p, checks = release.project(), Checks(GREEN)
        release.start(p)
        sha, = push(f, "b.txt")
        for hold_fits in (False, True):  # the hold itself may not be writable either
            full = ["release.json"] if hold_fits else ["release.json", "hold.json"]
            with swapped(release, write=disk_full(release, *full)):
                why = refused(release.step, p, WATCH, checks)
            assert sha in why and "disk full" in why, why
            assert (f.folder / "hold.json").exists() == hold_fits
            assert json.loads((f.folder / "cursor.json").read_text())["sha"] == f.first, "still to be opened"
        held = json.loads((f.folder / "hold.json").read_text())
        assert (held["release"], held["why"], held["revert_pr"], held["operator_only"]) == (
            None, "open-failed", None, True), held
        assert "open-failed" in refused(release.step, p, WATCH, checks) and checks.asked == [] and states(p) == {}
        assert "open-failed" in cli("status").stdout and sha in cli("status").stdout


def test_an_open_that_cannot_be_logged_leaves_no_release_and_is_made_again():
    with factory() as f:
        p, log = release.project(), f.folder / "releases.jsonl"
        release.start(p)
        sha, = push(f, "b.txt")
        kept = log.read_bytes()
        log.unlink()
        log.mkdir()  # nothing can be appended to it
        assert "releases.jsonl" in refused(release.step, p, WATCH, Checks()) and states(p) == {}
        log.rmdir()
        log.write_bytes(kept)
        (f.folder / "hold.json").unlink()  # a person cleared it
        release.step(p, WATCH, Checks())
        log.rename(f.folder / "kept")
        log.mkdir()
        assert "releases.jsonl" in refused(release.step, p, WATCH, Checks(RED)), "nor is a verdict that has no row"
        assert states(p) == {sha: "watching-ci"} and not (f.folder / "hold.json").exists()
        log.rmdir()
        (f.folder / "kept").rename(log)
        release.step(p, WATCH, Checks(RED))
        assert [(x["from"], x["to"]) for x in rows(f)] == [(None, "watching-ci"), ("watching-ci", "ci-red")]


def test_a_cursor_that_cannot_be_written_is_refused_and_moves_later():
    with factory() as f:
        p = release.project()
        release.start(p)
        sha, = push(f, "b.txt")
        with swapped(release, write=disk_full(release, "cursor.json")):
            assert "disk full" in refused(release.step, p, WATCH, Checks())
        assert states(p) == {sha: "watching-ci"} and not (f.folder / "hold.json").exists()
        release.step(p, WATCH, Checks())
        assert cursor(f) == sha and len(rows(f)) == 1


def test_a_base_that_was_rewritten_is_held_for_a_person():
    with factory() as f:
        p = release.project()
        push(f, "b.txt")
        release.start(p)
        f.git("reset", "-q", "--hard", f.first)
        f.commit("c.txt")
        f.git("push", "-q", "origin", "+HEAD:main")
        hold = f.folder / "hold.json"
        hold.write_text(json.dumps({"release": "x", "why": "ci-red", "at": "2026-12-06T02:00:00Z", "revert_pr": 124}))
        assert "rewritten" in refused(release.step, p, WATCH, Checks(GREEN)) and states(p) == {}
        held = json.loads(hold.read_text())
        assert (held["why"], held["operator_only"]) == ("open-failed", True) and "rewritten" in held["reason"], held
        assert (held["release"], held["revert_pr"]) == ("x", 124), "which revert was awaited is written nowhere else"
        before = hold.read_bytes()
        with swapped(release, write=disk_full(release, "release.json")):
            assert "disk full" in refused(release.cmd_open, p, f.first)
        assert hold.read_bytes() == before, "the first reason to stop is the one a person has to see"
        hold.unlink()
        (f.folder / "cursor.json").write_text(json.dumps({"sha": "1" * 40, "at": "x"}))
        refused(release.step, p, WATCH, Checks(GREEN))
        assert not hold.exists(), "a commit git does not know says nothing about the base"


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
                    {**WATCH, "ci_minutes": "60"}, {**WATCH, "ci_minutes": True}, {**WATCH, "ci_minutes": 9},
                    {**WATCH, "ci_minutes": 241}, {**WATCH, "ci_minutes": 10 ** 12}, {"required_checks": ["tests"]}, []):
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
