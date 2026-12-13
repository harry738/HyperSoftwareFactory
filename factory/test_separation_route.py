"""RM-089 design slice 8a: separation in route. proc.separate() refuses, under `separation: required`, a code reviewer,
red-team reviewer or holdout of the builder's family or `unverified`, and adds a `redteam` reviewer (every risk under
required, medium/high under shadow). Off, or shadow with no labs block, is today's assignment; required with no labs
block is refused. Every refusal is first shown
passing an accept-all stub, then refused, then accepted once the config is fixed.

Run from the repo root: python factory/test_separation_route.py
In-memory configs with two stand-in labs (claude/anthropic, altlab/otherco) and proc.LAB_ADAPTERS patched; the
route end-to-end cases use a temp FACTORY_HOME and claude only. No model, no network.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

PROJECT = "project-alpha"
CLAUDE = {"family": "anthropic", "models": {m: "anthropic" for m in ("fable", "opus", "sonnet", "haiku")},
          "roles": "*"}
ALTLAB = {"family": "otherco", "models": {"alt-u": "unverified", "alt-1": "otherco"}, "ladder": ["alt-1"],
          "roles": ["holdout", "reviewer-code", "reviewer-redteam"], "projects": [PROJECT], "credential": "static",
          "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20}
CENTRAL = {"runner": "docker", "labs": {"claude": CLAUDE, "altlab": ALTLAB}, "separation": "required"}
ROUTING = {"low": {"code": "altlab:alt-1"}, "medium": {"code": "altlab:alt-1"}, "high": {"code": "altlab:alt-1"}}
CONFIG = {"routing": ROUTING, "surface_reviewers": {}}
V2 = {"version": 2, "builder": "sonnet", "holdout": "altlab:alt-1", "reviewers": {"code": "altlab:alt-1"},
      "grade": "medium", "grade_source": "intake"}
STUB = lambda agents, *a: agents  # noqa: E731  (accepts everything, adds nothing)


def central(**changes):
    c = copy.deepcopy(CENTRAL)
    c.update(changes)
    return c


def agents(**changes):
    a = copy.deepcopy(V2)
    a.update(changes)
    return a


def separate(a, risk="low", c=CENTRAL, p=CONFIG, holdouts=False, check=None):
    return (check or proc.separate)(a, risk, c, p, PROJECT, holdouts)


def refused(a, expect, **kw):
    """The stub accepts it; the real check refuses it, naming expect."""
    assert separate(a, check=STUB, **kw) == a, "the stub refused"
    try:
        got = separate(a, **kw)
    except ValueError as e:
        assert expect in str(e) and "separation required" in str(e), (expect, str(e))
        return
    raise AssertionError(f"expected a refusal naming {expect!r}, got {got}")


def test_effective_separation_is_the_higher():
    for top, mine, want in (("off", None, "off"), ("off", "shadow", "shadow"), ("shadow", "required", "required"),
                            ("required", None, "required"), ("shadow", "shadow", "shadow")):
        assert proc.effective_separation({"separation": top}, {} if mine is None else {"separation": mine}) == want
    assert proc.effective_separation({}, {}) == "off"


def test_same_family_code_reviewer_refused():
    refused(agents(reviewers={"code": "sonnet"}), "code reviewer sonnet is anthropic")
    refused({"reviewers": {"code": "sonnet"}}, "builder's anthropic")  # a version 1 job builds on claude
    assert separate(agents())["reviewers"]["code"] == "altlab:alt-1"
    # an altlab builder makes a claude code reviewer independent, and the altlab one not
    assert separate(agents(builder="altlab:alt-1", reviewers={"code": "sonnet"}))["reviewers"]["redteam"] == "sonnet"
    refused(agents(builder="altlab:alt-1"), "code reviewer altlab:alt-1 is otherco")


def test_redteam_with_no_cross_family_lab_refused():
    no_red = central(labs={"claude": CLAUDE, "altlab": {**ALTLAB, "roles": ["holdout", "reviewer-code"]}})
    refused(agents(), "no lab serves reviewer-redteam outside the builder's family anthropic", c=no_red)
    # the project dropping the role refuses as well
    refused(agents(), "reviewer-redteam", p={**CONFIG, "labs": {"altlab": {"roles": ["reviewer-code"]}}})
    assert separate(agents())["reviewers"]["redteam"] == "altlab:alt-1"
    # no code reviewer to prefer: the first independent model, central labs order then the lab's ladder
    assert proc.pick_ref("reviewer-redteam", "anthropic", CENTRAL, CONFIG, PROJECT) == "altlab:alt-1"


def test_unverified_never_counts():
    refused(agents(reviewers={"code": "altlab:alt-u"}), "code reviewer altlab:alt-u is unverified")
    only_u = central(labs={"claude": CLAUDE, "altlab": {**ALTLAB, "models": {"alt-u": "unverified"}, "ladder": []}})
    p = {**CONFIG, "routing": {t: {"code": "sonnet"} for t in ROUTING}}
    try:
        proc.pick_ref("reviewer-redteam", "anthropic", only_u, p, PROJECT, "altlab:alt-u")
        raise AssertionError("an unverified red-team was picked")
    except ValueError as e:
        assert "outside the builder's family" in str(e), e
    # with holdouts on, an unverified or builder-family holdout is refused; with them off it is not checked
    refused(agents(holdout="altlab:alt-u"), "holdout altlab:alt-u is unverified", holdouts=True)
    refused(agents(holdout="opus"), "holdout opus is anthropic", holdouts=True)
    refused(agents(holdout=None), "holdout claude is anthropic", holdouts=True)  # run writes holdouts on claude
    assert separate(agents(holdout="opus"))["holdout"] == "opus"
    assert separate(agents(), holdouts=True)["holdout"] == "altlab:alt-1"


def test_redteam_by_risk_and_mode():
    for risk in ("low", "medium", "high"):
        assert separate(agents(), risk)["reviewers"]["redteam"] == "altlab:alt-1", risk
        shadow = separate(agents(reviewers={"code": "sonnet"}), risk, central(separation="shadow"))
        assert ("redteam" in shadow["reviewers"]) == (risk != "low"), (risk, shadow)
        assert shadow["reviewers"]["code"] == "sonnet"  # shadow refuses nothing
        # an independent family wins over the code reviewer's own model, below required too
        assert shadow["reviewers"].get("redteam", "altlab:alt-1") == "altlab:alt-1", shadow
    # shadow with no lab serving the red-team: nothing added, nothing refused
    none = central(separation="shadow", labs={"claude": {**CLAUDE, "roles": "*"}})
    p = {**CONFIG, "routing": {t: {"code": "sonnet"} for t in ROUTING}, "labs": {"claude": {"roles": ["reviewer-code"]}}}
    assert separate({"reviewers": {"code": "sonnet"}}, "high", none, p) == {"reviewers": {"code": "sonnet"}}
    # a version 1 job saves only claude's models: with claude not serving the red-team, another lab is not added
    v1 = {"reviewers": {"code": "sonnet"}}
    shadow, p = central(separation="shadow"), {**p, "labs": {"claude": {"roles": ["builder", "reviewer-code"]}}}
    assert proc.pick_ref("reviewer-redteam", "anthropic", shadow, p, PROJECT, "sonnet") == "altlab:alt-1"  # the bug
    assert proc.labs_problem(shadow, p, PROJECT) is None
    assert separate(v1, "medium", shadow, p) == v1
    assert proc.agents_problem(separate(v1, "medium", shadow, CONFIG), shadow, CONFIG, PROJECT) is None
    # the project raises shadow to required
    refused(agents(reviewers={"code": "sonnet"}), "code reviewer", c=central(separation="shadow"),
            p={**CONFIG, "separation": "required"})


def test_off_is_todays_assignment():
    for a in (agents(reviewers={"code": "sonnet"}), {"reviewers": {"code": "sonnet"}}):
        for c in (central(separation="off"), {k: v for k, v in CENTRAL.items() if k != "separation"}):
            assert separate(a, "high", c) is a
        assert separate(a, "high", {"separation": "shadow"}) is a  # no labs block: today's single lab
        try:  # ... which required cannot pass: refused, not silently skipped
            separate(a, "high", {"separation": "required"})
            raise AssertionError("required with no labs block passed")
        except ValueError as e:
            assert "needs the central labs block" in str(e), e


# End to end through factory/bin/route: claude is the only lab with an adapter, so required always refuses.

HOME = Path(tempfile.mkdtemp(prefix="factory-home-"))
(HOME / "projects" / "test").mkdir(parents=True)
JOBS = HOME / "work" / "test" / "jobs"
JOBS.mkdir(parents=True)
ENV = {**os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "test"}
_n = [0]


def route(central_conf, risk="medium"):
    """Route a fresh job under central_conf: (exit code, stdout, stderr, the saved job.json text)."""
    (HOME / "config.json").write_text(json.dumps(central_conf))
    (HOME / "projects" / "test" / "config.json").write_text((ROOT / "factory" / "config.json").read_text())
    _n[0] += 1
    job_id = f"{_n[0]:03d}-sep"
    d = JOBS / job_id
    d.mkdir()
    (d / "usage.jsonl").write_text("")
    (d / "intake.md").write_text(f"DECISION: ACCEPT\nRESCOPED: no\nRISK: {risk}\nSURFACES: ui\n\nWhy.\n")
    job = {"id": job_id, "issue": 1, "title": "t", "issue_url": "", "pr": None, "pr_url": None,
           "branch": f"factory/{job_id}", "worktree": "", "stage": "intake", "round": 0, "round_limit": 3,
           "intake": None, "agents": None, "gate": None, "reviews": {}, "cost_usd": 0.0,
           "started": "2026-01-01T00:00:00Z", "ended": None, "budget_usd": None, "is_followup": False}
    (d / "job.json").write_text(json.dumps(job, indent=2) + "\n")
    r = subprocess.run([sys.executable, "-X", "utf8", str(BIN / "route"), job_id], env=ENV, capture_output=True,
                       text=True)
    return r.returncode, r.stdout.replace(job_id, "<job>"), r.stderr, (d / "job.json").read_text().replace(job_id, "<job>")


def test_route_off_and_shadow_without_another_family_save_todays_agents():
    labs = {"labs": {"claude": CLAUDE}}
    today = route(labs)
    assert today[0] == 0 and json.loads(today[3])["agents"] == {"reviewers": {"code": "sonnet", "ux": "sonnet",
                                                                              "ui": "haiku"}}, today
    assert route({**labs, "separation": "off"}) == today
    assert route({"separation": "shadow"}) == route({}) == today  # no labs block
    # shadow at low risk adds nothing; at medium the red-team reuses the code model, the only one that serves
    assert route({**labs, "separation": "shadow"}, "low") == route(labs, "low")
    code, out, err, saved = route({**labs, "separation": "shadow"})
    assert code == 0 and json.loads(saved)["agents"]["reviewers"]["redteam"] == "sonnet", err


def test_route_required_refuses_and_saves_nothing():
    code, out, err, saved = route({"labs": {"claude": CLAUDE}, "separation": "required"})
    assert code == 1 and "separation required: the code reviewer sonnet is anthropic" in err, err
    assert json.loads(saved)["agents"] is None and out == ""
    code, out, err, saved = route({"separation": "required"})  # no labs block: refused, not today's agents
    assert code == 1 and "separation required needs the central labs block" in err, err
    assert json.loads(saved)["agents"] is None and out == ""


if __name__ == "__main__":
    real = proc.LAB_ADAPTERS
    proc.LAB_ADAPTERS = {"claude", "altlab"}
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print(f"ok {name}")
    finally:
        proc.LAB_ADAPTERS = real
        shutil.rmtree(HOME, ignore_errors=True)
