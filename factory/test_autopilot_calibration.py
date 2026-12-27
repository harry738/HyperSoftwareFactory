"""The roadmap autopilot's calibration (RM-026, slice 3; reference/design/rm024-autopilot.md 4.7): how much a source's
past work counts, the cap on every confidence it writes, and that its items stay below the operator's.

Run from anywhere: python factory/test_autopilot_calibration.py
Needs Python only: `gh` is a stand-in, so there is no network, no GitHub access and no model call.
"""

import json
import random

from test_autopilot import factory_home, load, put
from test_autopilot_outcomes import world

WEIGHTS = {"value": 1, "confidence": 1, "effort": 1}


def item(id, source="operator", value=3, confidence=0.5, effort=3, stage=None, pinned=False, blocker=False):
    return {"id": id, "title": id, "value": value, "confidence": confidence, "effort": effort, "depends_on": [],
            "stage": stage, "source": source, "blocker": blocker, "pinned": pinned, "never_queue": False, "closed": None,
            "evidence": [], "notes": ""}


def roadmap_doc(*items, stages=("now", "next", "later"), current="next", scoring=WEIGHTS):
    return {"version": 1, "stages": list(stages), "current_stage": current, "scoring": scoring, "items": list(items)}


def revision(rev, before, after, proposal="2026-01-02"):
    return {"rev": rev, "time": "2026-01-02T00:00:00Z", "before": before, "after": after, "proposal": proposal,
            "signals": {}, "policy_id": "c0.p0"}


def calibration(w):
    return json.loads((w.conf / "autopilot" / "calibration.json").read_text(encoding="utf-8"))["sources"]


def test_the_factor_follows_the_formula_between_a_half_and_one():
    with factory_home():
        ap = load()
        for ok, failures, want in ((0, 0, 0.5), (1, 0, 2 / 3), (3, 1, 4 / 6), (8, 0, 0.9), (98, 0, 0.99), (0, 5, 0.5),
                                   (2, 2, 0.5), (1, 3, 0.5)):
            assert abs(ap.factor(ok, failures) - want) < 1e-12, (ok, failures)
        assert all(0.5 <= ap.factor(a, b) <= 1 for a in range(40) for b in range(40))


def test_the_step_counts_the_items_it_added_by_source():
    with world() as w:
        old = roadmap_doc(item("RM-001"))
        new = roadmap_doc(*old["items"], item("RM-002", "ci"), item("RM-003", "ci"), item("RM-004", "review-followup"),
                          item("RM-005", "failed-job"))
        undone = roadmap_doc(*new["items"], item("RM-006", "ci"))  # the operator's own edit, not a proposal
        put(w.conf / "roadmap.revisions.jsonl", revision(1, old, new), revision(2, new, undone, proposal=None))
        w.merged(1, item="RM-002")
        w.merged(2, item="RM-002")
        w.merged(3, item="RM-003", verdict="reverted")
        w.merged(4, item="RM-003")  # one failed slice makes the item a failure
        w.merged(5, item="RM-001")  # the operator's item says nothing of a source
        w.merged(6, item="RM-006")
        w.merged(7, item="RM-004", days=2)  # pending
        w.step()
        got = calibration(w)
        assert got["ci"] == {"ok": 1, "failures": 1, "factor": 0.5}, got
        assert got["review-followup"] == {"ok": 0, "failures": 0, "factor": 0.5} and got["operator"]["ok"] == 0, got
        w.merged(8, item="RM-004")
        w.queued = [q for q in w.queued if q["issue"] != 7]
        w.step()
        assert calibration(w)["review-followup"] == {"ok": 1, "failures": 0, "factor": 2 / 3}, calibration(w)


def test_an_add_that_was_undone_is_no_longer_the_autopilots():
    with world() as w:
        old, own = roadmap_doc(item("RM-001")), roadmap_doc(item("RM-001"), item("RM-005", value=1, confidence=0.1))
        new = roadmap_doc(*old["items"], item("RM-005", "ci"), item("RM-006", "ci"), item("RM-007", "ci"))
        undone = roadmap_doc(*old["items"], item("RM-007", "ci"))
        edited = roadmap_doc(*own["items"], item("RM-007", "ci"))  # the operator put an item of their own in its place
        put(w.conf / "roadmap.revisions.jsonl", revision(1, old, new),
            revision(2, edited, roadmap_doc(*edited["items"], item("RM-008", "ci"))))
        assert set(load().added()) == {"RM-007", "RM-008"}
        put(w.conf / "roadmap.revisions.jsonl", revision(1, old, new), revision(2, new, undone, proposal=None))
        ap = load()
        assert set(ap.added()) == {"RM-007"}
        doc = roadmap_doc(*own["items"], item("RM-009", "ci", confidence=0.7))  # the operator reuses the id
        got, refused = ap.below_operator(doc, {"RM-005", "RM-009"}, {*ap.added(), "RM-009"}, {"RM-009"})
        assert refused == ["RM-009"] or got["items"][-1]["confidence"] < 0.1, (got, refused)
        w.merged(1, item="RM-005")  # what the operator's item of that id did is no credit to the source
        w.merged(2, item="RM-006", verdict="reverted")  # but undoing an add does not make its failure go away
        w.merged(3, item="RM-007")
        w.step()
        assert calibration(w)["ci"] == {"ok": 1, "failures": 1, "factor": 0.5}, calibration(w)


def test_revisions_that_cannot_be_read_refuse_at_the_gate():
    for text in ("{", json.dumps({"rev": 1, "proposal": "x"}), json.dumps(revision(1, {"items": []}, {"items": [1]})),
                 json.dumps(revision(1, {"items": []}, {"items": [{"id": "RM-1", "source": "unheard of"}]}))):
        with world() as w:
            (w.conf / "roadmap.revisions.jsonl").write_text(text + "\n", encoding="utf-8")
            assert "refused: state" in w.step(), text


def test_every_written_confidence_is_scaled_capped_and_never_raised():
    with factory_home():
        ap = load()
        factors = {"ci": {"ok": 0, "failures": 0, "factor": 0.5}, "operator": {"ok": 98, "failures": 0, "factor": 0.99}}
        assert ap.written_confidence("ci", 0.6, factors) == 0.3
        assert ap.written_confidence("operator", 1, factors) == 0.7, "the cap, whatever the factor"
        assert ap.written_confidence("external", 0.6, factors) == 0.3, "a source with no record starts at a half"
        assert ap.written_confidence("operator", 0.6, factors, current=0.2) == 0.2, "a rewrite never raises it"
        assert ap.written_confidence("operator", 0.1, factors, current=0.2) == 0.099
        rand = random.Random(1)
        for _ in range(2000):
            source, proposed, current = rand.choice(["ci", "operator", "import"]), rand.random(), rand.random()
            for kept in (None, current):
                got = ap.written_confidence(source, proposed, factors, kept)
                top = min(0.7, proposed * factors.get(source, {"factor": 0.5})["factor"], *([kept] if kept else []))
                assert top - 0.0002 < got <= top + 1e-9, (source, proposed, kept, got)


def test_a_confidence_that_is_none_is_refused_and_never_made_one():
    with factory_home():
        ap = load()
        nan, inf = float("nan"), float("inf")
        for proposed, current in ((nan, None), (inf, None), (-0.3, None), (0, None), (1.01, None), (True, None), ("0.5", None),
                                  (None, None), (0.5, nan), (0.5, -1), (0.5, True)):
            try:
                got = ap.written_confidence("ci", proposed, {}, current)
            except ValueError:
                continue
            raise AssertionError((proposed, current, got))
        for bad in (nan, inf, -0.3, True, None, "0.5"):  # with no operator item in its group too
            for ready in ({"RM-001"}, set()):
                doc = roadmap_doc(item("RM-001"), item("RM-010", "ci", confidence=bad))
                assert ap.below_operator(doc, ready, {"RM-010"}, {"RM-010"})[1] == ["RM-010"], (bad, ready)


def test_an_added_item_is_lowered_below_the_operators_lowest_ready_one():
    with factory_home():
        ap = load()
        doc = roadmap_doc(item("RM-001", value=5, confidence=0.9), item("RM-002", value=2, confidence=0.3),  # 0.2
                          item("RM-003", value=1, confidence=0.1),  # lower still, but not ready
                          item("RM-004", value=1, confidence=0.1, pinned=True), item("RM-010", "ci", value=5, confidence=0.6),
                          item("RM-011", "ci", value=1, confidence=0.5), item("RM-012", "ci", value=5, confidence=0.7))
        ready, mine = {"RM-001", "RM-002", "RM-004"}, {"RM-010", "RM-011", "RM-012"}
        got, refused = ap.below_operator(doc, ready, mine, {"RM-010", "RM-011"})
        now = {i["id"]: i for i in got["items"]}
        assert refused == [] and 0.1190 < now["RM-010"]["confidence"] < 0.12, now["RM-010"]
        assert ap.roadmap.score(now["RM-010"], WEIGHTS) < ap.roadmap.score(now["RM-002"], WEIGHTS), "below, not level"
        assert now["RM-011"]["confidence"] == 0.5, "already below"
        was = {i["id"]: i for i in doc["items"]}
        assert was["RM-010"]["confidence"] == 0.6, "the roadmap it was given is not changed"
        assert all(now[i] == was[i] for i in was if i != "RM-010"), "an item outside this change is never touched"


def test_only_its_own_stage_group_counts():
    with factory_home():
        ap = load()
        doc = roadmap_doc(item("RM-001", value=1, confidence=0.3, stage="later"),
                          item("RM-002", value=5, confidence=0.9, stage="now"),
                          item("RM-010", "ci", value=5, confidence=0.6, stage="next"),
                          item("RM-011", "ci", value=5, confidence=0.6, stage="later"),
                          item("RM-012", "ci", value=5, confidence=0.6))  # no stage: a group of its own, last
        got, refused = ap.below_operator(doc, {"RM-001", "RM-002"}, {"RM-010", "RM-011", "RM-012"},
                                         {"RM-010", "RM-011", "RM-012"})
        now = {i["id"]: i["confidence"] for i in got["items"]}
        # the current stage and earlier ones are one group, so RM-010 is measured against RM-002 only
        assert now["RM-010"] == 0.6 and now["RM-011"] < 0.06 and now["RM-012"] == 0.6 and refused == [], (now, refused)


def test_a_confidence_is_lowered_to_a_twentieth_and_no_further():
    with factory_home():
        ap = load()
        for operators, kept in ((0.2503, 0.05), (0.25, None)):  # five times 0.05 is 0.25, which is level with it and not below
            doc = roadmap_doc(item("RM-001", value=1, confidence=operators, effort=1), item("RM-010", "ci", value=5, effort=1))
            got, refused = ap.below_operator(doc, {"RM-001"}, {"RM-010"}, {"RM-010"})
            assert refused == ([] if kept else ["RM-010"]) and (not kept or got["items"][1]["confidence"] == kept), (got, refused)


def test_an_entry_that_cannot_stay_below_is_refused():
    with factory_home():
        ap = load()
        low = item("RM-001", value=1, confidence=0.1, effort=13)
        got, refused = ap.below_operator(roadmap_doc(low, item("RM-010", "ci", value=5, effort=1)), {"RM-001"}, {"RM-010"},
                                         {"RM-010"})
        assert refused == ["RM-010"], got
        flat = {**WEIGHTS, "confidence": 0}  # confidence does not count, so lowering it cannot help
        got, refused = ap.below_operator(roadmap_doc(item("RM-001"), item("RM-010", "ci", value=5), scoring=flat),
                                         {"RM-001"}, {"RM-010"}, {"RM-010"})
        assert refused == ["RM-010"], got
        pinned = item("RM-010", "ci", value=5, effort=1, pinned=True)  # the operator pinned it: that is the operator's rank
        assert ap.below_operator(roadmap_doc(low, pinned), {"RM-001"}, {"RM-010"}, {"RM-010"}) == (
            roadmap_doc(low, pinned), [])


def test_no_mix_of_items_ranks_an_added_one_above_an_operators():
    rand = random.Random(7)
    with factory_home():
        ap = load()
        for _ in range(150):
            weights = {k: rand.choice([0.5, 1, 2]) for k in WEIGHTS}
            made = [item(f"RM-{n:03}", "operator" if n < 6 else "ci", rand.randint(1, 5), rand.randint(5, 70) / 100,
                         rand.choice([1, 2, 3, 5, 8, 13]), rand.choice([None, "now", "next", "later"]), rand.random() < 0.1)
                    for n in range(12)]
            mine = {i["id"] for i in made if i["source"] == "ci"}
            ready = {i["id"] for i in made if rand.random() < 0.7}
            got, refused = ap.below_operator(roadmap_doc(*made, scoring=weights), ready, mine, mine)
            left = [i for i in got["items"] if i["id"] not in refused and not i["pinned"]]
            for a in (i for i in left if i["id"] in mine):
                for o in (i for i in left if i["id"] not in mine and i["id"] in ready):
                    ka, ko = ap.roadmap.rank_key(a, got), ap.roadmap.rank_key(o, got)
                    assert ka[2] != ko[2] or ka > ko, (a, o)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
