"""Rehearsing a rollback (RM-071 and RM-016, slice 19, not wired into the engine): a deploy and its rollback on purpose, and
the gate that lets nothing be deployed without a fresh one that passed with the config of now. A real git origin and the
stand-ins of test_release_deploy.py.

Run from anywhere: python factory/test_release_rehearsal.py
"""

import json
from contextlib import contextmanager

from test_release import cli, factory, pull, refused, rows, swapped
from test_release_deploy import API, D1, D2, GONE, HOME, AdapterError, Site, release
from test_release_hold import all_rows, created, held
from test_release_step import GREEN, PENDING, RED, Checks, push, states

DEPLOY, SCRIPT, ACTION = ".github/workflows/deploy.yml", "scripts/deploy.sh", ".github/actions/ship/action.yml"


def land(f, name, text):
    """Commit a file with a path of its own and push it. The commit."""
    path = f.repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    f.git("add", "-A")
    f.git("commit", "-q", "-m", f"Change {name}")
    f.git("push", "-q", "origin", "main")
    return f.git("rev-parse", "HEAD")


@contextmanager
def stage(*envs, **block):
    """A project whose deploy files are on the base, with its known-good release, and that is not enabled yet."""
    with factory() as f:
        for name in (DEPLOY, SCRIPT, ACTION):
            f.first = land(f, name, "v1\n")
        lists = f.tmp / "health"
        lists.mkdir()
        (lists / "demo.txt").write_text("staging.project-alpha.example\n")
        s = Site(f, *(envs or ["staging"]), enabled=False, protected_scripts=[SCRIPT], **block)
        for env in envs or ["staging"]:
            release.baseline(s.p, env, s.tools)
        yield f, s


def run(s, minute, *checks):
    """Steps, a minute apart, until nothing is on its way. The minute after the last."""
    for minute in range(minute, minute + 60):
        s.step(minute, *checks)
        if all(r["state"] in release.TERMINAL for r in s.releases()):
            return minute + 1
    raise AssertionError(f"it never ended: {s.last}")


def rehearsals(f):
    path = f.folder / "rehearsals.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def rehearse(s, minute, env="staging"):
    release.rehearse(s.p, env, s.tools, s.at(minute))
    return run(s, minute + 1)


def deploys(f, s, minute, name):
    """Whether a new green commit is deployed."""
    sha = land(f, name, "new\n")
    s.step(minute)
    state = states(s.p)[sha]
    assert state in ("watched", "deploying-staging"), state
    assert (("deploy", "staging", sha) in s.platform.sent) is (state == "deploying-staging")
    return state == "deploying-staging"


def test_a_passing_rehearsal_is_what_enables_a_deploy():
    with stage() as (f, s):
        s.configure(enabled=True)
        assert not deploys(f, s, 0, "a.txt"), "nothing was rehearsed"
        before, tip = s.good(), f.git("rev-parse", "HEAD")
        release.rehearse(s.p, "staging", s.tools, s.at(1))
        r = s.last
        assert (r["kind"], r["state"], r["env"], r["merge_sha"]) == ("rehearsal", "deploying-staging", "staging", tip), r
        assert s.platform.sent == [("deploy", "staging", tip)] and all_rows(f)[-1]["operator"] == "octo-operator"
        seen = []
        for minute in range(2, 12):
            s.step(minute)
            seen.append(s.state)
            if s.state == "rehearsed":
                break
        assert list(dict.fromkeys(seen)) == ["verifying-staging", "rolling-back", "rehearsed"], seen
        assert s.platform.sent[1:] == [("rollback", "staging", f.first)] and s.platform.live["staging"] == (f.first, D1)
        assert s.good() == before and held(f) is None and not created(f), "it changes nothing that lasts"
        row, = rehearsals(f)
        assert (row["env"], row["ok"], row["release"], row["reason"]) == ("staging", True, s.last["id"], None), row
        assert (row["from_sha"], row["to_sha"], row["rolled_back_to"]) == (f.first, tip, f.first), row
        assert len(row["config_digest"]) == 64 and row["checks"]["home"]["passes"] == 3 and row["hsf"], row
        assert list(row["steps"]) == ["deploying-staging", "verifying-staging", "rolling-back", "rehearsed"], row
        assert deploys(f, s, 13, "b.txt")
        run(s, 14)
        assert s.state == "healthy" and "rehearsed" in cli("status").stdout


def test_a_rehearsal_is_refused_while_anything_else_goes_on():
    with stage() as (f, s):
        sha = land(f, "a.txt", "x")
        s.step(0, Checks(PENDING))
        why = refused(release.rehearse, s.p, "staging", s.tools, s.at(1))
        assert s.last["id"] in why, why
        f.github(pulls=[pull(7, sha)])
        s.step(1, Checks(RED))
        assert s.state == "ci-red" and "ci-red" in refused(release.rehearse, s.p, "staging", s.tools, s.at(2))
        cli("abandon", s.last["id"], stdin="a flaky check")
        cli("hold", stdin="a demo")
        assert "a demo" in refused(release.rehearse, s.p, "staging", s.tools, s.at(2))
        cli("clear-hold", stdin="over")
        f.github(down=["user"])
        assert "502" in refused(release.rehearse, s.p, "staging", s.tools, s.at(2))
        f.github()
        assert "elsewhere" in refused(release.rehearse, s.p, "elsewhere", s.tools, s.at(2))
        assert "adapter" in refused(release.rehearse, s.p, "staging", None, s.at(2))
        s.central(runner="local", deploy_environments={"demo": ["staging"]})
        assert "docker" in refused(release.rehearse, s.p, "staging", s.tools, s.at(2))
        s.central(runner="docker", deploy_environments={"demo": ["staging"]})
        good = (f.folder / "known-good.json").read_text()
        (f.folder / "known-good.json").unlink()
        assert "known-good" in refused(release.rehearse, s.p, "staging", s.tools, s.at(2))
        (f.folder / "known-good.json").write_text(good)
        for live in (("b" * 40, D1), (f.first, D2)):
            s.platform.live["staging"] = live
            assert "known-good" in refused(release.rehearse, s.p, "staging", s.tools, s.at(2)), live
        s.platform.live = {}
        assert "no deployment" in refused(release.rehearse, s.p, "staging", s.tools, s.at(2))
        assert not s.platform.sent and [r["kind"] for r in s.releases()] == ["release"] and not rehearsals(f)
        s.platform.live["staging"] = (f.first, D1)
        release.rehearse(s.p, "staging", s.tools, s.at(3))
        assert s.last["id"] in refused(release.rehearse, s.p, "staging", s.tools, s.at(3)), "one at a time"


def test_it_deploys_the_tip_only_when_the_base_is_as_it_was_watched():
    with stage() as (f, s):
        rehearse(s, 0)
        assert s.platform.sent == [("deploy", "staging", f.first), ("rollback", "staging", f.first)], "nothing is newer"
        unseen = land(f, "a.txt", "x")
        rehearse(s, 20)
        assert states(s.p)[unseen] == "watched", "it was opened on the way, and touched nothing"
        assert s.platform.sent[2:] == [("deploy", "staging", f.first), ("rollback", "staging", f.first)], "no watch of it"
        rehearse(s, 40)
        assert s.platform.sent[4] == ("deploy", "staging", unseen)
        red = land(f, "b.txt", "x")
        f.github(pulls=[pull(7, red)])
        s.step(60, Checks(RED))
        cli("abandon", s.last["id"], stdin="a flaky check")
        rehearse(s, 61)
        assert s.platform.sent[6] == ("deploy", "staging", f.first), "what failed is not tried out on staging"
        land(f, SCRIPT, "v2\n")
        assert "deploy files" in refused(release.rehearse, s.p, "staging", s.tools, s.at(80)), "it would try the old script"


def test_nothing_else_moves_an_environment_during_a_rehearsal():
    with stage() as (f, s):
        s.configure(enabled=True)
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        sha = land(f, "a.txt", "x")
        for minute in range(1, 60):
            s.step(minute)
            if states(s.p)[sha] != "watching-ci":
                break
            assert [x for x in s.platform.sent if x[2] == sha] == []
        assert states(s.p)[sha] == "deploying-staging" and rehearsals(f)[-1]["ok"] is True
        assert s.platform.sent[-1] == ("deploy", "staging", sha), "the rehearsal it waited for is what lets it go"


def test_any_change_to_the_config_asks_for_another_rehearsal():
    def block(f, s):
        s.configure(rehearsal_max_age_days=29)

    def health(f, s):
        s.configure(health={"home": {**HOME, "passes": 2}, "api": API})

    def watch(f, s):
        config = json.loads(s.path.read_text(encoding="utf-8"))
        s.path.write_text(json.dumps({**config, "watch": {**config["watch"], "ci_minutes": 61}}))
        s.p = release.project()

    def limits(f, s):
        s.central(runner="docker", deploy_environments={"demo": ["staging", "canary"]}, deploy_limits={"min_passes": 1})

    def environments(f, s):
        s.central(runner="docker", deploy_environments={"demo": ["staging"]})

    def allow_list(f, s):
        (f.tmp / "health" / "demo.txt").write_text("staging.project-alpha.example\nelsewhere.example\n")

    def no_allow_list(f, s):
        (f.tmp / "health" / "demo.txt").unlink()

    def workflow(f, s):
        land(f, DEPLOY, "v2\n")

    def script(f, s):
        land(f, SCRIPT, "v2\n")

    def action(f, s):
        land(f, ACTION, "v2\n")

    def new_action(f, s):
        land(f, ".github/actions/other/run.sh", "v1\n")

    def no_script(f, s):
        f.git("rm", "-q", SCRIPT)
        f.git("commit", "-q", "-m", "Drop the script")
        f.git("push", "-q", "origin", "main")

    def nothing(f, s):
        s.configure(enabled=False)
        s.configure(enabled=True)
        s.central(runner="docker", deploy_environments={"demo": ["staging", "canary"], "other": ["x"]}, budget=5)

    with stage() as (f, s):
        rehearse(s, 0)
        first, = rehearsals(f)
        s.configure(enabled=True)
        saved, block_then = s.path.read_text(encoding="utf-8"), s.block
        central = (f.home / "config.json").read_text()
        for n, change in enumerate((block, health, watch, limits, environments, allow_list, no_allow_list, nothing)):
            change(f, s)
            assert release.unready(s.p, release.deploy_rule(s.p), f.first, s.at(30), s.tools) == (
                None if change is nothing else "staging not rehearsed with this config"), change.__name__
            s.path.write_text(saved, encoding="utf-8")
            (f.home / "config.json").write_text(central)
            (f.tmp / "health" / "demo.txt").write_text("staging.project-alpha.example\n")
            s.block, s.p = block_then, release.project()
        assert deploys(f, s, 31, "a.txt")
        run(s, 32)
    for change in (workflow, script, action, new_action, no_script):
        with stage() as (f, s):
            rehearse(s, 0)
            s.configure(enabled=True)
            change(f, s)
            assert not deploys(f, s, 30, "a.txt"), change.__name__


def test_a_commit_is_not_deployed_with_other_deploy_files_than_the_ones_on_the_base():
    with stage() as (f, s):
        rehearse(s, 0)
        s.configure(enabled=True)
        good = land(f, "a.txt", "x")
        newer = land(f, SCRIPT, "v2\n")
        s.step(30, Checks(**{good: GREEN, newer: PENDING}))
        assert states(s.p) == {**states(s.p), good: "watched", newer: "watching-ci"} and len(s.platform.sent) == 2


def test_a_commit_with_deploy_files_of_its_own_is_not_deployed_by_the_ones_on_the_base():
    with stage() as (f, s):
        minute = rehearse(s, 0)
        s.configure(enabled=True)
        own, back = land(f, SCRIPT, "v2\n"), land(f, SCRIPT, "v1\n")
        s.step(minute, Checks(**{own: GREEN, back: PENDING}))
        assert (states(s.p)[own], states(s.p)[back]) == ("watched", "watching-ci") and len(s.platform.sent) == 2


def test_a_rehearsal_does_not_deploy_a_tip_nobody_watched():
    with stage() as (f, s):
        seen = land(f, "a.txt", "x")
        s.step(0)
        land(f, "b.txt", "x")
        release.rehearse(s.p, "staging", s.tools, s.at(1))
        assert states(s.p)[seen] == "watched" and s.platform.sent == [("deploy", "staging", f.first)], s.platform.sent


def test_a_rehearsal_deploys_the_tip_whatever_older_commit_was_opened_after_it():
    with stage() as (f, s):
        tip = land(f, "a.txt", "x")
        s.step(0)
        assert cli("open", f.first).returncode == 0
        s.step(1)
        release.rehearse(s.p, "staging", s.tools, s.at(2))
        assert s.platform.sent == [("deploy", "staging", tip)], s.platform.sent


def test_a_commit_that_goes_green_during_a_rehearsal_waits_for_it():
    for enabled in (False, True):
        with stage() as (f, s):
            release.rehearse(s.p, "staging", s.tools, s.at(0))
            sha = land(f, "a.txt", "x")
            s.step(1)
            assert states(s.p)[sha] == "watching-ci", "nothing is on its way but the rehearsal"
            s.configure(enabled=enabled)
            for minute in range(2, 30):
                s.step(minute)
                if rehearsals(f):
                    break
                assert states(s.p)[sha] == "watching-ci"
            assert states(s.p)[sha] == ("deploying-staging" if enabled else "watched") and rehearsals(f)[-1]["ok"] is True


def test_actions_that_are_a_link_or_a_submodule_as_a_whole_have_no_digest():
    with stage() as (f, s):
        for mode, it in (("120000", f.git("hash-object", "-w", "a.txt")), ("160000", f.first)):
            f.git("rm", "-r", "-q", "--cached", ".github/actions")
            f.git("update-index", "--add", "--cacheinfo", f"{mode},{it},.github/actions")
            f.git("commit", "-q", "-m", "Keep the actions elsewhere")
            head = f.git("rev-parse", "HEAD")
            assert ".github/actions" in refused(release.config_digest, s.p, s.block, head, s.tools), mode


def test_a_symlink_in_the_deploy_files_is_not_what_was_rehearsed():
    with stage() as (f, s):
        blob = f.git("hash-object", "-w", "a.txt")
        f.git("update-index", "--add", "--cacheinfo", f"120000,{blob},.github/actions/ship/run.sh")
        f.git("commit", "-q", "-m", "Point an action elsewhere")
        f.git("push", "-q", "origin", "main")
        why = refused(release.rehearse, s.p, "staging", s.tools, s.at(0))
        assert ".github/actions/ship/run.sh" in why and not s.platform.sent, why


def test_a_rehearsal_is_good_for_its_days_and_the_newest_one_counts():
    with stage(rehearsal_max_age_days=2) as (f, s):
        rehearse(s, 0)
        block, days = release.deploy_rule(s.p), 24 * 60

        def ready(minute):
            return release.unready(s.p, block, f.first, s.at(minute), s.tools) is None

        assert ready(30) and ready(2 * days - 1) and not ready(2 * days + 30) and not ready(-days), "nor from the future"
        path = f.folder / "rehearsals.jsonl"
        good = path.read_text()
        row = json.loads(good)
        for odd in ({**row, "ok": False}, {**row, "ok": 1}, {**row, "ok": "true"}, {**row, "at": "yesterday"},
                    {**row, "at": None}, {**row, "config_digest": None}, {k: v for k, v in row.items() if k != "ok"}):
            path.write_text(good + json.dumps(odd) + "\n")
            assert not ready(30), odd
        for torn in ('{"env": "staging", "ok": fal', "[]\n", "\n7\n"):
            path.write_text(good + torn)
            assert not ready(30), torn
        path.write_text(good + json.dumps({**row, "env": "canary", "ok": False}) + "\n")
        assert ready(30), "another environment's says nothing about this one"


def test_both_environments_have_to_be_rehearsed():
    with stage("staging", "canary") as (f, s):
        minute = rehearse(s, 0)
        s.configure(enabled=True)
        assert not deploys(f, s, minute, "a.txt")
        minute = rehearse(s, minute + 1, "canary")
        assert [x[1] for x in s.platform.sent] == ["staging", "staging", "canary", "canary"], s.platform.sent
        assert deploys(f, s, minute, "b.txt")


def test_a_rehearsal_that_fails_enables_nothing_and_only_a_failed_rollback_stops():
    with stage() as (f, s):
        s.prober.bad = {HOME["url"]: {**GONE, "error": "not-allowed"}}
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        s.step(1)
        s.step(2)
        assert s.state == "rolling-back"
        s.prober.bad = {}
        run(s, 3)
        assert s.state == "rehearsal-failed" and held(f) is None and s.platform.live["staging"] == (f.first, D1)
        row, = rehearsals(f)
        assert row["ok"] is False and "not-allowed" in row["reason"] and row["rolled_back_to"] == f.first, row
        before = s.good()
        s.platform.says["rollback"] = "failure"
        release.rehearse(s.p, "staging", s.tools, s.at(20))
        said = refused(run, s, 21)
        assert "rollback" in said and s.state == "rehearsal-failed" and s.good() == before
        hold = held(f)
        assert (hold["why"], hold["operator_only"], hold["release"]) == ("rollback-failed", True, s.last["id"]), hold
        assert rehearsals(f)[-1]["ok"] is False and rehearsals(f)[-1]["rolled_back_to"] is None
        assert "rollback" in refused(s.step, 50) and not created(f)
        assert cli("clear-hold", stdin="put right by hand").returncode == 0 and held(f) is None, "no commit to revert"
        s.configure(enabled=True)
        assert not deploys(f, s, 51, "a.txt")


def test_a_config_that_changes_during_a_rehearsal_fails_it():
    with stage() as (f, s):
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        s.configure(rehearsal_max_age_days=29)
        run(s, 1)
        assert s.state == "rehearsal-failed" and rehearsals(f)[-1]["ok"] is False
        assert "changed" in rehearsals(f)[-1]["reason"] and held(f) is None


def test_a_rehearsal_that_died_before_its_row_enables_nothing():
    with stage() as (f, s):
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        real = release.add

        def dies(path, row):
            if path.name == "rehearsals.jsonl":
                raise KeyboardInterrupt
            real(path, row)

        with swapped(release, add=dies):
            try:
                run(s, 1)
            except KeyboardInterrupt:
                pass
        s.configure(enabled=True)
        assert s.state == "rehearsed" and not rehearsals(f) and not deploys(f, s, 30, "a.txt")


def test_a_rehearsal_with_a_row_nobody_wrote_in_its_log_does_not_count():
    for odd, ok in (({}, False), ({"at": "x"}, False), ({"at": 7, "to": "healthy"}, False), ({"at": "x", "to": []}, False),
                    ({"at": "x", "to": None, "kind": "clear-hold"}, True)):
        with stage() as (f, s):
            release.rehearse(s.p, "staging", s.tools, s.at(1))
            with (f.folder / "releases.jsonl").open("a") as log:
                log.write(json.dumps({"release": s.last["id"], **odd}) + "\n")
            run(s, 2)
            row = rehearsals(f)[-1]
            assert (s.state == "rehearsed", row["ok"]) == (ok, ok) and row["rolled_back_to"] == f.first, (odd, row)
            assert ok or "releases.jsonl" in row["reason"], row


def test_a_rehearsal_that_failed_counts_before_it_says_so():
    with stage() as (f, s):
        minute = rehearse(s, 0)
        block = release.deploy_rule(s.p)
        assert release.unready(s.p, block, f.first, s.at(minute), s.tools) is None
        s.prober.bad = {HOME["url"]: {**GONE, "error": "not-allowed"}}
        release.rehearse(s.p, "staging", s.tools, s.at(minute))
        s.step(minute + 1)
        s.step(minute + 2)
        s.prober.bad = {}
        assert s.state == "rolling-back"
        real_add, real_advance = release.add, release.advance

        def add(path, row):
            real_add(path, row)
            if path.name == "rehearsals.jsonl":
                raise KeyboardInterrupt

        def advance(p, r, to, **fields):
            real_advance(p, r, to, **fields)
            raise KeyboardInterrupt

        with swapped(release, add=add, advance=advance):  # killed right after the first of the two that it writes
            try:
                run(s, minute + 3)
            except KeyboardInterrupt:
                pass
            else:
                raise AssertionError("it ended without either")
        assert release.unready(s.p, block, f.first, s.at(minute + 9), s.tools), "the one that passed is not the newest"
        run(s, minute + 10)
        assert s.state == "rehearsal-failed" and rehearsals(f)[-1]["ok"] is False


def test_a_person_can_take_another_environment_back_during_a_rehearsal():
    with stage("staging", "canary") as (f, s):
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        s.platform.live["canary"] = ("b" * 40, D1)
        release.roll_back(s.p, "canary", s.tools, s.at(1))
        run(s, 2)
        assert s.platform.live == {"staging": (f.first, D1), "canary": (f.first, D1)} and s.state == "rehearsal-failed"
        row, = rehearsals(f)
        assert (row["env"], row["ok"], row["from_sha"]) == ("staging", False, f.first) and "a person" in row["reason"], row
        assert [x[1] for x in s.platform.sent] == ["staging", "canary", "staging"], s.platform.sent
    with stage("staging", "canary") as (f, s):
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        for minute in range(1, 9):
            s.step(minute)
            if s.state == "rolling-back":
                break
        good = json.loads((f.folder / "known-good.json").read_text())
        good["canary"].update(sha="c" * 40, digest=D2)
        (f.folder / "known-good.json").write_text(json.dumps(good))
        release.roll_back(s.p, "canary", s.tools, s.at(minute))
        run(s, minute + 1)
        row, = rehearsals(f)
        assert s.platform.live == {"staging": (f.first, D1), "canary": ("c" * 40, D2)}, s.platform.live
        assert (row["env"], row["ok"], row["rolled_back_to"]) == ("staging", False, f.first), row


def test_a_rehearsal_nobody_can_follow_or_that_a_person_ends_is_taken_back():
    with stage() as (f, s):
        s.platform.refuses["deploy"], s.platform.says["deploy"] = "HTTP 403", "pending"
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        assert "HTTP 403" in refused(s.step, 4.5) and s.state == "rolling-back" and held(f)["why"] == "adapter"
        for minute in (5, 6, 7, 8):
            refused(s.step, minute)
        assert s.state == "rehearsal-failed" and "HTTP 403" in rehearsals(f)[-1]["reason"]
    with stage() as (f, s):
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        assert cli("abandon", s.last["id"], stdin="no").returncode == 1, "the environment may be changed already"
        s.platform.says["deploy"] = AdapterError("duplicate")
        refused(s.step, 1)
        assert s.state == "deploying-staging" and held(f)["why"] == "duplicate"
        release.roll_back(s.p, "staging", s.tools, s.at(2))
        for minute in (3, 4, 5, 6):
            refused(s.step, minute)
        assert s.state == "rehearsal-failed" and "a person" in rehearsals(f)[-1]["reason"]


def test_a_rehearsal_has_moves_of_its_own():
    assert release.REHEARSAL == {
        "deploying-staging": {"verifying-staging", "rolling-back"},
        "deploying-canary": {"verifying-canary", "rolling-back"},
        "verifying-staging": {"rolling-back"},
        "verifying-canary": {"rolling-back"},
        "rolling-back": {"rehearsed", "rehearsal-failed"},
    }
    with stage() as (f, s):
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        for to in ("healthy", "abandoned", "watched", "rolled-back"):
            assert to in refused(release.advance, s.p, s.last, to)
        sha = land(f, "a.txt", "x")
        s.step(1, Checks(PENDING))
        r = next(r for r in s.releases() if r["merge_sha"] == sha)
        assert "rehearsed" in refused(release.advance, s.p, r, "rehearsed")


def test_every_rehearsal_reaches_the_evidence():
    with stage() as (f, s):
        rehearse(s, 0)
        project = [entry for folder, entry in s.proved if folder == f.folder]
        assert [e["row"] for e in project if e["kind"] == "rehearsal"] == rehearsals(f)
        assert [e["row"] for e in project if e["kind"] == "release"] == all_rows(f)
        assert [x["to"] for x in rows(f) if x["kind"] == "rehearsal"][-1] == "rehearsed"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
