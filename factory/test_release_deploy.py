"""Deploying a green commit (RM-071, slice 15, not wired into the engine): staging first and canary after it, healthy only
after the passes in a row that the project asks for, one dispatch however often a step dies, and known-good only at the
end. A real git origin, and stand-ins for `gh`, the deploy adapter, the prober and the evidence writer.

Run from anywhere: python factory/test_release_deploy.py
"""

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from test_release import cli, factory, load, pull, refused, rows, swapped
from test_release_hold import all_rows, held
from test_release_step import GREEN, PENDING, RED, WATCH, Checks, push, states

release = load()
from adapter_github import AdapterError  # noqa: E402  load() puts factory/bin on the path

HOME = {"url": "https://staging.project-alpha.example/", "status": 200, "contains": "build-ok", "max_ms": 2000,
        "passes": 3, "every_seconds": 30}
API = {"url": "https://staging.project-alpha.example/healthz", "status": 200, "max_ms": 1000, "passes": 2,
       "every_seconds": 60}
D1, D2 = "sha256:" + "1" * 64, "sha256:" + "2" * 64


class Platform:
    """Stands in for adapter_github.Adapter and what is behind it. `says` is where a run is when it is asked about, by
    action: a state or an AdapterError. A run that succeeded has changed what is live, to what `gives` makes of it."""

    def __init__(self, f, **live):
        self.f, self.live = f, {env: (sha, D1) for env, sha in live.items()}
        self.says, self.sent, self.runs, self.asked = {"deploy": "success", "rollback": "success"}, [], {}, 0
        self.refuses, self.gives = {}, lambda env, sha: (sha, D2 if sha != f.first else D1)

    def _send(self, action, env, sha, release_id, dispatched_at):
        r = json.loads((self.f.folder / release_id / "release.json").read_text())
        assert (r["env"], r["dispatched_at"]) == (env, dispatched_at), "status() could not find this run after a crash"
        assert (env, release_id, dispatched_at) not in self.runs, "two dispatches nobody can tell apart"
        self.sent.append((action, env, sha))
        self.runs[env, release_id, dispatched_at] = action, sha
        if action in self.refuses:
            raise AdapterError(self.refuses[action])
        return {"run_id": None}

    def deploy(self, *args):
        return self._send("deploy", *args)

    def rollback(self, *args):
        return self._send("rollback", *args)

    def status(self, env, release_id, dispatched_at):
        self.asked += 1
        action, sha = self.runs.get((env, release_id, dispatched_at), (None, None))
        state = self.says[action] if action else "pending"
        if isinstance(state, Exception):
            raise state
        if state != "success":
            return {"state": state, "run_id": 7 if state != "pending" else None, "sha": None, "digest": None}
        self.live[env] = self.gives(env, sha)
        return {"state": state, "run_id": 7, "sha": self.live[env][0], "digest": self.live[env][1]}

    def current(self, env):
        if env not in self.live:
            raise AdapterError(f"no deployment to {env}")
        return {"sha": self.live[env][0], "digest": self.live[env][1], "at": "2026-12-06T02:00:00Z"}


class Prober:
    """Stands in for the prober's client: ok, unless `bad` has something else for the URL."""

    def __init__(self):
        self.asked, self.bad = [], {}

    def __call__(self, request):
        assert set(request) == {"project", "url", "status", "contains", "max_ms"}, request
        self.asked.append(request["url"])
        bad = self.bad.get(request["url"], {})
        if isinstance(bad, Exception):
            raise bad
        if not isinstance(bad, dict):
            return bad
        return {"ok": not bad, "status": request["status"], "ms": 12,
                "matched": None if request["contains"] is None else True, "error": None, **bad}


DOWN = {"status": 503}
GONE = {"status": None, "matched": None, "error": "connect"}


class Site:
    """A project that deploys, and the clock its steps run by."""

    def __init__(self, f, *envs, **block):
        self.f, self.zero = f, datetime.now(timezone.utc)
        self.path = f.home / "projects" / "demo" / "config.json"
        self.block = {"enabled": True, "adapter": "github-actions", "workflow": "deploy.yml", "environments": [
            {"name": e, "kind": e, "health": ["home", "api"], "deadline_minutes": 15} for e in envs],
            "health": {"home": HOME, "api": API}, "rehearsal_max_age_days": 30, **block}
        self.central(runner="docker", deploy_environments={"demo": ["staging", "canary"]})
        self.configure()
        self.platform, self.prober, self.proved = Platform(f, staging=f.first, canary=f.first), Prober(), []
        self.tools = release.Tools(self.platform, self.prober, lambda *entry: self.proved.append(entry), f.tmp / "health")
        release.start(self.p)

    def central(self, **config):
        (self.f.home / "config.json").write_text(json.dumps(config))

    def configure(self, **changes):
        self.block = {**self.block, **changes}
        config = json.loads(self.path.read_text(encoding="utf-8"))
        self.path.write_text(json.dumps({**config, "watch": WATCH, "deploy": self.block}))
        self.p = release.project()

    def at(self, minutes):
        return self.zero + timedelta(minutes=minutes)

    def step(self, minutes, checks=None):
        release.step(self.p, WATCH, checks or Checks(GREEN), self.at(minutes), self.tools)

    def releases(self):
        return release.releases(self.p)

    @property
    def last(self):
        return self.releases()[-1]

    @property
    def state(self):
        return self.last["state"]

    def good(self):
        return json.loads((self.f.folder / "known-good.json").read_text())


@contextmanager
def site(*envs, baseline=True, **block):
    """A project with these environments, each with the first commit as its known-good release. Slice 19 is what says
    that a rollback was rehearsed; here it always was."""
    with factory() as f, swapped(release, rehearsed=lambda *args: True):
        s = Site(f, *envs, **block)
        if baseline:
            for env in envs:
                release.baseline(s.p, env, s.tools)
        yield f, s


def test_a_green_commit_deploys_proves_healthy_and_becomes_known_good():
    with site("staging") as (f, s):
        before = s.good()
        assert (before["staging"]["sha"], before["staging"]["digest"], before["staging"]["release"]) == (f.first, D1, None)
        sha, = push(f, "b.txt")
        s.step(0, Checks(PENDING))
        assert s.state == "watching-ci" and not s.platform.sent
        s.step(1)
        r = s.last
        assert (r["state"], r["env"], r["previous"]) == ("deploying-staging", "staging", {"staging": None}), r
        assert s.platform.sent == [("deploy", "staging", sha)]
        assert r["dispatched_at"] == f"{s.at(0):%Y-%m-%dT%H:%M:%SZ}" and r["deadline"] == f"{s.at(16):%Y-%m-%dT%H:%M:%SZ}"
        s.step(2)
        assert s.state == "verifying-staging" and s.last["artifact"] == {"sha": sha, "digest": D2, "run_id": 7}
        assert not s.prober.asked, "one action a step"
        s.step(3)
        assert s.last["health"]["home"]["passes"] == 1 and s.last["health"]["api"]["passes"] == 1
        last = s.last["health"]["home"]["last"]
        assert (last["ok"], last["status"], last["ms"], last["matched"]) == (True, 200, 12, True), last
        s.step(4)
        assert s.state == "verifying-staging" and s.good() == before, "home needs three"
        s.step(5)
        assert s.state == "healthy" and len(s.platform.sent) == 1, s.last
        good = s.good()["staging"]
        assert (good["sha"], good["digest"], good["release"]) == (sha, D2, s.last["id"]), good
        assert [x["to"] for x in rows(f)] == ["watching-ci", "deploying-staging", "verifying-staging", "healthy"]
        assert held(f) is None
        s.step(6)
        assert len(s.prober.asked) == 6 and f"staging: {sha[:12]}" in cli("status").stdout


def test_canary_comes_after_a_healthy_staging_and_known_good_after_both():
    with site("staging", "canary") as (f, s):
        sha, = push(f, "b.txt")
        before, seen = s.good(), []
        for minute in range(12):
            s.step(minute)
            if not seen or seen[-1] != s.state:
                seen.append(s.state)
            assert s.good() == before or s.state == "healthy", s.state
        assert seen == ["deploying-staging", "verifying-staging", "deploying-canary", "verifying-canary", "healthy"]
        assert s.platform.sent == [("deploy", "staging", sha), ("deploy", "canary", sha)]
        assert {env: x["sha"] for env, x in s.good().items()} == {"staging": sha, "canary": sha}
        assert s.last["previous"] == {"staging": None, "canary": None}


def test_only_passes_in_a_row_count_and_no_check_is_asked_too_soon():
    with site("staging") as (f, s):
        push(f, "b.txt")
        for minute in (0, 1, 2):
            s.step(minute)
        s.step(2.2)
        assert len(s.prober.asked) == 2, "13 seconds later nothing is due"
        s.step(2.6)
        assert s.prober.asked[2:] == [HOME["url"]], "home is asked each 30 seconds, api each 60"
        s.prober.bad[HOME["url"]] = {**DOWN, "matched": False}
        s.step(3.2)
        assert (s.last["health"]["home"]["passes"], s.last["health"]["api"]["passes"]) == (0, 2)
        s.prober.bad.clear()
        s.step(4.2)
        s.prober.bad[API["url"]] = GONE  # it had its two passes, and has to hold them until home has its three
        s.step(5.3)
        assert (s.last["health"]["home"]["passes"], s.last["health"]["api"]["passes"]) == (2, 0)
        assert s.last["health"]["api"]["last"]["error"] == "connect"
        s.prober.bad.clear()
        s.step(6.4)
        assert s.state == "verifying-staging"
        s.step(7.5)
        assert s.state == "healthy"


def test_every_part_of_a_check_has_to_hold():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.step(0)
        s.step(1)
        minute = 2
        for bad in (DOWN, {"status": 201}, {"ms": 2001}, {"matched": False}, *(
                {**GONE, "error": e} for e in ("dns", "refused-address", "tls", "connect", "timeout"))):
            s.prober.bad[HOME["url"]] = bad
            s.step(minute)
            assert (s.state, s.last["health"]["home"]["passes"]) == ("verifying-staging", 0), bad
            minute += 1


def test_without_a_known_good_release_nothing_is_deployed():
    with site("staging", "canary", baseline=False) as (f, s):
        first, second = push(f, "b.txt", "c.txt")
        s.step(0)
        assert states(s.p) == {first: "watched", second: "watched"} and not s.platform.sent
        release.baseline(s.p, "staging", s.tools)
        third, = push(f, "d.txt")
        s.step(1)
        assert states(s.p)[third] == "watched" and not s.platform.sent, "the canary could not be rolled back"
        release.baseline(s.p, "canary", s.tools)
        fourth, = push(f, "e.txt")
        s.step(2)
        assert states(s.p)[fourth] == "deploying-staging"


def test_a_deploy_that_is_not_enabled_or_not_allowed_never_starts():
    with site("staging") as (f, s):
        for n, (block, central) in enumerate((({"enabled": False}, {}), ({}, {"runner": "local"}), ({}, {"runner": None}))):
            s.central(**{"runner": "docker", "deploy_environments": {"demo": ["staging"]}, **central})
            s.configure(**{"enabled": True, **block})
            sha, = push(f, f"{n}.txt")
            s.step(n)
            assert states(s.p)[sha] == "watched" and not s.platform.sent, (block, central)
        s.central(runner="docker", deploy_environments={"demo": ["staging"]})
        sha, = push(f, "z.txt")
        with swapped(release, rehearsed=lambda *args: False):
            s.step(5)
        assert states(s.p)[sha] == "watched" and not s.platform.sent, "no rollback was rehearsed"
        sha, = push(f, "y.txt")
        release.step(s.p, WATCH, Checks(GREEN), s.at(6))
        assert states(s.p)[sha] == "watched", "there is no adapter to deploy with"


def test_a_block_that_could_deploy_to_the_wrong_place_or_call_anything_healthy_is_refused():
    with site("staging") as (f, s):
        push(f, "b.txt")
        good, stage = s.block, s.block["environments"][0]

        def health(**changes):
            return {"health": {"home": {**HOME, **changes}, "api": API}}

        for named, bad in [("environments", {"environments": x}) for x in (
                [], None, "staging", [stage, stage], [{**stage, "kind": "production"}], [stage, {**stage, "kind": "canary"}],
                [{**stage, "name": "canary", "kind": "canary"}, stage], [{**stage, "name": "canary", "kind": "canary"}],
                [{**stage, "name": "prod-eu"}],
                [{**stage, "name": "production"}], [{**stage, "name": "eu-live"}], [{**stage, "name": "prod2"}],
                [{**stage, "name": "Staging"}], [{**stage, "name": "elsewhere"}], [{**stage, "health": []}],
                [{**stage, "health": ["other"]}], [{**stage, "health": "home"}], [{**stage, "deadline_minutes": 0}],
                [{**stage, "deadline_minutes": True}], [{**stage, "deadline_minutes": 121}])] + [
                ("health", x) for x in (
                {"health": None}, health(passes=0), health(passes=21), health(passes="3"), health(every_seconds=9),
                health(every_seconds=301), health(max_ms=99), health(max_ms=30001), health(status=199),
                health(status=500), health(status=None), health(contains=""), health(contains="x" * 65),
                health(contains=7), health(url="http://staging.project-alpha.example/"), health(url=None))] + [
                ("enabled", {"enabled": "yes"}), ("enabled", {"enabled": 1})]:
            s.configure(**{**good, **bad})
            assert f"deploy.{named}" in refused(s.step, 0), bad
        s.configure(**good)
        for central in ({}, {"deploy_environments": {}}, {"deploy_environments": {"other": ["staging"]}},
                        {"deploy_environments": {"demo": "staging"}}, {"deploy_environments": []}):
            s.central(runner="docker", **central)
            assert "deploy_environments" in refused(s.step, 0), central
        assert not s.platform.sent and not s.releases()
        config = json.loads(s.path.read_text(encoding="utf-8"))
        s.path.write_text(json.dumps({**config, "deploy": []}))
        assert "deploy" in refused(release.step, release.project(), WATCH, Checks(GREEN), s.at(0), s.tools)
        del config["watch"]
        s.path.write_text(json.dumps(config))
        assert "watch" in refused(release.step, release.project(), None, Checks(GREEN), s.at(0), s.tools)


def test_another_commit_or_artifact_than_the_one_that_was_checked_is_a_failed_deploy():
    for gives, why in ((lambda env, sha: ("a" * 40, D2), "a" * 40),
                       (lambda env, sha: (sha, D2 if env == "staging" else D1), "artifact"),
                       (lambda env, sha: (sha, D2 if env == "staging" else None), "artifact")):
        with site("staging", "canary") as (f, s):
            push(f, "b.txt")
            s.platform.gives = gives
            for minute in range(12):
                s.step(minute)
                if s.state == "rolling-back":
                    break
            assert s.state == "rolling-back" and why in s.last["reason"], s.last
            assert s.last["env"] == ("staging" if why == "a" * 40 else "canary")


def test_a_run_that_is_listed_late_is_not_sent_again():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.step(0)
        s.platform.says["deploy"] = "pending"
        s.step(1)
        s.step(3.5)
        assert s.state == "deploying-staging" and len(s.platform.sent) == 1
        s.platform.says["deploy"] = "running"
        s.step(5)
        assert s.state == "deploying-staging" and len(s.platform.sent) == 1
        s.platform.says["deploy"] = "success"
        s.step(6)
        assert s.state == "verifying-staging" and len(s.platform.sent) == 1


def test_a_run_that_is_never_listed_is_sent_once_more_and_then_failed():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.step(0)
        first, s.platform.says["deploy"] = s.last["dispatched_at"], "pending"
        s.step(4.5)
        assert len(s.platform.sent) == 2 and s.last["dispatched_at"] > first and s.state == "deploying-staging"
        s.step(8)
        assert len(s.platform.sent) == 2, "it has its own five minutes"
        s.step(9)
        assert s.state == "rolling-back" and "no run" in s.last["reason"]
        assert [x[0] for x in s.platform.sent].count("deploy") == 2
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.platform.says["deploy"] = "pending"
        s.step(0)
        s.step(4.5)
        assert len(s.platform.sent) == 2 and s.state == "deploying-staging"
        s.platform.says["deploy"] = "success"  # both are there now: the first was only listed very late
        assert "two runs" in refused(s.step, 5) and held(f)["why"] == "duplicate" and len(s.platform.sent) == 2


def test_a_step_that_died_around_the_dispatch_asks_before_it_sends():
    with site("staging") as (f, s):
        push(f, "b.txt")
        real = s.platform._send

        def dies(*args):
            if after:
                real(*args)
            raise KeyboardInterrupt

        for after in (True, False):
            s.platform._send = dies
            try:
                s.step(0)
            except KeyboardInterrupt:
                pass
            else:
                raise AssertionError("the step went on")
            s.platform._send = real
            assert s.state == "deploying-staging" and len(s.platform.sent) == after
            s.step(1)
            if after:
                assert s.state == "verifying-staging" and len(s.platform.sent) == 1
                for minute in (2, 3, 4):
                    s.step(minute)
                assert s.state == "healthy"
                push(f, "c.txt")
                s.platform.sent.clear()
                s.zero = s.at(10)
            else:
                assert s.state == "deploying-staging" and not s.platform.sent, "it may be there and not listed yet"
                s.step(4.5)
                assert len(s.platform.sent) == 1


def test_a_platform_that_cannot_be_read_decides_nothing():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.step(0)
        for minute, why in ((1, "timeout"), (4.5, "bad sha"), (200, "timeout")):
            s.platform.says["deploy"] = AdapterError(why)
            s.step(minute)
            assert s.state == "deploying-staging" and held(f) is None and len(s.platform.sent) == 1, why
        s.platform.says["deploy"] = "success"
        s.step(201)
        assert s.state == "rolling-back" and "deadline" in s.last["reason"], "nobody saw it healthy in time"


def test_two_runs_for_one_release_stop_everything_without_a_rollback():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.step(0)
        s.platform.says["deploy"] = AdapterError("duplicate")
        why = refused(s.step, 1)
        assert s.last["id"] in why and s.state == "deploying-staging" and [x[0] for x in s.platform.sent] == ["deploy"]
        assert (held(f)["why"], held(f)["operator_only"], held(f)["release"]) == ("duplicate", True, s.last["id"])
        assert "duplicate" in refused(s.step, 2)
        assert cli("abandon", s.last["id"], stdin="cancelled both").returncode == 0 and held(f)["why"] == "duplicate"
        assert cli("clear-hold", stdin="cancelled both").returncode == 0 and held(f) is None
        s.step(3)
        assert s.state == "abandoned"


def test_a_dispatch_that_was_refused_ends_once_it_is_certain_that_nothing_ran():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.platform.refuses["deploy"], s.platform.says["deploy"] = "HTTP 403", "pending"
        s.step(0)
        s.step(1)
        assert s.state == "deploying-staging" and held(f) is None
        assert "HTTP 403" in refused(s.step, 4.5) and s.state == "abandoned" and "HTTP 403" in s.last["reason"]
        assert (held(f)["why"], held(f)["operator_only"]) == ("adapter", True)
        assert s.platform.sent == [("deploy", "staging", s.last["merge_sha"])], "a refusal is not tried again"
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.platform.refuses["deploy"] = "timeout"  # and yet it ran
        for minute in range(6):
            s.step(minute)
        assert s.state == "healthy" and len(s.platform.sent) == 1


def test_a_refused_dispatch_that_may_have_run_counts_as_one_that_did():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.platform.refuses["deploy"], s.platform.says["deploy"] = "timeout", AdapterError("timeout")
        s.step(0)
        s.step(1)
        assert s.state == "deploying-staging"
        assert "timeout" in refused(s.step, 4.5) and s.state == "rolling-back"
        assert (held(f)["why"], held(f)["operator_only"]) == ("adapter", True)


def test_a_failed_run_and_a_missed_deadline_are_failed_deploys():
    for says, minutes, why in (("failure", 1, "failed"), ("running", 15, "deadline"), ("pending", 15, "deadline")):
        with site("staging") as (f, s):
            push(f, "b.txt")
            s.step(0)
            s.platform.says["deploy"] = says
            s.step(minutes - 0.1 if minutes > 1 else 0.5)
            if minutes > 1:
                assert s.state == "deploying-staging", says
                s.step(minutes)
            assert s.state == "rolling-back" and why in s.last["reason"], (says, s.last)


def test_an_environment_that_is_not_healthy_in_time_is_unhealthy():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.prober.bad[API["url"]] = GONE
        for minute in (0, 1, 2, 14.9):
            s.step(minute)
        assert s.state == "verifying-staging"
        asked = len(s.prober.asked)
        s.step(15)
        assert s.state == "rolling-back" and "15 minutes" in s.last["reason"] and "api" in s.last["reason"], s.last
        assert len(s.prober.asked) == asked and s.good()["staging"]["sha"] == f.first


def test_a_probe_that_is_not_allowed_is_unhealthy_at_once():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.prober.bad[API["url"]] = {**GONE, "error": "not-allowed"}
        for minute in (0, 1, 2):
            s.step(minute)
        assert s.state == "rolling-back" and "not-allowed" in s.last["reason"], s.last


def test_the_newest_green_commit_is_deployed_and_older_ones_are_superseded():
    with site("staging") as (f, s):
        slow, older, newest, later = push(f, "b.txt", "c.txt", "d.txt", "e.txt")
        s.step(0, Checks(**{slow: PENDING, older: GREEN, newest: GREEN, later: PENDING}))
        assert states(s.p) == {slow: "superseded", older: "superseded", newest: "deploying-staging", later: "watching-ci"}
        assert s.platform.sent == [("deploy", "staging", newest)]
        checks = Checks(GREEN)
        for minute in range(1, 5):
            assert states(s.p)[later] == "watching-ci" and len(s.platform.sent) == 1, "one deploy at a time"
            s.step(minute, checks)
        assert states(s.p) == {slow: "superseded", older: "superseded", newest: "healthy", later: "deploying-staging"}


def test_a_commit_older_than_one_that_went_green_is_never_deployed_over_it():
    with site("staging") as (f, s):
        slow, newer = push(f, "b.txt", "c.txt")
        s.configure(enabled=False)
        s.step(0, Checks(**{slow: PENDING, newer: GREEN}))
        assert states(s.p) == {slow: "watching-ci", newer: "watched"}
        s.configure(enabled=True)
        s.step(1)
        assert states(s.p) == {slow: "superseded", newer: "watched"} and not s.platform.sent
        slow, newer = push(f, "d.txt", "e.txt")
        checks = Checks(**{slow: PENDING, newer: GREEN})
        s.step(2, checks)
        assert states(s.p)[newer] == "deploying-staging" and states(s.p)[slow] == "superseded"
    with site("staging") as (f, s):
        slow, newer = push(f, "b.txt", "c.txt")
        checks = Checks(**{slow: PENDING, newer: RED})
        f.github(pulls=[pull(7, slow), pull(8, newer)])
        s.step(0, checks)
        assert cli("abandon", s.last["id"], stdin="a flaky check").returncode == 0
        s.step(1)
        assert states(s.p)[slow] == "deploying-staging", "the newer one never was anywhere"


def test_nothing_is_deployed_while_a_red_commit_or_a_person_holds_the_merges():
    with site("staging") as (f, s):
        bad, good = push(f, "b.txt", "c.txt")
        f.github(pulls=[pull(7, bad), pull(8, good)])
        checks = Checks(**{bad: RED, good: GREEN})
        for minute in (0, 1):
            s.step(minute, checks)
            assert states(s.p) == {bad: "ci-red", good: "watching-ci"} and not s.platform.sent
        assert cli("abandon", s.releases()[0]["id"], stdin="a flaky check").returncode == 0
        assert cli("hold", stdin="a demo on staging").returncode == 0
        s.step(2, checks)
        assert states(s.p)[good] == "watching-ci" and not s.platform.sent
        assert cli("clear-hold", stdin="over").returncode == 0
        s.step(3, checks)
        assert states(s.p)[good] == "deploying-staging"


def test_a_baseline_records_what_runs_now():
    with site("staging", "canary", baseline=False) as (f, s):
        assert "elsewhere" in refused(release.baseline, s.p, "elsewhere", s.tools)
        f.github(down=["user"])
        assert "502" in refused(release.baseline, s.p, "staging", s.tools)
        f.github()
        gone = s.platform.live.pop("canary")
        assert "no deployment" in refused(release.baseline, s.p, "canary", s.tools)
        for odd in (("main", None), (f.first, "latest"), (f.first, 7)):
            s.platform.live["canary"] = odd
            assert "canary" in refused(release.baseline, s.p, "canary", s.tools), odd
        assert not (f.folder / "known-good.json").exists()
        s.platform.live["canary"] = gone
        release.baseline(s.p, "canary", s.tools)
        s.platform.live["staging"] = (f.first, None)  # its workflow sets no digest
        release.baseline(s.p, "staging", s.tools)
        assert {k: (x["sha"], x["digest"]) for k, x in s.good().items()} == {
            "canary": (f.first, D1), "staging": (f.first, None)}
        row = all_rows(f)[-1]
        assert (row["kind"], row["env"], row["operator"], row["artifact"]) == (
            "baseline", "staging", "octo-operator", {"sha": f.first, "digest": None}), row
        push(f, "b.txt")
        s.step(0)
        assert s.last["id"] in refused(release.baseline, s.p, "staging", s.tools), "it is being changed"


def test_a_known_good_file_nobody_wrote_deploys_nothing():
    with site("staging") as (f, s):
        push(f, "b.txt")
        path = f.folder / "known-good.json"
        entry = s.good()["staging"]
        for bad in ("[]", '{"staging": "half', json.dumps({"staging": {**entry, "sha": "main"}}),
                    json.dumps({"staging": {**entry, "digest": "latest"}}), json.dumps({"staging": f.first}),
                    json.dumps({"staging": {**entry, "release": 7}})):
            path.write_text(bad)
            assert "known-good.json" in refused(s.step, 0) and not s.platform.sent, bad


def test_a_step_that_died_between_known_good_and_healthy_finishes_the_release():
    with site("staging") as (f, s):
        sha, = push(f, "b.txt")
        for minute in range(4):
            s.step(minute)

        def dies(*args, **fields):
            raise KeyboardInterrupt

        with swapped(release, advance=dies):
            try:
                s.step(4)
            except KeyboardInterrupt:
                pass
        assert s.good()["staging"]["sha"] == sha and s.state == "verifying-staging"
        s.prober.bad[HOME["url"]] = GONE  # it was found healthy, and its own commit is no release to roll back to
        s.step(60)
        assert s.state == "healthy" and [x[0] for x in s.platform.sent] == ["deploy"]


def test_a_release_on_its_way_needs_the_config_it_was_sent_with():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.step(0)
        assert "adapter" in refused(release.step, s.p, WATCH, Checks(GREEN), s.at(1))
        s.central(runner="docker", deploy_environments={"demo": ["staging", "elsewhere"]})
        s.configure(environments=[{**s.block["environments"][0], "name": "elsewhere"}])
        assert "no environment staging" in refused(s.step, 1) and s.state == "deploying-staging"
        s.configure(enabled=False, environments=[{**s.block["environments"][0], "name": "staging"}])
        s.step(2)
        assert s.state == "verifying-staging", "turned off, no new deploy starts; one that started is seen through"


def test_every_row_reaches_the_evidence_once_and_in_order():
    with site("staging") as (f, s):
        sha, = push(f, "b.txt")
        (f.jobs / "004-dark-mode").mkdir()
        (f.jobs / "004-dark-mode" / "job.json").write_text(json.dumps({"id": "004-dark-mode", "pr": 7}))
        f.github(pulls=[pull(7, sha)])
        s.step(0)
        project = [entry for folder, entry in s.proved if folder == f.folder]
        assert project == [{"kind": "release", "row": row} for row in all_rows(f)], project
        job = [entry["row"]["to"] for folder, entry in s.proved if folder == f.jobs / "004-dark-mode"]
        assert job == ["watching-ci", "deploying-staging"] and len(s.proved) == len(project) + 2

        def broken(folder, entry):
            raise ValueError("bad chain")

        kept, s.tools = s.tools, s.tools._replace(prove=broken)
        assert "bad chain" in refused(s.step, 1) and "bad chain" in refused(s.step, 2)
        assert s.last["health"]["home"]["passes"] == 1, "evidence that can't be written stops the jobs, not the deploy"
        s.tools = kept
        for minute in (3, 4):
            s.step(minute)
        assert s.state == "healthy" and all_rows(f)[-1]["health"]["home"]["passes"] == 3
        assert [e["row"] for folder, e in s.proved if folder == f.folder] == all_rows(f)
        with (f.folder / "releases.jsonl").open("ab") as log:
            log.write(b'{"at": "half')  # a process killed half way through a row
        push(f, "c.txt")
        s.step(6)
        s.step(7)
        assert s.proved[-1][1]["row"]["to"] == "verifying-staging"


def test_the_evidence_goes_on_while_a_person_is_waited_for():
    with site("staging") as (f, s):
        push(f, "b.txt")
        s.step(0)
        s.platform.says["deploy"] = AdapterError("duplicate")
        refused(s.step, 1)
        cli("abandon", s.last["id"], stdin="both cancelled")
        assert s.proved[-1][1]["row"]["to"] == "deploying-staging"
        assert "duplicate" in refused(s.step, 2) and s.proved[-1][1]["row"]["to"] == "abandoned"
        (f.folder / "releases.jsonl").write_bytes(b"")
        assert "shorter" in refused(s.step, 3), "somebody took rows away"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
