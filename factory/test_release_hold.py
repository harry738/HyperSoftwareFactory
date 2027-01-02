"""What a red release does (RM-062, slice 7): it holds the factory's merges, asks for one revert, and lets go when a person
has merged that or said to go on. `release hold`, `clear-hold` and `abandon` are the person's side of it. A real git
origin and a stand-in for `gh`.

Run from anywhere: python factory/test_release_hold.py
"""

import json

from test_release import cli, disk_full, factory, load, pull, refused, rows, swapped
from test_release_step import GREEN, PENDING, RED, WATCH, Checks, push, states

release = load()


def held(f):
    """hold.json, or None when nothing is held."""
    path = f.folder / "hold.json"
    return json.loads(path.read_text()) if path.exists() else None


def created(f):
    return [dict(zip(c[2::2], c[3::2])) for c in f.calls() if c[:2] == ["pr", "create"]]


def all_rows(f):
    return [json.loads(x) for x in (f.folder / "releases.jsonl").read_text(encoding="utf-8").splitlines()]


def red(f, p, *names):
    """Land each file as a pull request of its own, from #7 on, whose checks fail. Their commits."""
    shas = push(f, *names)
    f.github(count=True, pulls=[pull(7 + n, sha) for n, sha in enumerate(shas)])
    release.step(p, WATCH, Checks(RED))
    return shas


def merge_revert(f, number, branch, pulls, **how):
    """A person merges a revert's pull request on GitHub. The commit that leaves on the base."""
    f.git("fetch", "-q", "origin")
    f.git("merge", "-q", "--no-ff", "-m", "Merge the revert", f"origin/{branch}")
    f.git("push", "-q", "origin", "main")
    sha = f.git("rev-parse", "HEAD")
    f.github(count=True, pulls=[*pulls, pull(number, sha, **how)])
    return sha


def test_red_ci_holds_the_merges_and_opens_one_revert():
    with factory() as f:
        p = release.project()
        release.start(p)
        sha, = red(f, p, "b.txt")
        r, = release.releases(p)
        assert (r["state"], r["revert_pr"], r["merge_sha"]) == ("ci-red", 99, sha), r
        hold = held(f)
        assert (hold["release"], hold["why"], hold["revert_pr"], hold["reason"]) == (
            r["id"], "ci-red", 99, "ci: tests failure") and "operator_only" not in hold, hold
        assert [x["--title"] for x in created(f)] == ['Revert "Add dark mode" (#7)']
        for _ in range(2):
            release.step(p, WATCH, Checks(RED))
        assert len(created(f)) == 1 and held(f) == hold and states(p) == {sha: "ci-red"}
        assert "ci-red" in cli("status").stdout and "#99" in cli("status").stdout


def test_the_hold_goes_when_the_revert_is_on_the_base():
    with factory() as f:
        p = release.project()
        release.start(p)
        sha, = red(f, p, "b.txt")
        r, = release.releases(p)
        branch, ours = f"factory/revert-{r['id']}", pull(7, sha)
        elsewhere = f.git("rev-parse", f"origin/{branch}")
        for why, answer in (("open", {**pull(99, sha, merged=None), "merge_commit_sha": None, "state": "open"}),
                            ("closed", {**pull(99, sha, merged=None), "state": "closed"}),
                            ("merged into another branch", pull(99, sha, base="other")),
                            ("merged as a commit this clone does not have on the base", pull(99, elsewhere)),
                            ("merged as nothing", {**pull(99, sha), "merge_commit_sha": None}),
                            ("another pull request", {**pull(99, sha), "number": 99.0})):
            f.github(pulls=[ours, answer])
            release.step(p, WATCH, Checks(RED))
            assert states(p) == {sha: "ci-red"} and held(f)["release"] == r["id"], why
        f.github(down=["pulls"])
        release.step(p, WATCH, Checks(RED))
        assert states(p) == {sha: "ci-red"} and held(f), "no answer is no merge"
        undone = merge_revert(f, 99, branch, [ours])
        release.step(p, WATCH, Checks(PENDING))
        assert states(p) == {sha: "reverted", undone: "watching-ci"} and held(f) is None
        assert (rows(f)[-1]["from"], rows(f)[-1]["to"]) == ("ci-red", "reverted") and len(created(f)) == 1


def test_the_hold_goes_on_to_the_next_red_release():
    with factory() as f:
        p = release.project()
        release.start(p)
        first, second = red(f, p, "b.txt", "c.txt")
        one, two = release.releases(p)
        assert (one["revert_pr"], two["revert_pr"]) == (99, 100) and held(f)["release"] == one["id"]
        merge_revert(f, 99, f"factory/revert-{one['id']}", [pull(7, first), pull(8, second), pull(100, "0" * 40, merged=None)])
        release.step(p, WATCH, Checks(PENDING))
        assert states(p)[first] == "reverted" and states(p)[second] == "ci-red"
        assert (held(f)["release"], held(f)["revert_pr"]) == (two["id"], 100), held(f)


def test_merges_are_held_before_anything_is_asked_of_github():
    with factory() as f:
        p = release.project()
        release.start(p)
        push(f, "b.txt")
        f.github(down=["create", "commits"])
        release.step(p, WATCH, Checks(RED))  # not refused: the merges are held, and the next step asks again
        r, = release.releases(p)
        assert r["state"] == "ci-red" and r["revert_pr"] is None and held(f)["release"] == r["id"]
        assert held(f)["revert_pr"] is None
        # GitHub could not say which pull request it was, so design 4.6 leaves the revert to a person
        assert r["revert_manual"] and not created(f)
        third, = push(f, "c.txt")
        f.github(down=["create"], pulls=[pull(8, third)])
        for _ in range(2):
            release.step(p, WATCH, Checks(RED))
            assert release.releases(p)[-1]["revert_pr"] is None and held(f)["release"] == r["id"]
        f.github(pulls=[pull(8, third)])
        release.step(p, WATCH, Checks(RED))
        assert release.releases(p)[-1]["revert_pr"] == 99 and held(f)["release"] == r["id"]


def test_a_step_that_died_before_the_hold_writes_it_next_time():
    with factory() as f:
        p = release.project()
        release.start(p)
        push(f, "b.txt")
        with swapped(release, write=disk_full(release, "hold.json")):
            assert "disk full" in refused(release.step, p, WATCH, Checks(RED))
        assert list(states(p).values()) == ["ci-red"] and held(f) is None and not created(f)
        release.step(p, None, Checks())  # with the watch turned off too: what is red stays held
        assert held(f)["why"] == "ci-red" and len(created(f)) == 1


def test_a_revert_a_person_has_to_make_stays_held_until_the_release_is_abandoned():
    with factory() as f:
        p = release.project()
        release.start(p)
        conflicting = f.commit("b.txt", "one\n")
        f.commit("b.txt", "two\n")
        f.git("push", "-q", "origin", "main")
        release.step(p, WATCH, Checks(PENDING, **{conflicting: RED}))
        r = release.releases(p)[0]
        assert "b.txt" in r["revert_conflict"] and held(f)["release"] == r["id"] and not created(f)
        for args, stdin, why in ((["abandon", r["id"]], " \n", "no reason"), (["abandon", "../x"], "why", "no release"),
                                 (["abandon", release.releases(p)[1]["id"]], "why", "watching-ci")):
            res = cli(*args, stdin=stdin)
            assert res.returncode == 1 and why in res.stderr, (args, res.stderr)
        f.github(down=["user"])
        assert cli("abandon", r["id"], stdin="why").returncode == 1, "who let it go has to be known"
        assert states(p)[conflicting] == "ci-red" and held(f)["release"] == r["id"]
        f.github()
        res = cli("abandon", r["id"], stdin="reverted by hand\n")
        assert res.returncode == 0 and held(f) is None, res.stderr
        row = rows(f)[-1]
        assert (row["from"], row["to"], row["operator"]) == ("ci-red", "abandoned", "octo-operator"), row
        assert "ci: tests failure" in row["reason"] and "reverted by hand" in row["reason"], row
        assert cli("abandon", r["id"], stdin="again").returncode == 1


def test_a_person_holds_the_merges_and_only_a_person_lets_go():
    with factory() as f:
        p = release.project()
        release.start(p)
        assert cli("clear-hold", stdin="why").returncode == 1, "nothing is held"
        assert "no reason" in cli("hold").stderr and held(f) is None
        f.github(down=["user"])  # holding only tightens, so it does not wait for GitHub to say who it is
        assert cli("hold", stdin="a customer demo\n").returncode == 0
        hold, row = held(f), all_rows(f)[-1]
        assert (hold["release"], hold["why"], hold["reason"]) == (None, "operator", "a customer demo"), hold
        assert (row["kind"], row["operator"], row["reason"], row["release"]) == ("hold", None, "a customer demo", None)
        assert cli("clear-hold", stdin="the demo is over").returncode == 1 and held(f) == hold, "nobody may clear it"
        f.github()
        assert "a customer demo" in cli("hold", stdin="another").stderr and held(f) == hold
        sha, = push(f, "b.txt")
        release.step(p, WATCH, Checks(GREEN))
        assert states(p) == {sha: "watched"} and held(f) == hold, "the watch goes on, and lifts no hold but its own"
        assert "a customer demo" in cli("status").stdout
        res = cli("clear-hold", stdin=" ")
        assert res.returncode == 1 and "no reason" in res.stderr and held(f) == hold
        res = cli("clear-hold", stdin="the demo is over\n")
        assert res.returncode == 0 and held(f) is None, res.stderr
        row = all_rows(f)[-1]
        assert (row["kind"], row["operator"], row["reason"]) == ("clear-hold", "octo-operator", "the demo is over"), row


def test_a_persons_hold_outlives_the_one_it_was_asked_on_top_of():
    for abandoned in (False, True):
        with factory() as f:
            p = release.project()
            release.start(p)
            sha, = red(f, p, "b.txt")
            r, = release.releases(p)
            assert cli("hold", stdin="freeze for an audit").returncode == 0
            hold = held(f)
            assert (hold["why"], hold["release"], hold["revert_pr"]) == ("ci-red", r["id"], 99), hold
            assert "freeze for an audit" in cli("status").stdout and "ci-red" in cli("status").stdout
            assert "freeze for an audit" in cli("hold", stdin="another").stderr and held(f) == hold, "a second one is refused"
            release.step(p, WATCH, Checks(RED))
            assert held(f) == hold
            if abandoned:
                assert cli("abandon", r["id"], stdin="a flaky check").returncode == 0
            else:
                merge_revert(f, 99, f"factory/revert-{r['id']}", [pull(7, sha)])
            release.step(p, WATCH, Checks(PENDING))
            assert states(p)[sha] == ("abandoned" if abandoned else "reverted")
            hold = held(f)
            assert (hold["why"], hold["reason"], hold["release"]) == ("operator", "freeze for an audit", None), hold
            assert cli("clear-hold", stdin="the audit is over").returncode == 0 and held(f) is None
    with factory() as f:
        p = release.project()
        release.start(p)
        red(f, p, "b.txt")
        before = held(f)
        cli("hold", stdin="freeze for an audit")
        assert cli("clear-hold", stdin="the audit is over").returncode == 0 and held(f) == before, "what is red stays held"
        assert "abandon" in cli("clear-hold", stdin="that too").stderr and held(f) == before


def test_a_stop_on_top_of_a_persons_hold_does_not_end_it():
    with factory() as f:
        p = release.project()
        release.start(p)
        cli("hold", stdin="freeze for an audit")
        refused(release.cmd_open, p, "0" * 40)
        assert (held(f)["why"], held(f)["operator_only"]) == ("open-failed", True)
        assert "freeze for an audit" in cli("status").stdout and "freeze" in cli("hold", stdin="another").stderr
        assert cli("clear-hold", stdin="a typo").returncode == 0
        assert (held(f)["why"], held(f)["reason"]) == ("operator", "freeze for an audit"), held(f)
        assert not release.operator_only(held(f)) and cli("clear-hold", stdin="over").returncode == 0 and held(f) is None
        refused(release.cmd_open, p, "0" * 40)
        assert cli("hold", stdin="freeze for an audit").returncode == 0 and release.operator_only(held(f))
        assert cli("clear-hold", stdin="a typo").returncode == 0 and held(f)["why"] == "operator"


def test_clearing_an_operators_hold_leaves_what_is_red_held():
    with factory() as f:
        p = release.project()
        release.start(p)
        red(f, p, "b.txt")
        r, = release.releases(p)
        for _ in range(2):  # a stop on top of the hold: it says so, and still knows which release waits for its revert
            refused(release.cmd_open, p, "0" * 40)
            assert (held(f)["why"], held(f)["release"], held(f)["revert_pr"]) == ("open-failed", r["id"], 99)
        assert "open-failed" in refused(release.step, p, WATCH, Checks(RED))
        assert cli("clear-hold", stdin="a typo").returncode == 0
        assert (held(f)["why"], held(f)["release"]) == ("ci-red", r["id"]) and not release.operator_only(held(f))
        release.step(p, WATCH, Checks(RED))
        res = cli("clear-hold", stdin="let it go")
        assert res.returncode == 1 and f"abandon {r['id']}" in res.stderr and held(f)["release"] == r["id"], res.stderr
        assert len(created(f)) == 1


def test_a_hold_nobody_can_read_is_a_persons_to_clear():
    with factory() as f:
        p, hold = release.project(), f.folder / "hold.json"
        release.start(p)
        for broken in ('{"why": "half', "[]", ""):
            hold.write_text(broken)
            assert "hold.json" in refused(release.step, p, WATCH, Checks())
            assert cli("hold", stdin="x").returncode == 1 and hold.read_text() == broken
            assert cli("clear-hold").returncode == 1 and hold.exists()
            assert cli("clear-hold", stdin="the disk was full").returncode == 0 and not hold.exists()
        for odd in ({}, {"why": "ci-red", "release": "20260101000000-aaaaaaaaaaaa"}, {"release": ["x"]}):
            hold.write_text(json.dumps(odd))  # it names no release there is: nothing says that it may go
            release.step(p, WATCH, Checks())
            assert held(f) == odd and "held" in cli("status").stdout, odd
        assert cli("clear-hold", stdin="old").returncode == 0 and held(f) is None


def test_a_clear_that_cannot_be_logged_clears_nothing():
    with factory() as f:
        p, log = release.project(), f.folder / "releases.jsonl"
        assert cli("hold", stdin="x").returncode == 0
        kept = log.read_bytes()
        log.unlink()
        log.mkdir()
        assert cli("clear-hold", stdin="y").returncode == 1 and held(f)
        log.rmdir()
        log.write_bytes(kept)
        (f.folder / "hold.json").unlink()
        log.rename(f.folder / "kept")
        log.mkdir()
        assert cli("hold", stdin="z").returncode == 1 and held(f)["reason"] == "z", "a hold comes before its row"
        assert release.read(f.folder / "hold.json")


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
