"""RM-088, multi-lab design slice 3 (section 5.3): labs.separation_problem() refuses, before a run starts, a config
under which `separation: required` would stop jobs at route, naming the missing piece. proc.labs_problem() checks the
rest of the labs block and leaves this part to route, per job. Every refusal is first shown passing a stub that
accepts everything, then refused by the real check.

Run from anywhere: python factory/test_labs_separation.py
In-memory configs with stand-in labs, and proc.LAB_ADAPTERS patched to let them count. No model, no network, no file.
"""

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import labs  # noqa: E402
import proc  # noqa: E402

PROJECT = "project-alpha"
CLAUDE = {"family": "anthropic", "models": {m: "anthropic" for m in ("fable", "opus", "sonnet", "haiku")}, "roles": "*"}
ALTLAB = {"family": "otherco", "models": {"alt-1": "otherco", "alt-u": "unverified"}, "ladder": ["alt-1"],
          "roles": ["builder", "holdout", "reviewer-code", "reviewer-redteam"], "projects": [PROJECT],
          "credential": "static", "max_stages_5h": 20, "max_stages_7d": 200, "max_stages_per_job": 20}
THIRD = {**ALTLAB, "family": "thirdco", "models": {"t-1": "thirdco"}, "ladder": ["t-1"]}
GRADES = {g: {"builder": b, "holdout": "altlab:alt-1"} for g, b in
          (("easy", "sonnet"), ("medium", "opus"), ("hard", "fable"))}
CENTRAL = {"runner": "docker", "separation": "required", "labs": {"claude": CLAUDE, "altlab": ALTLAB}, "grades": GRADES}
TIERS = ("low", "medium", "high")
CONFIG = {"routing": {tier: {"code": "altlab:alt-1"} for tier in TIERS}, "surface_reviewers": {"ui": {"ux": "sonnet"}}}
STUB = lambda central, project, name: None  # noqa: E731  (accepts everything)


def central(alt=None, **changes):
    """CENTRAL with keys changed (... removes one), and `alt` merged into the stand-in lab."""
    c = copy.deepcopy(CENTRAL)
    c["labs"]["altlab"].update(alt or {})
    c.update(changes)
    return {k: v for k, v in c.items() if v is not ...}


def check(c=CENTRAL, p=CONFIG, name=PROJECT, adapters=("claude", "altlab", "thirdlab"), ask=None):
    """The real check, with the stand-in labs counted as having an adapter."""
    saved, proc.LAB_ADAPTERS = proc.LAB_ADAPTERS, set(adapters)
    try:
        return (ask or labs.separation_problem)(c, p, name)
    finally:
        proc.LAB_ADAPTERS = saved


def refused(expect, c=CENTRAL, p=CONFIG, valid=True, **kw):
    """The stub accepts it, and so does labs_problem (unless valid is False); the real check refuses, naming expect."""
    assert check(c, p, ask=STUB, **kw) is None
    if valid:
        assert check(c, p, ask=proc.labs_problem, **kw) is None
    why = check(c, p, **kw)
    assert why is not None and expect in why, f"expected a refusal naming {expect!r}, got {why!r}"


def test_off_and_no_labs_block_are_today():
    assert check({}, {}) is None
    assert check({"separation": "shadow"}, {}) is None
    # nothing is asked of the labs while separation is off, so today's configs keep loading
    odd = {"family": "OtherCo", "models": {"alt-1": "OtherCo"}}
    assert check(central(odd, separation="off", grades=...)) is None


def test_a_config_labs_problem_refuses_is_refused_here_too():
    refused("central separation", central(separation="on"), valid=False)
    refused("max_stages_5h", central({"max_stages_5h": 0}), valid=False)


def test_required_passes_when_every_job_can_be_separated():
    assert check() is None
    assert check(p={**CONFIG, "holdouts": True}) is None
    assert check(central(separation="off"), {**CONFIG, "separation": "required"}) is None  # raised by the project
    assert check(central(separation="shadow")) is None


def test_required_without_a_labs_block_or_grades():
    refused("central labs block", {"separation": "required"}, {"routing": {"low": {"code": "sonnet"}}})
    # without grades every job is version 1, which holds claude's models only
    refused("grades", central(grades=...))


def test_required_names_the_missing_role():
    refused("reviewer-redteam", central({"roles": ["builder", "reviewer-code", "holdout"]}))
    # a holdout author is asked for only when holdouts are on
    own = {g: {"builder": GRADES[g]["builder"]} for g in GRADES}
    assert check(central(grades=own)) is None
    refused("holdout claude is anthropic", central(grades=own), {**CONFIG, "holdouts": True})


def test_required_needs_a_cross_family_code_reviewer_in_every_tier_and_surface():
    refused("routing.high", p={**CONFIG, "routing": {**CONFIG["routing"], "high": {"code": "opus"}}})
    refused("unverified", p={**CONFIG, "routing": {**CONFIG["routing"], "low": {"code": "altlab:alt-u"}}})
    refused("surface_reviewers.api", p={**CONFIG, "surface_reviewers": {"api": {"code": "opus"}}})


def test_required_follows_the_projects_tightening():
    refused("reviewer-redteam", p={**CONFIG, "labs": {"altlab": {"roles": ["holdout", "reviewer-code", "builder"]}}})


def test_required_checks_every_grades_builder():
    mixed = {**GRADES, "easy": {"builder": "altlab:alt-1", "holdout": "sonnet"}}
    refused("grades.easy", central(grades=mixed))  # altlab builds easy jobs and reviews them too
    third = central(grades=mixed)
    third["labs"]["thirdlab"] = THIRD
    assert check(third, {**CONFIG, "routing": {t: {"code": "thirdlab:t-1"} for t in TIERS}}) is None
    # the project's own grades are the ones route uses
    own = {g: {"builder": "fable", "holdout": "altlab:alt-1"} for g in GRADES}
    assert check(p={**CONFIG, "grades": own}) is None


def test_required_refuses_a_builder_whose_family_is_unverified():
    """Nothing can be shown to be of another family than one nobody knows."""
    grades = {g: {"builder": "altlab:alt-u", "holdout": "sonnet"} for g in GRADES}
    for reviewer in ("sonnet", "altlab:alt-1"):
        p = {"routing": {t: {"code": reviewer} for t in TIERS}, "holdouts": True}
        refused("grades.easy: the builder altlab:alt-u", central(grades=grades), p)
        one = {**{g: {"builder": "altlab:alt-1", "holdout": "sonnet"} for g in GRADES}, "hard": grades["hard"]}
        refused("altlab:alt-u" if reviewer == "sonnet" else "otherco", central(grades=one), p)
        for mode in ("shadow", "off"):
            assert check(central(grades=grades, separation=mode), p) is None


def test_no_other_lab_is_switched_on():
    """In this version only claude has an adapter, so `required` refuses every run."""
    assert proc.LAB_ADAPTERS == {"claude"}
    own = {g: {"builder": GRADES[g]["builder"]} for g in GRADES}
    claude_only = {"routing": {t: {"code": "sonnet"} for t in TIERS}}
    assert proc.labs_problem(central(grades=own), claude_only, PROJECT) is None
    assert "separation" in labs.separation_problem(central(grades=own), claude_only, PROJECT)
    assert labs.separation_problem(CENTRAL, CONFIG, PROJECT)


def test_family_names_have_one_spelling():
    """Families are compared exactly, so `Anthropic` would pass as independent of a claude builder."""
    for mode in ("shadow", "required"):
        for bad in ("Anthropic", "anthropic ", "Unverified"):
            refused("lowercase", central({"models": {"alt-1": "otherco", "alt-u": bad}}, separation=mode))
        refused("lowercase", central({"family": "OtherCo", "models": {"alt-1": "OtherCo"}}, separation=mode))


def test_neither_config_is_changed():
    c, p = copy.deepcopy(CENTRAL), copy.deepcopy(CONFIG)
    check(c, p)
    assert (c, p) == (CENTRAL, CONFIG)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
