"""RM-025 slice 4: the roadmap autopilot's apply step, the only writer of roadmap.json among its steps, and the ledger of
revisions it keeps in roadmap.revisions.jsonl.

Run from the repo root: python factory/test_autopilot_apply.py
Uses the temp project of test_autopilot_collect.py: no model, no network, no GitHub.
"""

import hashlib
import json
import shutil
from datetime import timedelta

import test_autopilot_collect as base
from test_autopilot_collect import CONF, DRY, NOW, ON, STATE, WORK, ap, lines, refused, write
from test_autopilot_propose import (ADDED, DAY, LEDGER, OPERATORS, S1, S3, add, item, proposal, propose, review, rewrite,
                                    start, supersede)

FILE = CONF / "roadmap.json"
EVEN = {"review-followup": 1.0, "failed-job": 1.0, "ci": 1.0, "operator": 1.0}  # calibration that lowers nothing


def files():
    return FILE.read_bytes(), LEDGER.read_bytes()


def items():
    return {i["id"]: i for i in json.loads(FILE.read_text(encoding="utf-8"))["items"]}


def pending(adds=(), rewrites=(), supersedes=(), text=None, **top):
    """An untouched project whose proposal of today has passed its review, every entry of it unless text says otherwise."""
    start(**top)
    count = propose(proposal(adds, rewrites, supersedes))["entries"]
    review(text or "".join(f"E-{n} PASS: {S1}\n" for n in range(1, count + 1)))


def apply(settings=ON, now=NOW, factors=None):
    return ap.apply(settings, "c.p", factors, now=now)


def status(**changes):
    path = CONF / "roadmap.status.json"
    write(path, {**json.loads(path.read_text(encoding="utf-8")), **changes})


def edit(name, **changes):
    """The operator's edit of one item, in roadmap.json."""
    doc = json.loads(FILE.read_text(encoding="utf-8"))
    write(FILE, {**doc, "items": [{**i, **changes} if i["id"] == name else i for i in doc["items"]]})


# Slice 4, AC-1: only reviewed entries apply, and no item that is not the autopilot's to change.

def test_only_entries_that_passed_the_review_apply():
    pending([add(title="One"), add(title="Two"), add(title="Three")], text=f"E-1 FAIL: {S1}\nE-2 PASS: {S1}\n")
    row = apply()
    assert (row["step"], row["outcome"], row["rev"], row["changed"]) == ("apply", "ok", 2, ["RM-010"]), row
    assert items()["RM-010"]["title"] == "Two" and len(items()) == 10
    start()
    propose(proposal([add()]))  # proposed, not reviewed
    before = files()
    assert apply()["outcome"] == "skipped" and files() == before


def test_every_item_the_proposal_does_not_name_stays_as_it_was():
    pending([add()], [rewrite()])
    before = items()
    apply()
    after = items()
    assert list(after) == [*before, "RM-010"]
    assert {n for n in before if after[n] != before[n]} == {"RM-005"}
    assert after["RM-005"] == {**before["RM-005"], "effort": 5}


def test_an_item_the_operator_took_since_the_review_is_left_alone():
    for changes, says in (({"pinned": True}, "pinned"), ({"never_queue": True}, "never_queue"),
                          ({"closed": {"as": "done"}}, "closed"), ({"notes": "mine"}, "the operator has edited")):
        for kinds in ({"rewrites": [rewrite()]}, {"supersedes": [supersede()]}):
            pending(**kinds)
            edit("RM-005", **changes)
            before = files()
            row = apply()
            assert row["outcome"] == "skipped" and says in row["dropped"]["E-1"], row
            assert files() == before


# Slice 4, AC-2: the item's exact fields, and the citations in the ledger.

def test_a_new_item_has_exactly_the_designs_fields():
    pending([add(signals=[S1]), add(title="Another", stage="P2", signals=[S3], depends_on=[])])
    apply()
    assert items()["RM-010"] == {
        "id": "RM-010", "title": "Cache the export", "value": 3, "confidence": 0.3, "effort": 3, "depends_on": ["RM-002"],
        "source": "review-followup", "blocker": False, "pinned": False, "never_queue": False, "closed": None,
        "evidence": [], "notes": f"autopilot: rev 2, signals {S1}, proposal {DAY}"}
    assert (items()["RM-011"]["stage"], items()["RM-011"]["source"]) == ("P2", "ci")


def test_the_revision_holds_the_citations_and_both_sides():
    pending([add()], [rewrite()], [supersede("RM-009")], items=[*OPERATORS, *ADDED])
    old, before = FILE.read_bytes(), items()
    apply()
    first, row = lines(LEDGER)
    assert first["rev"] == 1
    assert list(row) == ["rev", "time", "before", "after", "proposal", "signals", "why", "policy_id", "hsf", "sha256"]
    changed = ["RM-010", "RM-005", "RM-009"]
    assert (row["rev"], row["time"], row["proposal"], row["policy_id"]) == (2, "2026-12-06T02:10:00Z", DAY, "c.p")
    assert row["before"] == {"RM-010": None, "RM-005": before["RM-005"], "RM-009": before["RM-009"]}
    assert row["after"] == {n: items()[n] for n in changed}
    assert row["signals"] == {"E-1": [S1], "E-2": [S1], "E-3": [S1]}
    assert row["why"] == {"E-1": "The export is slow.", "E-2": "It is harder than it looked.", "E-3": "RM-002 covers it."}
    assert row["sha256"] == {"before": hashlib.sha256(old).hexdigest(), "after": hashlib.sha256(FILE.read_bytes()).hexdigest()}
    assert items()["RM-009"] == {**before["RM-009"], "closed": {"as": "superseded", "reason": "RM-002 covers it."}}


def test_new_ids_follow_the_files_own_scheme():
    def next_id(names, **more):
        pending([add(depends_on=[])], items=[item(n, stage="P1") for n in names])
        status(**more)
        return apply()["changed"][0]
    assert next_id(["A-7", "A-9"]) == "A-10"
    assert next_id(["R1.08", "R1.09"]) == "R1.10"
    assert next_id(["RM-998", "RM-999"]) == "RM-1000"
    # an id a sync still remembers, and one an open issue already cites, are taken
    assert next_id(["RM-001"], missing=["RM-002"],
                   unmapped=[{"number": 1, "state": "OPEN", "title": "Plan it (RM-003, slice 1)"}]) == "RM-004"
    pending([add(depends_on=[])], items=[item("RM-001")])
    write(LEDGER, json.dumps({"rev": 1, "time": "2026-12-01T00:00:00Z", "before": {"RM-007": None},
                              "after": {"RM-007": item("RM-007")}, "proposal": "2026-12-01", "signals": {},
                              "policy_id": "p.q"}) + "\n")
    assert apply()["changed"] == ["RM-008"]  # RM-007 was the autopilot's once and is gone from the file
    for names in (["RM-001", "X-002"], ["RM-001", "RM-2a"], []):
        start()
        write(FILE, {**json.loads(FILE.read_text(encoding="utf-8")), "items": [item(n) for n in names]})
        write(LEDGER, "")
        propose(proposal([add(depends_on=[])]))
        review(f"E-1 PASS: {S1}\n")
        before = files()
        refused(apply, "no single id scheme")
        assert files() == before


# Slice 4, AC-3: what is written passes factory/bin/roadmap's check, or nothing is.

def test_a_result_that_is_not_valid_writes_nothing():
    # each rewrite is fine alone; together they are a cycle
    pending(rewrites=[rewrite("RM-005", depends_on=["RM-001", "RM-009"]), rewrite("RM-009", depends_on=["RM-005"])],
            items=[*OPERATORS, *ADDED])
    before = files()
    refused(apply, "cycle")
    refused(lambda: apply(DRY), "cycle")
    assert files() == before
    for text in ("{", "{}", "[]", FILE.read_text(encoding="utf-8").replace('"version": 1', '"version": 2')):
        write(FILE, text)
        refused(apply, "roadmap.json")
    assert LEDGER.read_bytes() == before[1]


def test_what_is_written_passes_the_check_and_keeps_the_rest_of_the_file():
    pending([add()], items=[item("RM-001", notes="caf\u00e9 \u2013 a|b"), item("RM-002")])
    apply()
    data = FILE.read_bytes()
    assert ap.script("roadmap").check(json.loads(data)) == []
    assert "caf\u00e9 \u2013 a|b".encode() in data and b"\r" not in data and data.endswith(b"}\n")
    assert not FILE.with_name("roadmap.json.tmp").exists()


# Slice 4, AC-4: an edit by the operator during the step wins.

def test_an_edit_between_the_read_and_the_write_refuses():
    pending([add()])
    whole, before = ap.read_roadmap, LEDGER.read_bytes()

    def read_then_edited(where):
        got = whole(where)
        edit("RM-001", notes="typed just now")
        return got
    ap.read_roadmap = read_then_edited
    try:
        refused(apply, "changed")
    finally:
        ap.read_roadmap = whole
    assert items()["RM-001"]["notes"] == "typed just now" and len(items()) == 9 and LEDGER.read_bytes() == before
    assert not FILE.with_name("roadmap.json.tmp").exists()
    assert apply()["changed"] == ["RM-010"] and items()["RM-001"]["notes"] == "typed just now"  # the next run


def test_a_write_that_fails_leaves_no_revision():
    pending([add()])
    before, replace = files(), ap.os.replace

    def held(*_):
        raise PermissionError("in use")
    ap.os.replace = held
    try:
        refused(apply, "PermissionError")
    finally:
        ap.os.replace = replace
    assert files() == before and not FILE.with_name("roadmap.json.tmp").exists()
    assert apply()["outcome"] == "ok"


# Slice 4, AC-5: the daily cap holds in this step too.

def test_the_daily_cap_holds_when_it_applies():
    three = [add(title=f"Thing {n}") for n in range(3)]
    for cap, day, count in ((2, "2026-12-01", 2), (7, DAY, 2), (5, DAY, 0), (0, "2026-12-01", 0)):  # rev 1 added five
        pending(three)
        write(LEDGER, json.dumps({**lines(LEDGER)[0], "time": f"{day}T00:00:00Z"}) + "\n")
        row = apply({**ON, "max_new_items_per_day": cap})
        assert len(row.get("changed", [])) == count, (cap, day, row)
        assert all("max_new_items_per_day" in why for why in row["dropped"].values()) and len(row["dropped"]) == 3 - count


# Calibration and the operator's items (4.7).

def test_every_confidence_it_writes_is_calibrated():
    for factors, new, changed in ((None, 0.3, 0.1), ({}, 0.3, 0.1), ({"review-followup": 0.8, "ci": 0.75}, 0.48, 0.15),
                                  (EVEN, 0.6, 0.2)):
        pending([add()], [rewrite(confidence=0.2)])
        apply(factors=factors)
        got = items()["RM-010"]["confidence"], items()["RM-005"]["confidence"]
        assert all(abs(a - b) < 1e-9 for a, b in zip(got, (new, changed))), (factors, got)
    pending([add(confidence=0.7)])
    apply(factors=EVEN)
    assert items()["RM-010"]["confidence"] == 0.7  # the most there is
    for bad in (1.01, 0.49, 0, -1, True, "1", None, float("nan")):
        pending([add()])
        before = files()
        refused(lambda: apply(factors={"ci": bad}), "calibration")
        assert files() == before


def test_a_new_item_never_ranks_above_the_operators():
    rank, score = ap.script("roadmap").rank_key, ap.script("roadmap").score

    def written(operators, scoring=None, **changes):
        top = {"scoring": {"value": 1, "confidence": 1, "effort": 1, **(scoring or {})}}
        pending([add(stage="P2", depends_on=[], **changes)], items=operators, **top)
        row, doc = apply(factors=EVEN), json.loads(FILE.read_text(encoding="utf-8"))
        return row, doc, {i["id"]: i for i in doc["items"]}
    low, strong = item("RM-002", value=2, confidence=0.6), {"value": 5, "confidence": 0.7, "effort": 1}
    row, doc, now = written([item("RM-001"), low], **strong)
    new = now["RM-003"]
    assert rank(low, doc) < rank(new, doc) and 0.05 <= new["confidence"] < 0.7, new
    assert score({**new, "confidence": new["confidence"] + 0.01}, doc["scoring"]) >= score(low, doc["scoring"])  # no lower
    # the same score as the operator's, where less effort would win the tie
    row, doc, now = written([item("RM-001", value=2, confidence=0.6, effort=2)], value=1, confidence=0.6, effort=1)
    assert rank(now["RM-001"], doc) < rank(now["RM-002"], doc)
    # it cannot go low enough: refused
    for operators, scoring in (([item("RM-001", value=1, confidence=0.1, effort=13)], None),
                               ([item("RM-001", confidence=0)], None), ([item("RM-001", value=1)], {"confidence": 0})):
        row, doc, now = written(operators, scoring, **strong)
        assert row["outcome"] == "skipped" and "RM-001" in row["dropped"]["E-1"] and len(now) == 1, row
    # an operator item that is pinned, closed, not ready or of another stage sets no ceiling
    weak = {"value": 1, "confidence": 0.1, "effort": 13}
    row, doc, now = written([item("RM-001", pinned=True, **weak), item("RM-002", closed={"as": "done"}, **weak),
                             item("RM-003", never_queue=True, **weak), item("RM-004", stage="P1", **weak)], **strong)
    assert now["RM-005"]["confidence"] == 0.7


def test_a_rewritten_item_stays_below_an_operators_item_added_since():
    pending(rewrites=[rewrite(why="Later.", effort=5)])  # RM-005: 4 x 0.3 / 5 = 0.24
    doc = json.loads(FILE.read_text(encoding="utf-8"))
    write(FILE, {**doc, "items": [*doc["items"], item("RM-020", value=1, confidence=0.6, effort=3)]})  # 0.2, no sync yet
    apply(factors=EVEN)
    assert items()["RM-005"]["confidence"] == 0.24 and items()["RM-005"]["effort"] == 5, items()["RM-005"]


# When it writes at all.

def test_dry_run_says_what_it_would_change_and_changes_nothing():
    pending([add(), add(title="Beta")], [rewrite()], text=f"E-1 PASS: {S1}\nE-2 FAIL: {S1}\nE-3 PASS: {S1}\n")
    before = files()
    row = apply(DRY)
    assert row["outcome"] == "ok" and files() == before
    assert list(row["would"]) == ["RM-010", "RM-005"] and row["would"]["RM-010"]["title"] == "Cache the export"
    assert row["would"]["RM-005"]["effort"] == 5
    assert apply()["changed"] == ["RM-010", "RM-005"] and items()["RM-010"] == row["would"]["RM-010"]


def test_a_proposal_applies_once():
    pending([add()], [rewrite(confidence=0.2)])
    assert apply()["outcome"] == "ok"
    before = files()
    for later in (NOW, NOW + timedelta(hours=5), NOW + timedelta(days=1)):
        assert apply(now=later)["outcome"] == "skipped" and files() == before
    # what the cap left out is not added a day later behind the operator's back; its signal can be proposed again
    pending([add(), add(title="Other", signals=[S3])])
    assert apply({**ON, "max_new_items_per_day": 1})["changed"] == ["RM-010"]
    assert apply(now=NOW + timedelta(days=1))["outcome"] == "skipped" and len(items()) == 10
    pending([add()])
    assert apply(now=NOW + timedelta(days=2))["outcome"] == "skipped"  # too old


def test_a_signal_gets_one_change_even_from_two_proposals():
    pending([add()])
    tomorrow = NOW + timedelta(days=1)
    propose(proposal([add(title="The same thing, said otherwise"), add(title="Other", signals=[S3])]), now=tomorrow)
    assert apply(now=tomorrow)["changed"] == ["RM-010"]  # today's is not reviewed yet, so yesterday's goes first
    review(f"E-1 PASS: {S1}\nE-2 PASS: {S3}\n", now=tomorrow)
    row = apply(now=tomorrow)
    assert row["changed"] == ["RM-011"] and "signals" in row["dropped"]["E-1"], row


def test_a_stop_during_the_run_refuses():
    for path, text in ((STATE / "stopped.json", "{}"), (WORK / "stop", "")):
        pending([add()])
        write(path, text)
        before = files()
        refused(apply, "stop")
        assert files() == before
    for settings in ({}, {"mode": "off"}, {"mode": "On"}):
        pending([add()])
        refused(lambda: apply(settings), "mode")


def test_a_ledger_or_status_file_with_a_hole_refuses():
    pending([add()])
    row, good = lines(LEDGER)[0], CONF / "roadmap.status.json"
    for path, text in ((LEDGER, "{\n"), (LEDGER, json.dumps(row)), (LEDGER, json.dumps({**row, "rev": 2}) + "\n"),
                       (LEDGER, (json.dumps(row) + "\n") * 2), (LEDGER, json.dumps({**row, "after": {}}) + "\n"),
                       (good, "{"), (good, "[]"), (good, '{"items": [{"id": "RM-001"}]}')):
        old = path.read_bytes()
        write(path, text)
        before = files()
        refused(apply, path.name)
        assert files() == before
        path.write_bytes(old)
    assert apply()["outcome"] == "ok"


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print("ok", name)
    finally:
        shutil.rmtree(base.TMP, ignore_errors=True)
