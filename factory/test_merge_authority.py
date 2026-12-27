"""May this merge go without a person (RM-021, slices 1, 3, 6 and 9): one case for each thing that must say no, alone,
beside a job that has everything. A fact that is left out or has an odd value must say no too, and nothing raises.

Run from anywhere: python factory/test_merge_authority.py
Needs ssh-keygen (OpenSSH 8.1 or later); no git, Docker, network or model.
"""

import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import allowance  # noqa: E402
import evidence  # noqa: E402
import merge_authority as ma  # noqa: E402
import proc  # noqa: E402
import test_allowance as tla  # noqa: E402  its fixture home, which has earned L3, and its log of merges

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


# ---- Slice 6: the grant, and the one answer ----------------------------------

# proc.PROFILE does not know the design's new merge settings yet, so today every project that has one is refused. These
# tests let proc accept any value of them, so that what refuses an odd one here is this module.
NEW = ("level", "promote_after", "required_checks")
proc.PROFILE["merge"].update(dict.fromkeys(NEW, lambda value: None))
SIGNER = Path(tempfile.mkdtemp(prefix="factory-merge-authority-test-"))  # signs, and keeps the key to itself
evidence.write(SIGNER, SIGNER, [*bundle()["entries"], {"kind": "criteria", "map": {}}])
SIGNED = json.loads((SIGNER / evidence.BUNDLE).read_text(encoding="utf-8"))
verify, verified = evidence.verify, {}


def verify_once(home, bundle, folder=None):
    """The real answer for each bundle, once: ssh-keygen is slow to start on Windows, and these homes trust one signer."""
    assert Path(folder) == Path(home) / "work" / "demo" / "jobs" / "042-x", folder
    key = json.dumps(bundle, default=str)
    if key not in verified:
        verified[key] = verify(home, bundle, folder)
    return verified[key]


evidence.verify = verify_once


def ready(log=None):
    """A home whose project may merge job 042 without a person: earned L3, granted L3, on probation."""
    h = tla.home(log or tla.started())
    h.config.update({"unattended_merge": True, "evidence_gate": True, "holdouts": {"on": True}, "merge": {
        "mode": "unattended", "level": "L3", "ceiling": "LOW", "daily_cap": 5, "required_checks": ["test (linux)"]}})
    h.central.update({"runner": "docker", "merge": {"max_level": "L3", "max_daily_cap": 5}})
    shutil.copy(SIGNER / evidence.ALLOWED, h.path / evidence.ALLOWED)
    return h.write()


def policy_id(h):
    return ".".join(proc.policy_hash(c)[:12] for c in (h.central, h.config))


def facts_of(h, **change):
    """What the caller gathers: green() without the facts that merge_authority reads from the home itself."""
    facts = {k: v for k, v in green().items() if k not in ma.FROM_HOME}
    return {**facts, "bundle": copy.deepcopy(SIGNED), "policy_id": policy_id(h), **change}


def ask(h, now=tla.ta.NOW, found=(), early=False, **change):
    """The answer on what h holds now, after checking that the record says the same."""
    h.write()
    may, reasons, seen = ma.merge_authority(h.path, "demo", facts_of(h, **change), now, list(found), early)
    assert (may is True) == seen["unattended"] and seen["reasons"] == reasons, (may, reasons, seen)
    assert (may is False) == bool(reasons), (may, reasons)
    json.dumps(seen, allow_nan=False)
    return may, reasons, seen


def refused(h, words, **kw):
    may, reasons, seen = ask(h, **kw)
    assert may is False and any(words in r for r in reasons), (words, reasons)
    return seen


def test_a_merge_with_every_input_goes_and_the_record_says_on_what():
    h = ready()
    assert ask(h) == (True, [], {"mode": "unattended", "grant": "L3", "earned": "L3", "allowance": "L3-probation",
                                 "effective": "L3-probation", "policy_id": policy_id(h), "unattended": True, "reasons": []})


def test_asking_writes_nothing():
    h = ready()

    def files():
        return {p: p.read_bytes() for p in h.path.rglob("*") if p.is_file()}

    before = files()
    for facts, want in ((facts_of(h), True), (facts_of(h, policy_id="other"), False), (None, False)):
        assert ma.merge_authority(h.path, "demo", facts, tla.ta.NOW, [])[0] is want and files() == before, facts


def test_the_level_is_the_lowest_of_grant_central_earned_and_allowance():
    h, levels = ready(), ("L0", "L1", "L2", "L3", "L4")
    for grant in levels:
        for top in levels:
            h.config["merge"]["level"], h.central["merge"]["max_level"] = grant, top
            may, reasons, seen = ask(h)
            assert (may is True) == (grant in ("L3", "L4") and top >= grant), (grant, top, reasons)
            if grant > top:
                assert any("above the central" in r for r in reasons) and seen["effective"] == "L0", (grant, top, seen)
            elif not may:
                assert seen["effective"] == grant and any(f"level is {grant}" in r for r in reasons), (grant, top, seen)
    h.config["merge"]["level"], h.central["merge"]["max_level"] = "L4", "L4"
    h.rehearsals = []  # no rollback was rehearsed, so L3 is not earned
    seen = refused(h, "level is L2")
    assert (seen["grant"], seen["earned"], seen["allowance"], seen["effective"]) == ("L4", "L2", "L2", "L2"), seen


def test_the_allowance_decides_too():
    h = ready()
    (h.folder / "allowance.jsonl").unlink()
    assert refused(h, "level is L0")["allowance"] == "L0", "a grant and an earned level alone allow nothing"
    log = tla.started()
    log.merge(900, 40)
    log.run(41, [tla.merged_pr(901, "Revert #900", 41)])
    assert refused(ready(log), "level is L2")["allowance"] == "L2", "an escape took it away"
    log = tla.started()
    log.streak(20, day=40, first=900)
    assert [r["kind"] for r in log.run(60)] == ["promote"]
    assert ask(ready(log))[2]["effective"] == "L3"


def test_an_escape_found_now_or_a_search_not_made_stops_it():
    log = tla.started()
    log.merge(900, 80)  # no grade yet
    h = ready(log)
    assert ask(h)[0] is True
    assert refused(h, "level is L2", found=[tla.merged_pr(901, "Revert #900", 81)])["allowance"] == "L2"
    may, reasons, _ = ma.merge_authority(h.path, "demo", facts_of(h), tla.ta.NOW)
    assert may is False and any("hold" in r and "escape-scan-unreadable" in r for r in reasons), reasons


def test_an_active_hold_stops_it_and_a_release_lets_it_go():
    log = tla.started()
    log.engine.append({"at": tla.at(42), "kind": "hold", "from": "L3-probation", "to": "L3-probation",
                       "because": {"source": "watch", "pr": 900}, "who": "engine"})
    assert refused(ready(log), "watch")["effective"] == "L3-probation"
    log.release(log.engine[-1], 43)
    assert ask(ready(log))[0] is True


def test_the_second_merge_of_the_day_waits_for_tomorrow():
    log = tla.started()
    log.merge(900, 90)
    h = ready(log)
    assert refused(h, "the daily cap is 1", now=tla.moment(90, 2))
    assert refused(h, "the daily cap is 1", now=tla.moment(90, 23))
    assert ask(h, now=tla.moment(91))[0] is True, "a UTC day"
    h.events[-1]["authority"] = ma.merged_by_hand(h.events[-1]["authority"])
    assert ask(h, now=tla.moment(90, 2))[0] is True, "a person made that one"
    h.config["merge"]["daily_cap"] = 0
    refused(h, "the daily cap is 0")
    del h.config["merge"]["daily_cap"]
    refused(h, "the daily cap is 0")
    h.config["merge"]["daily_cap"] = 6
    refused(h, "above the central merge.max_daily_cap 5")


def test_each_switch_alone_says_no():
    h = ready()
    config, central = h.config, h.central

    def change(where, key, value):
        h.config, h.central = copy.deepcopy(config), copy.deepcopy(central)
        block = {"config": h.config, "central": h.central, "merge": h.config["merge"], "top": h.central["merge"]}[where]
        if value is None:
            del block[key]
        else:
            block[key] = value
        return h

    for where, key, value, words in (
            ("config", "unattended_merge", False, "unattended merge is off"),
            ("config", "unattended_merge", "true", "unattended merge is off"),
            ("config", "evidence_gate", None, "evidence gate"), ("config", "holdouts", None, "E11: not available"),
            ("config", "holdouts", False, "E11: not available"),
            ("config", "merge", None, "supervised"), ("config", "merge", "unattended", "merge"),
            ("config", "schedule", {"windows": 1}, "schedule.windows"),
            ("merge", "mode", "supervised", "supervised"), ("merge", "mode", None, "supervised"),
            ("merge", "level", None, "level is L0"), ("merge", "level", "l3", "merge.level is not one of"),
            ("merge", "level", "L3-probation", "merge.level is not one of"),
            ("merge", "ceiling", "TOP", "merge.ceiling"), ("merge", "promote_after", 1, "promote_after"),
            ("merge", "required_checks", "test (linux)", "required_checks"), ("merge", "levle", "L3", "levle"),
            ("central", "runner", None, "E6"), ("central", "runner", "local", "E6"), ("central", "runner", "local", "docker"),
            ("central", "merge", None, "above the central"), ("central", "merge", ["L3"], "above the central"),
            ("top", "max_level", None, "above the central"), ("top", "max_daily_cap", None, "above the central"),
            ("top", "max_daily_cap", "5", "max_daily_cap"), ("top", "max_lvl", "L3", "max_lvl")):
        refused(change(where, key, value), words)
    for ceiling in ("MEDIUM", "HIGH"):
        h = change("merge", "ceiling", ceiling)
        assert ask(h)[0] is True, "a ceiling above LOW counts as LOW"
        refused(h, "E7", risk_floor="medium")


def test_each_item_of_evidence_alone_says_no():
    h = ready()
    for item, change in (("E1", {"decision": "ESCALATE"}), ("E2", {"reviews": {}}), ("E3", {"gate": {}}),
                         ("E4", {"merge_gate": {"GATE": "FAIL", "COMMIT": TIP, "HOLDOUTS": "PASS"}}),
                         ("E5", {"bundle": {**facts_of(h)["bundle"], "digest": "0" * 64}}), ("E5", {"bundle": None}),
                         ("E7", {"risk_floor": "high"}), ("E8", {"always_stop": ["no"]}), ("E9", {"checks": []}),
                         ("E10", {"held": True}), ("E12", {"reviewers": ["code", "redteam", "ux"]})):
        refused(h, f"{item}: ", **change)
    (h.path / evidence.SIGNING_KEY).write_text("x", encoding="utf-8")
    refused(h, "E5: " + evidence.SIGNING_KEY)


def test_what_the_home_says_is_read_there_and_not_taken_from_the_caller():
    h = ready()
    h.central["runner"] = "local"
    h.config["holdouts"] = False
    (h.path / evidence.SIGNING_KEY).write_text("x", encoding="utf-8")
    _, reasons, _ = ask(h, **{k: green()[k] for k in ma.FROM_HOME})
    assert [r[:3] for r in reasons if r[0] == "E"] == ["E5:", "E6:", "E11"], reasons


def test_the_stop_file_stops_it():
    h = ready()
    (h.path / "work" / "demo" / "stop").write_text("", encoding="utf-8")
    refused(h, "stop file")


def test_a_log_or_config_that_cannot_be_read_says_no_and_is_named():
    for name in ("events.jsonl", "grading.jsonl", "allowance.jsonl", "operator-record.jsonl", "policy-revisions.jsonl",
                 "config.json", "central"):
        h = ready()
        path = {"operator-record.jsonl": h.path / "projects/demo/operator-record.jsonl", "central": h.path / "config.json",
                "policy-revisions.jsonl": h.path / name, "config.json": h.path / "projects/demo/config.json"
                }.get(name, h.folder / name)
        with path.open("a", encoding="utf-8") as f:
            f.write("{oops\n")
        may, reasons, seen = ma.merge_authority(h.path, "demo", facts_of(h), tla.ta.NOW, [])
        assert may is False and seen["effective"] == "L0", (name, seen)
        assert any(path.name in r for r in reasons), (name, reasons)


def test_a_grant_lowered_during_the_ci_wait_refuses_the_merge():
    h = ready()
    for r in h.revisions:  # as proc.record_policy writes them
        r["hash"] = proc.policy_hash(r["after"])
    h.write()
    before = facts_of(h, policy_id=proc.record_policy(h.path, "demo"))
    assert ma.merge_authority(h.path, "demo", before, tla.ta.NOW, [])[0] is True

    def ci_wait():
        h.config["merge"]["level"] = "L2"
        (h.path / "projects/demo/config.json").write_text(json.dumps(h.config), encoding="utf-8")

    ci_wait()
    may, reasons, seen = ma.merge_authority(h.path, "demo", before, tla.ta.NOW, [])
    now = proc.record_policy(h.path, "demo")
    assert may is False and seen["policy_id"] == now != before["policy_id"], seen
    assert seen["effective"] == "L2" and any("changed" in r for r in reasons), reasons
    again = ma.merge_authority(h.path, "demo", {**before, "policy_id": now}, tla.ta.NOW, [])
    assert again[0] is False and not any("changed" in r for r in again[1]) and "level is L2" in again[1][0], again


def test_a_config_that_changes_while_it_is_read_says_no():
    h, real = ready(), allowance.report
    before = facts_of(h)
    h.config["sensitive_paths"] = ["src/*"]
    after = facts_of(h)
    assert before["policy_id"] != after["policy_id"]

    def report(*args):
        got = real(*args)
        h.config["sensitive_paths"] = ["src/*"]
        (h.path / "projects/demo/config.json").write_text(json.dumps(h.config), encoding="utf-8")
        return got

    allowance.report = report
    try:
        for facts in (before, after):
            del h.config["sensitive_paths"]
            h.write()
            may, reasons, _ = ma.merge_authority(h.path, "demo", facts, tla.ta.NOW, [])
            assert may is False and any("changed" in r for r in reasons), reasons
    finally:
        allowance.report = real


def test_before_ci_the_answer_is_never_yes():
    h = ready()
    facts = {k: v for k, v in facts_of(h).items() if k not in ma.LATE}
    for given in (facts, facts_of(h)):
        may, reasons, seen = ma.merge_authority(h.path, "demo", given, tla.ta.NOW, [], early=True)
        assert may is None and reasons == [] and seen["unattended"] is False, (may, reasons, seen)
    assert ma.merge_authority(h.path, "demo", facts, tla.ta.NOW, [])[0] is False
    h.config["merge"]["level"] = "L2"
    assert ask(h, early=True)[0] is False


def test_nothing_it_is_given_makes_it_raise():
    h = ready()
    facts = facts_of(h)
    for project in ("other", "", "..", "../demo", "demo/", None, 3, ["demo"]):
        assert ma.merge_authority(h.path, project, facts, tla.ta.NOW, [])[0] is False, project
    for home in (h.path / "nowhere", None, 3, ""):
        assert ma.merge_authority(home, "demo", facts, tla.ta.NOW, [])[0] is False, home
    for given in (*ODD, {k: v for k, v in facts.items() if k != "policy_id"}):
        may, reasons, seen = ma.merge_authority(h.path, "demo", given, tla.ta.NOW, [])
        assert may is False and reasons and seen["unattended"] is False, given
    for now in (tla.ta.NOW.replace(tzinfo=None), "today", 0.5, tla.moment(1)):
        assert ma.merge_authority(h.path, "demo", facts, now, [])[0] is False, now
    log = tla.started()
    log.merge(900, 80)
    h = ready(log)
    for found in (o for o in ODD if o != []):
        assert ma.merge_authority(h.path, "demo", facts_of(h), tla.ta.NOW, found)[0] is False, found


def test_until_proc_knows_the_new_settings_the_answer_is_no():
    h = ready()
    held = {k: proc.PROFILE["merge"].pop(k) for k in NEW}
    try:
        refused(h, "merge.level: unknown setting")
    finally:
        proc.PROFILE["merge"].update(held)


# ---- Slice 9: who selects FullAuto -------------------------------------------


def full_auto(level="L3", top="L3", council="judge"):
    return {"merge": {"mode": "full_auto", "level": level}, "council": council}, {"merge": {"max_level": top}}


def test_full_auto_needs_the_grant_and_the_judge():
    assert ma.selected(*full_auto()) == ma.selected(*full_auto("L4", "L4")) == ("full_auto", None)
    for case, words in ((full_auto("L2"), "L3 or more"), (full_auto("L0"), "L3 or more"), (full_auto("L3", "L2"), "above"),
                        (full_auto("L3", None), "max_level"), (full_auto("l3"), "merge.level"),
                        *((full_auto(council=c), "judge") for c in (None, True, "Judge", "shadow", {"mode": "judge"}, ["judge"]))):
        mode, why = ma.selected(*case)
        assert mode == "supervised" and words in why, (case, mode, why)
    config, central = full_auto()
    del config["council"]
    assert ma.selected(config, central)[0] == "supervised"
    for central in ({}, None, {"merge": "L3"}):
        assert ma.selected(full_auto()[0], central)[0] == "supervised", central


def test_the_other_modes_are_as_written_and_an_odd_one_is_supervised():
    for mode in ("supervised", "unattended"):
        assert ma.selected({"merge": {"mode": mode}}, {}) == (mode, None)
    for config in ({}, {"merge": {}}, {"merge": None}, {"merge": "full_auto"}, {"mode": "full_auto"}, None, [], "full_auto"):
        assert ma.selected(config, {}) == ("supervised", None), config
    for odd in (*ODD, "FULL_AUTO", "full-auto", ["full_auto"]):
        mode, why = ma.selected({**full_auto()[0], "merge": {"mode": odd, "level": "L3"}}, full_auto()[1])
        assert mode == "supervised" and "merge.mode" in why, (odd, mode, why)


def test_full_auto_merges_exactly_when_unattended_would():
    held, proc.PROFILE["merge"]["mode"] = proc.PROFILE["merge"]["mode"], lambda value: None
    try:
        log = tla.started()
        log.merge(900, 90)
        today, clear = tla.moment(90, 2), tla.moment(91, 2)
        h = ready(log)
        h.config["council"] = "judge"  # in both, so that only the mode differs
        for want, now, change in ((True, clear, {}), (False, today, {}), (False, clear, {"decision": "ESCALATE"}),
                                  (False, clear, {"always_stop": ["the issue is labelled `human-merge`"]}),
                                  (False, clear, {"risk_floor": "medium"}), (False, clear, {"checks": []})):
            answers = []
            for mode in ("unattended", "full_auto"):
                h.config["merge"]["mode"] = mode
                may, reasons, seen = ask(h, now=now, **change)
                assert seen.pop("mode") == mode and seen.pop("policy_id") == policy_id(h), seen
                answers.append((may, reasons, seen))
            assert answers[0] == answers[1] and answers[0][0] is want, answers
        h.config["council"] = "shadow"
        assert refused(h, "judge", now=clear)["mode"] == "supervised"
    finally:
        proc.PROFILE["merge"]["mode"] = held


def test_no_verdict_of_a_judge_or_council_stands_in_for_the_approver():
    refused(ready(), "E1: ", decision="ESCALATE", judge="MERGE", council="MERGE", verdict="MERGE")


def test_a_label_selects_nothing():
    h = ready()
    labels = {"labels": ["full-auto"], "mode": "full_auto", "full_auto": True}
    assert ask(h, **labels)[2]["mode"] == "unattended"
    h.config["merge"]["mode"] = "supervised"
    assert refused(h, "supervised", **labels)["mode"] == "supervised"


def test_until_proc_accepts_full_auto_it_is_refused():
    h = ready()
    h.config["merge"]["mode"], h.config["council"] = "full_auto", "judge"
    assert refused(h, "full_auto is not built yet")["mode"] == "full_auto"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
