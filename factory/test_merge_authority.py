"""May this merge go without a person (RM-021, slices 1, 3, 6 and 9): one case for each thing that must say no, alone,
beside a job that has everything. A fact that is left out or has an odd value must say no too, and nothing raises.

Run from anywhere: python factory/test_merge_authority.py
Needs no git, Docker, network or model.
"""

import copy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import allowance  # noqa: E402
import merge_authority as ma  # noqa: E402

HEAD, TIP = "a" * 40, "b" * 40  # the reviewed head, and that head merged with the base: what GitHub merges
ODD = (None, True, False, 0, 1, -1, float("nan"), "", "x", "PASS", [], ["x"], [None], [[]], {}, {"x": 1}, {"x": None}, (), b"x")


def entry(bundle, kind):
    return next(e for e in bundle["entries"] if e["kind"] == kind)


def bundle(**separation):
    """The parts of a round's evidence bundle that are read, as job's write_evidence words them."""
    return {"version": 3, "entries": [
        {"kind": "commit", "job": "042-x", "round": 2, "commit": HEAD},
        {"kind": "review", "reviewer": "code", "verdict": "PASS", "commit": HEAD, "lab": "codex", "family": "openai"},
        {"kind": "review", "reviewer": "redteam", "verdict": "PASS", "commit": HEAD, "lab": "gemini", "family": "google"},
        {"kind": "separation", "round": 2, "mode": "required", "builder": {"ref": "opus", "family": "anthropic"},
         "holdout": {"ref": "codex:o", "families": ["openai"]}, "result": "pass", "reason": "none is the builder's",
         **separation}]}


def green(**change):
    """The facts of a job with every item of evidence, after the CI wait."""
    gate = {"GATE": "PASS", "CHECKS_SHA256": "c" * 64, "HOLDOUTS": "PASS"}
    return {"job": "042-x", "round": 2, "decision": "APPROVE", "decided": True, "reviewers": ["code", "redteam"],
            "reviews": {"code": ["PASS", HEAD], "redteam": ["PASS", HEAD]}, "reviewed_head": HEAD, "merge_commit": TIP,
            "gate": {**gate, "COMMIT": HEAD}, "merge_gate": {**gate, "COMMIT": TIP}, "bundle": bundle(),
            "risk_floor": "low", "intake_risk": "low", "always_stop": [], "held": False, "red_base": [], "stopped": {},
            "checks": [("test (linux)", "completed", "success"), ("lint", "completed", "success")],
            "runner": "docker", "required_checks": ["test (linux)"], "holdouts": True, "bundle_problem": None,
            "key_in_home": False, **change}


def items(facts, **kw):
    return [m.split(":")[0] for m in ma.unattended_evidence(facts, **kw)]


# ---- Slice 1: the evidence checklist -----------------------------------------


def test_a_job_with_every_item_misses_nothing():
    assert ma.unattended_evidence(green()) == []
    assert list(ma.EVIDENCE) == [f"E{n}" for n in range(1, 13)]


def test_each_item_is_asked_on_its_own():
    ok = green()
    other_job, other_round, other_head, two, old = (copy.deepcopy(ok["bundle"]) for _ in range(5))
    entry(other_job, "commit")["job"], entry(other_round, "commit")["round"] = "041-x", 1
    entry(other_head, "commit")["commit"], old["version"] = TIP, 2
    two["entries"].append(entry(two, "commit"))
    for item, change in (
            ("E1", {"decision": "ESCALATE"}), ("E1", {"decision": "APPROVE, mostly"}), ("E1", {"decision": None}),
            ("E1", {"decided": False}),
            ("E2", {"reviews": {"code": ["PASS", HEAD], "redteam": ["CHANGES", HEAD]}}),
            ("E2", {"reviews": {"code": ["PASS", HEAD], "redteam": ["no-evidence", HEAD]}}),
            ("E2", {"reviews": {"code": ["PASS", HEAD], "redteam": ["PASS", TIP]}}),
            ("E2", {"reviews": {"code": ["PASS", HEAD], "redteam": ["PASS", None]}}),
            ("E2", {"reviews": {"code": ["PASS", HEAD]}}),
            ("E2", {"reviews": {**ok["reviews"], "ux": ["BLOCKED", HEAD]}}),
            ("E2", {"reviewers": [], "reviews": {}}),
            ("E3", {"gate": {**ok["gate"], "GATE": "FAIL"}}), ("E3", {"gate": {**ok["gate"], "COMMIT": TIP}}),
            ("E3", {"gate": {}}), ("E3", {"gate": {"GATE": "UNREADABLE"}}),
            ("E3", {"gate": {**ok["gate"], "LOCAL_FAIL_OVERRIDDEN_BY_CI": "{}"}}),
            ("E4", {"merge_gate": {**ok["merge_gate"], "GATE": "FAIL"}}),
            ("E4", {"merge_gate": {**ok["merge_gate"], "COMMIT": HEAD}}),
            ("E4", {"merge_gate": {**ok["merge_gate"], "LOCAL_FAIL_OVERRIDDEN_BY_CI": "{}"}}),
            ("E4", {"merge_commit": HEAD}),
            ("E5", {"bundle_problem": "the signature does not match"}), ("E5", {"key_in_home": True}),
            *(("E5", {"bundle": b}) for b in (other_job, other_round, other_head, two, old)),
            ("E6", {"runner": "local"}), ("E6", {"runner": None}),
            ("E7", {"risk_floor": "medium"}), ("E7", {"risk_floor": "high"}), ("E7", {"intake_risk": "medium"}),
            ("E7", {"intake_risk": None}),
            ("E8", {"always_stop": ["the issue is labelled `human-merge`"]}), ("E8", {"always_stop": None}),
            ("E9", {"checks": [("test (linux)", "completed", "failure")]}),
            ("E10", {"held": True}), ("E10", {"held": None}), ("E10", {"red_base": ["test (linux)"]}),
            ("E10", {"red_base": None}), ("E10", {"stopped": {"lint": [1, 2, 3]}}), ("E10", {"stopped": None}),
            ("E11", {"holdouts": False}), ("E11", {"merge_gate": {**ok["merge_gate"], "HOLDOUTS": "FAIL (exit 1)"}}),
            ("E11", {"merge_gate": {**ok["merge_gate"], "HOLDOUTS": "not run"}}),
            ("E11", {"merge_gate": {k: v for k, v in ok["merge_gate"].items() if k != "HOLDOUTS"}}),
            ("E12", {"bundle": bundle(result="refuse")})):
        assert items(green(**change)) == [item], (item, change, ma.unattended_evidence(green(**change)))


def test_a_reason_says_what_is_wrong():
    for change, words in (({"always_stop": ["it changes sensitive paths: a", "b"]}, "it changes sensitive paths: a; b"),
                          ({"bundle_problem": "the digest does not match"}, "the digest does not match"),
                          ({"red_base": ["lint"]}, "lint"), ({"stopped": {"unit": [1]}}, "unit"),
                          ({"checks": [("test (linux)", "completed", "failure")]}, "test (linux)")):
        [why] = ma.unattended_evidence(green(**change))
        assert words in why, why


def test_no_commit_on_record_never_equals_no_commit():
    """None == None must not read as 'the review is for the reviewed head'."""
    gone = {"reviewed_head": None, "reviews": {"code": ["PASS", None], "redteam": ["PASS", None]}, "gate": {"GATE": "PASS"}}
    facts = green(**gone)
    entry(facts["bundle"], "commit")["commit"] = None
    assert items(facts) == ["E2", "E3", "E5"], ma.unattended_evidence(facts)
    assert items(green(merge_commit=None, merge_gate={"GATE": "PASS", "HOLDOUTS": "PASS"})) == ["E4"]
    for short in ("a" * 39, "A" * 40, "a" * 40 + "\n", ""):
        assert "E2" in items(green(reviewed_head=short, reviews={"code": ["PASS", short], "redteam": ["PASS", short]}))


def test_ci_must_have_finished_and_passed_on_the_merge_commit():
    done, bad = ("completed", "success"), []
    ok = ([("a", *done)], [("a", *done), ("b", *done)], [["a", *done]])
    for checks in ok:
        assert items(green(required_checks=None, checks=checks)) == items(green(required_checks=[], checks=checks)) == bad
    for checks in ([], None, "no checks reported", {}, [("a", "in_progress", None)], [("a", *done), ("b", "queued", None)],
                   [("a", "completed", "failure")], [("a", *done), ("b", "completed", "cancelled")],
                   [("a", "completed", "skipped")], [("a", *done), ("b", "completed", "neutral")],
                   [("a", "pending", "success")], [("a",)], [None], [(f"c{n}", *done) for n in range(100)]):
        for names in (None, [], ["a"]):
            got = items(green(required_checks=names, checks=checks))
            only_a = names and checks and isinstance(checks, list) and ("a", *done) in checks and len(checks) < 100
            assert got == ([] if only_a else ["E9"]), (names, checks, got)
    twice = [("a", "completed", "failure"), ("a", *done)]
    assert items(green(required_checks=["a"], checks=twice)) == ["E9"], "every run of a required check, not one of them"
    assert items(green(required_checks=["a", "b"], checks=[("a", *done)])) == ["E9"], "b never ran"
    for names in ("a", ["a", 1], [""], {"a": 1}, [None], True, 0):
        assert items(green(required_checks=names, checks=[("a", *done)])) == ["E9"], names


def test_a_job_green_up_to_e10_still_stops_at_e11_and_e12():
    facts = green(holdouts=False)
    facts["bundle"]["entries"] = [e for e in facts["bundle"]["entries"] if e["kind"] != "separation"]
    got = ma.unattended_evidence(facts)
    assert [g.split(":")[:2] for g in got] == [["E11", " not available"], ["E12", " not available"]], got


def test_no_verifier_may_share_the_builders_family():
    def said(family, kind="review", builder="anthropic", **change):
        b = bundle(builder={"ref": "opus", "family": builder})
        if kind == "review":
            entry(b, "review")["family"] = family
        else:
            entry(b, "separation")["holdout"]["families"] = family
        return items(green(bundle=b, **change))

    assert said("openai") == [] and said(["openai", "google"], "holdout") == []
    for family in ("anthropic", "unverified", None, "", 0, ["openai"]):
        assert said(family) == said([family], "holdout") == said(["openai", family], "holdout") == ["E12"], family
    assert said([], "holdout") == said(None, "holdout") == ["E12"]
    for builder in (None, "unverified", "", 0):
        assert said("openai", builder=builder) == ["E12"], builder
    assert said("openai", reviewers=["code", "redteam", "ux"], reviews={r: ["PASS", HEAD] for r in ("code", "redteam", "ux")}
                ) == ["E12"], "a reviewer the bundle has no run of"
    two = bundle()
    two["entries"].append(entry(two, "separation"))
    alone = bundle()
    del entry(alone, "separation")["holdout"]
    assert items(green(bundle=two)) == items(green(bundle=alone)) == ["E12"]


def test_a_fact_left_out_is_an_item_missing():
    for key in green():
        facts = green()
        del facts[key]
        got = ma.unattended_evidence(facts)
        assert got and all(f"no {key}" in g for g in got), (key, got)
    assert len(ma.unattended_evidence({})) == 12


def test_no_odd_value_of_any_fact_passes_or_raises():
    for key, right in green().items():
        for odd in ODD:
            same = type(odd) is type(right) and odd == right
            unset = key == "required_checks" and odd in (None, [])  # then every check must pass
            got = ma.unattended_evidence(green(**{key: odd}))
            assert (got == []) == (same or unset), (key, odd, got)
    for facts in ODD:
        assert len(ma.unattended_evidence(facts)) == 12, facts


def test_before_ci_only_what_ci_brings_may_be_missing():
    """At approve there is no merge gate and no CI yet: a job that is short of anything else need not wait for them."""
    facts = {k: v for k, v in green().items() if k not in ma.LATE}
    assert items(facts) == ["E4", "E9", "E11"] and items(facts, early=True) == []
    assert items({**facts, "holdouts": False}, early=True) == ["E11"], "no CI run turns holdouts on"
    assert items({**facts, "decision": "ESCALATE", "required_checks": "a"}, early=True) == ["E1", "E9"]
    assert items({**facts, "checks": []}, early=True) == ["E9"], "a late fact that is there is judged"
    for key in facts:
        assert items({k: v for k, v in facts.items() if k != key}, early=True), key


# ---- Slice 3: the daily cap and the ceiling ----------------------------------


def caps(mine, top):
    return {"merge": {"daily_cap": mine}}, {"merge": {"max_daily_cap": top}}


def test_the_second_merge_of_a_day_is_over_a_cap_of_one():
    for level in ("L3-probation", "L3", "L4"):
        assert ma.over_cap(*caps(1, 1), level, 0) is None, level
        assert "cap is 1" in ma.over_cap(*caps(1, 1), level, 1), level
    assert ma.over_cap(*caps(5, 9), "L3", 4) is None and "cap is 5" in ma.over_cap(*caps(5, 9), "L3", 5)
    assert ma.over_cap(*caps(100, 100), "L3", 99) is None and ma.over_cap(*caps(5, 5), "L3-probation", 0) is None
    assert "cap is 1" in ma.over_cap(*caps(5, 5), "L3-probation", 1), "probation is one a day, whatever the project asks"


def test_a_cap_that_is_missing_or_above_the_central_one_allows_nothing():
    mine, top = caps(1, 9)
    for config, central in (({}, {}), ({"merge": {}}, top), (mine, {}), caps(0, 9), caps(0, 0), ({"merge": None}, top),
                            ({"merge": [1]}, top)):
        assert ma.over_cap(config, central, "L3", 0), (config, central)
    assert "above the central" in ma.over_cap(*caps(2, 1), "L3", 0), "refused, not clipped to the central cap"
    for odd in (*(o for o in ODD if not (type(o) is int and o == 1)), 101):
        assert ma.over_cap(*caps(odd, 100), "L3", 0) and ma.over_cap(*caps(1, odd), "L3", 0), odd
    for today in (-1, None, True, False, "0", 0.0):
        assert ma.over_cap(*caps(1, 1), "L3", today), today
    for level in ("L0", "L1", "L2", "l3", None, ["L3"]):
        assert "cap is 0" in ma.over_cap(*caps(1, 1), level, 0), level


def test_nothing_above_low_risk_merges_whatever_the_ceiling():
    for risk in ("medium", "high", "LOW", "critical"):
        for facts in (green(risk_floor=risk), green(intake_risk=risk)):
            assert items(facts) == ["E7"], risk
    assert ma.CEILING == "low"


def test_a_merge_by_hand_neither_fills_the_cap_nor_feeds_the_allowance():
    saved = {"mode": "unattended", "effective": "L3", "unattended": True, "reasons": [], "policy_id": "p"}
    assert ma.merged_by_hand(saved) == {**saved, "unattended": False, "reasons": ["merged by hand"]}
    assert saved["unattended"] is True, "what was saved is left as it was"
    row = {"at": "2026-01-01T00:00:00Z", "job": "042-x", "from": "merging", "to": "merged", "pr": 7}
    assert len(allowance.factory_merges([{**row, "authority": saved}], [])) == 1
    for before in (saved, None, "x", {}):
        assert allowance.factory_merges([{**row, "authority": ma.merged_by_hand(before)}], []) == [], before


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
