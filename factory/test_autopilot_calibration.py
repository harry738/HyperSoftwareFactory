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


def adds(*items):
    """The changes of a revision that adds items."""
    return {i["id"]: (None, i) for i in items}


def revision(rev, changes, proposal="2026-01-02"):
    """A row as `apply` and `undo` write it: only the items it changed, {item id: (its entry before, its entry after)},
    None where it was not there."""
    before, after = ({i: pair[n] for i, pair in changes.items()} for n in (0, 1))
    return {"rev": rev, "time": "2026-01-02T00:00:00Z", "before": before, "after": after, "proposal": proposal,
            "signals": {}, "policy_id": "c0.p0"}


def revised(conf, *revisions, now):
    """The ledger with these revisions, and roadmap.json with the items `now`."""
    put(conf / "roadmap.revisions.jsonl", *revisions)
    put(conf / "roadmap.json", roadmap_doc(*({**i, "stage": "next"} for i in now)))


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
        new = [item("RM-002", "ci"), item("RM-003", "ci"), item("RM-004", "review-followup"), item("RM-005", "failed-job")]
        by_hand = item("RM-006", "ci")  # a revision with no proposal adds nothing of the autopilot's
        revised(w.conf, revision(1, adds(*new)), revision(2, adds(by_hand), proposal=None),
                now=[item("RM-001"), *new, by_hand])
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


def test_an_add_that_is_gone_is_no_longer_the_autopilots():
    with world() as w:
        five, six, seven, eight = (item(f"RM-00{n}", "ci") for n in (5, 6, 7, 8))
        own = item("RM-005", value=1, confidence=0.1)  # the operator put an item of their own in its place
        first = revision(1, adds(five, six, seven))
        revised(w.conf, first, revision(2, adds(eight)), now=[item("RM-001"), own, seven, eight])
        ap = load()
        assert set(ap.added()) == {"RM-007", "RM-008"}
        assert set(ap.added(ever=True)) == {"RM-005", "RM-006", "RM-007", "RM-008"}
        doc = roadmap_doc(item("RM-001"), own, item("RM-009", "ci", confidence=0.7))  # the operator reuses the id
        got, refused = ap.below_operator(doc, {"RM-005", "RM-009"}, {*ap.added(), "RM-009"}, {"RM-009"})
        assert refused == ["RM-009"] or got["items"][-1]["confidence"] < 0.1, (got, refused)
        w.merged(1, item="RM-005")  # what the operator's item of that id did is no credit to the source
        w.merged(2, item="RM-006", verdict="reverted")  # but an add that is gone does not take its failure along
        w.merged(3, item="RM-007")
        w.step()
        assert calibration(w)["ci"] == {"ok": 1, "failures": 1, "factor": 0.5}, calibration(w)


def test_a_later_revision_can_end_an_add_but_not_a_change_to_it():
    five, own = item("RM-005", "ci"), item("RM-005")
    closed = {**five, "closed": {"as": "superseded", "reason": "undone: revision 1"}}  # what `undo` makes of an add
    with factory_home() as conf:
        for changes, proposal, there in (
                ({"RM-005": (five, {**five, "effort": 5})}, "2026-01-03", True), ({"RM-005": (five, closed)}, None, True),
                ({"RM-005": (five, None)}, None, False),  # though an item of that id and source is there now
                (adds(five), None, False),  # it had gone in between, and no proposal put it back
                (adds(five), "2026-01-03", True), ({"RM-005": (own, five)}, "2026-01-03", False),
                ({"RM-005": (five, own)}, "2026-01-03", False), ({"RM-001": (item("RM-001"), None)}, None, True)):
            revised(conf, revision(1, adds(five)), revision(2, changes, proposal), now=[five])
            ap = load()
            assert set(ap.added()) == ({"RM-005"} if there else set()), (changes, proposal)
            assert set(ap.added(ever=True)) == {"RM-005"}, (changes, proposal)


def test_a_roadmap_that_does_not_say_gives_no_credit_and_keeps_the_failures():
    good, bad = item("RM-005", "ci"), item("RM-006", "ci")
    table = [{"item": "RM-005", "outcome": "ok: clean"}, {"item": "RM-006", "outcome": "failure: reverted"}]
    with factory_home() as conf:
        revised(conf, revision(1, adds(good, bad)), now=[good, bad])
        path, ap = conf / "roadmap.json", load()
        assert ap.calibrate(table)["ci"] == {"ok": 1, "failures": 1, "factor": 0.5}
        whole = json.loads(path.read_text(encoding="utf-8"))
        five = whole["items"][0]
        for text in (None, "{", "[]", "[" * 200 + "]" * 200, json.dumps({**whole, "items": [five, five]}),
                     json.dumps({**whole, "items": [five, 1]}),
                     json.dumps({**whole, "items": [{**five, "source": "operator"}]})):
            path.unlink(missing_ok=True)
            if text is not None:
                path.write_text(text, encoding="utf-8")
            assert ap.added() == {} and ap.calibrate(table)["ci"] == {"ok": 0, "failures": 1, "factor": 0.5}, text


def test_revisions_that_cannot_be_read_refuse_at_the_gate():
    five, whole = item("RM-005", "ci"), roadmap_doc(item("RM-005", "ci"))
    row = revision(1, adds(five))
    for text in ("{", json.dumps({"rev": 1, "proposal": "x"}), json.dumps({**row, "before": roadmap_doc(), "after": whole}),
                 *(json.dumps({**row, **part}) for part in (
                     {"before": {}}, {"before": None}, {"after": {}}, {"after": []}, {"after": {"RM-005": 1}},
                     {"after": {"RM-005": item("RM-006", "ci")}}, {"after": {"RM-005": {**five, "source": "unheard of"}}},
                     {"before": {"RM-005": {**five, "source": ["ci"]}}}))):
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
