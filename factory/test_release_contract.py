"""A release with the real deploy adapter and the real prober's own reading of a request (RM-071, RM-016): the stand-ins of
the other test_release_*.py files could agree with factory/bin/release and with nothing else. GitHub is a list of runs
and deployments here, and no probe leaves the process.

Run from anywhere: python factory/test_release_contract.py
"""

import json
import re
import sys
from datetime import timedelta

from test_release import BIN, refused, swapped
from test_release_deploy import API, D1, D2, HOME, release
from test_release_hold import held
from test_release_rehearsal import land, rehearsals, stage
from test_release_step import states

import adapter_github  # test_release_deploy's load() put factory/bin on the path

sys.path.insert(0, str(BIN.parent.parent / "deploy"))
import prober  # noqa: E402


class GitHub(adapter_github.Adapter):
    """The real adapter, with what `gh` prints made here. Every run that was asked for is done by the next question."""

    def __init__(self, repo, first):
        super().__init__(repo, "deploy.yml", "main")
        self.now, self.runs, self.fails, self.first = "2026-12-06T02:00:00Z", [], set(), first
        self.deployments = {"staging": [self.deployment(first)]}

    def deployment(self, sha):
        return {"id": len(getattr(self, "runs", [])) + 1, "sha": sha, "created_at": self.now,
                "payload": {"digest": D1 if sha == self.first else D2}}

    def _gh(self, *args):
        if args[:2] == ("workflow", "run"):
            assert args[2:5] == ("deploy.yml", "--ref", "main"), args
            asked = dict(x.split("=", 1) for x in args[6::2])
            done = "failure" if asked["action"] in self.fails else "success"
            self.runs.append({"databaseId": len(self.runs) + 1, "displayTitle": f"Deploy {asked['release_id']} (HSF)",
                              "status": "completed", "conclusion": done, "createdAt": self.now})
            if done == "success":
                self.deployments[asked["environment"]].insert(0, self.deployment(asked["sha"]))
            return b""
        if args[:2] == ("run", "list"):
            since = args[args.index("--created") + 1].removeprefix(">=")
            return json.dumps([r for r in reversed(self.runs) if r["createdAt"] >= since]).encode()
        if env := re.search(r"/deployments\?environment=([a-z]+)&", args[1]):
            return json.dumps(self.deployments[env[1]][:1]).encode()
        assert re.search(r"/deployments/\d+/statuses", args[1]), args
        return b'[{"state": "success"}]'


def ask_prober(sick):
    """A client for a prober that answers from `sick`: the error of each URL that has one. Requests and replies are the
    lines the real one reads and writes."""
    def probe(request):
        host, path, status, marker, max_ms = prober.check(json.dumps(request).encode() + b"\n")
        assert (host, max_ms) == ("staging.project-alpha.example", request["max_ms"])
        if error := sick.get(request["url"]):
            return json.loads(json.dumps(prober.reply(error=error)))
        return json.loads(json.dumps(prober.reply(True, status, 12, None if marker is None else True)))
    return probe


def test_a_rehearsal_a_deploy_and_a_rollback_through_the_real_adapter():
    with stage() as (f, s):
        prober.ALLOW = f.tmp / "health"
        github, sick = GitHub(f.repo, f.first), {}
        s.tools = s.tools._replace(adapter=github, probe=ask_prober(sick))

        def step(minute):
            github.now = f"{s.at(minute):%Y-%m-%dT%H:%M:%SZ}"
            s.step(minute)

        def until(state, minute):
            for minute in range(minute, minute + 40):
                step(minute)
                if s.state == state:
                    return minute + 1
            raise AssertionError(f"not {state}: {s.last}")

        assert (s.good()["staging"]["sha"], s.good()["staging"]["digest"]) == (f.first, D1)
        github.now = f"{s.at(0):%Y-%m-%dT%H:%M:%SZ}"
        release.rehearse(s.p, "staging", s.tools, s.at(0))
        minute = until("rehearsed", 1)
        assert rehearsals(f)[-1]["ok"] is True and len(github.runs) == 2

        s.configure(enabled=True)
        good = land(f, "a.txt", "x")
        minute = until("healthy", minute)
        assert s.good()["staging"]["sha"] == good and s.good()["staging"]["digest"] == D2 and len(github.runs) == 3
        assert s.last["artifact"] == {"sha": good, "digest": D2, "run_id": 3}

        bad = land(f, "b.txt", "x")
        sick.update({HOME["url"]: "timeout", API["url"]: "connect"})
        minute = until("rolling-back", minute)
        assert s.last["health"] == {} and "15 minutes" in s.last["reason"]
        sick.clear()
        minute = until("rolled-back", minute)
        assert github.deployments["staging"][0]["sha"] == good and held(f)["why"] == "rolled-back" and len(github.runs) == 5
        titles = [re.search(r"[0-9]{14}-\S+", r["displayTitle"])[0] for r in github.runs]
        assert len(set(titles)) == 5 and [t.rsplit(".", 1)[1] for t in titles] == [
            "deploy", "rollback", "deploy", "deploy", "rollback"]
        assert states(s.p)[bad] == "rolled-back"

        github.fails.add("rollback")
        release.roll_back(s.p, "staging", s.tools, s.at(minute))
        assert "failed" in refused(step, minute + 1) and held(f)["operator_only"] is True


def test_a_deploy_whose_record_cannot_be_read_is_taken_back_at_its_deadline():
    with stage() as (f, s):
        prober.ALLOW = f.tmp / "health"
        github = GitHub(f.repo, f.first)
        s.tools = s.tools._replace(adapter=github, probe=ask_prober({}))
        s.configure(enabled=True)
        with swapped(release, rehearsed=lambda *args: True):
            sha, real = land(f, "a.txt", "x"), github.deployment
            github.deployment = lambda x: {**real(x), "payload": {"digest": "sha256:none"}} if x == sha else real(x)
            for minute, state in ((0, "deploying-staging"), (1, "deploying-staging"), (14.9, "deploying-staging"),
                                  (15, "rolling-back"), (16, "rolling-back"), (17, "rolling-back"), (18, "rolling-back"),
                                  (19, "rolled-back")):
                github.now = f"{s.at(minute):%Y-%m-%dT%H:%M:%SZ}"
                s.step(minute)
                assert s.state == state, (minute, s.last)
                if state == "deploying-staging" and minute:
                    assert github.deployments["staging"][0]["sha"] == sha, "it is live, and nobody can say what it is"
        assert "bad digest" in s.last["reason"] and github.deployments["staging"][0]["sha"] == f.first
        assert held(f)["why"] == "rolled-back"


def test_what_the_prober_says_no_to_is_the_apps_and_what_breaks_it_is_not():
    with stage() as (f, s):
        prober.ALLOW = f.tmp / "health"
        for error in ("dns", "refused-address", "tls", "connect", "timeout", "not-allowed"):
            got = release.probed(HOME, s.tools._replace(probe=ask_prober({HOME["url"]: error})))
            assert got and got["ok"] is False and got["error"] == error, error
        assert release.probed(HOME, s.tools._replace(probe=ask_prober({HOME["url"]: "internal"}))) is None
        for check in (HOME, API):
            assert release.probed(check, s.tools._replace(probe=ask_prober({})))["ok"] is True
            for status, ms, matched in ((503, 12, True), (200, check["max_ms"] + 1, True), (200, 12, False)):
                matched = matched if "contains" in check else None
                if matched is None and (status, ms) == (200, 12):
                    continue
                said = prober.reply(False, status, ms, matched)
                assert release.probed(check, s.tools._replace(probe=lambda request: said)) == said


def test_the_times_of_a_release_are_the_adapters():
    with stage() as (f, s):
        first = release.sent_at(s.zero)
        again = release.sent_at(s.zero, first)
        assert first == f"{s.zero - timedelta(seconds=60):%Y-%m-%dT%H:%M:%SZ}" and again > first
        assert adapter_github.stamp(first) != adapter_github.stamp(again)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
