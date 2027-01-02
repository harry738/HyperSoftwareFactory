"""RM-025 slice 4: the roadmap autopilot's apply step, the only writer of roadmap.json among its steps, and the ledger of
revisions it keeps in roadmap.revisions.jsonl.

Run from the repo root: python factory/test_autopilot_apply.py
Uses the temp project of test_autopilot_collect.py: no model, no network, no GitHub.
"""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import test_autopilot_collect as base
from test_autopilot_collect import CONF, DRY, NOW, ON, STATE, TMP, WORK, ap, lines, refused, write
from test_autopilot_propose import (ADDED, DAY, FOUND, LEDGER, OPERATORS, S1, S3, Stage, add, item, proposal, propose,
                                    review, rewrite, start, supersede)

FILE = CONF / "roadmap.json"
SCRATCH = CONF / "roadmap.json.tmp"
EVEN = {"review-followup": 1.0, "failed-job": 1.0, "ci": 1.0, "operator": 1.0}  # calibration that lowers nothing
TOMORROW = NOW + timedelta(days=1)
SYNC_GH = TMP / "sync_gh.py"  # what `roadmap sync` calls: the issues in sync_gh.json, and no PR
SYNC_GH.write_text('''
import json, sys
from pathlib import Path
print(Path(__file__).with_suffix(".json").read_text(encoding="utf-8") if sys.argv[1] == "issue" else "[]")
''', encoding="utf-8", newline="\n")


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


def sync(*titles):
    """The status file the real `roadmap sync` writes when these are the titles of the open issues."""
    write(SYNC_GH.with_suffix(".json"), [{"number": n, "title": t, "state": "OPEN"} for n, t in enumerate(titles, 1)])
    env = {**os.environ, "FACTORY_GH": f'"{Path(sys.executable).as_posix()}" "{SYNC_GH.as_posix()}"'}
    res = subprocess.run([sys.executable, str(base.BIN / "roadmap"), "sync"], env=env, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads((CONF / "roadmap.status.json").read_text(encoding="utf-8"))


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


def test_a_superseded_item_keeps_the_whole_reason():
    for reason in ("Reason:\nRM-002 covers it.\u200b", "\u200b\nReason: RM-002 covers it."):
        pending(supersedes=[supersede(reason=reason)])
        assert sync()["mismatch_counts"]["total"] == 0
        apply()
        assert items()["RM-005"]["closed"] == {"as": "superseded", "reason": "Reason: RM-002 covers it."}
        assert sync()["mismatch_counts"]["total"] == 0


def test_new_ids_follow_the_files_own_scheme():
    def next_id(names, **more):
        pending([add(depends_on=[])], items=[item(n, stage="P1") for n in names])
        status(**more)
        return apply()["changed"][0]
    assert next_id(["A-7", "A-9"]) == "A-10"
    assert next_id(["R1.08", "R1.09"]) == "R1.10"
    assert next_id(["RM-998", "RM-999"]) == "RM-1000"
    # an id a sync still remembers, and one an open issue already cites, are taken
    assert next_id(["RM-001"], missing=["RM-002"], mismatches=[{"kind": 4, "issue": 1, "id": "RM-003"}]) == "RM-004"
    pending([add(depends_on=[])], items=[item("RM-001", stage="P1"), item("RM-002", stage="P1")])
    assert sync("Plan the export cache (RM-003, slice 1)", "No citation here")["mismatch_counts"]["4"] == 1
    assert apply()["changed"] == ["RM-004"]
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


def test_numbers_too_long_to_count_with_refuse():
    for digits in (5000, 4300, 19):
        pending([add()])
        doc = json.loads(FILE.read_text(encoding="utf-8"))
        write(FILE, {**doc, "items": [*doc["items"], item("RM-" + "9" * digits)]})
        before = files()
        for step in (apply, lambda: apply(DRY), lambda: propose(proposal(), now=TOMORROW), lambda: ap.undo(1, "c.p", now=NOW)):
            refused(step, "digits")
        assert files() == before
    pending([add(depends_on=[])], items=[item("RM-" + "9" * 18)])
    before = files()
    for settings in (ON, DRY):  # the next one up would be refused by every later step
        refused(lambda: apply(settings), "digits")
    assert files() == before
    for weight in (1000, 1e6, 10 ** 400):  # 5 ** 1000 is no number a score can be, and more takes for ever
        pending([add()])
        write(FILE, {**json.loads(FILE.read_text(encoding="utf-8")), "scoring": {"value": weight, "confidence": 1, "effort": 1}})
        before = files()
        refused(apply, "scoring")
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
    whole, truncate = ap.append, ap.os.truncate
    ap.append = ap.os.truncate = held  # a ledger nobody may write
    try:
        refused(apply, "PermissionError")
    finally:
        ap.append, ap.os.truncate = whole, truncate
    assert files() == before and not SCRATCH.exists()
    assert apply()["outcome"] == "ok"


def interrupted():
    """(the ledger, the scratch file) as they are when apply is about to rename, where it is then interrupted."""
    replace, seen = ap.os.replace, []

    def cut(tmp, to):
        seen.append((LEDGER.read_bytes(), Path(tmp).read_bytes()))
        raise KeyboardInterrupt
    ap.os.replace = cut
    try:
        apply()
    except KeyboardInterrupt:
        pass
    finally:
        ap.os.replace = replace
    (got,) = seen
    return got


def test_a_run_killed_before_the_rename_leaves_no_revision():
    pending([add()], [rewrite()])
    before = files()
    ledger, scratch = interrupted()
    assert files() == before and not SCRATCH.exists()  # an interrupt cleans up after itself
    assert len(ledger) > len(before[1])

    def killed():  # a kill leaves both files
        LEDGER.write_bytes(ledger)
        SCRATCH.write_bytes(scratch)
    killed()
    assert apply()["changed"] == ["RM-010", "RM-005"]  # the next run finishes it, as revision 2
    assert [r["rev"] for r in lines(LEDGER)] == [1, 2] and items()["RM-005"]["effort"] == 5 and not SCRATCH.exists()
    pending([add()], [rewrite()])
    killed()
    refused(lambda: ap.undo(2, "c.p", now=NOW), "no revision 2")
    assert LEDGER.read_bytes() == before[1] and not SCRATCH.exists()
    pending([add()], [rewrite()])
    killed()
    stage = Stage(proposal([add()], [rewrite()]))
    assert propose(stage, now=TOMORROW)["kept"] == 2 and LEDGER.read_bytes() == before[1]


def test_a_revision_that_was_written_is_never_struck_out():
    pending([add()])
    old = FILE.read_bytes()
    apply()
    ledger = LEDGER.read_bytes()
    FILE.write_bytes(old)  # the operator puts yesterday's file back: the revision still happened
    assert propose(proposal(), found=FOUND[:1], now=TOMORROW)["reason"] == "no new signals"
    SCRATCH.write_bytes(b"{}\n")  # left by a later run that was killed before it wrote its row
    assert propose(proposal(), found=FOUND[:1], now=TOMORROW)["reason"] == "no new signals"
    assert LEDGER.read_bytes() == ledger


def test_a_copy_of_the_roadmap_under_the_scratch_files_name_strikes_out_nothing():
    pending([add()], [rewrite()])
    apply()
    shutil.copyfile(FILE, SCRATCH)
    before, copy = files(), SCRATCH.read_bytes()
    assert apply(DRY, now=NOW + timedelta(hours=1))["outcome"] == "skipped"
    assert propose(proposal(), found=FOUND[:1], now=TOMORROW)["reason"] == "no new signals"
    assert list(ap.undo(2, "c.p", now=NOW)["shown"]["changes"]) == ["RM-010", "RM-005"]
    assert files() == before and SCRATCH.read_bytes() == copy


def test_a_scratch_file_that_does_not_say_whether_the_revision_happened_refuses():
    def is_refused():
        before, scratch = files(), SCRATCH.read_bytes()
        for step in (apply, lambda: apply(DRY), lambda: propose(proposal(), now=TOMORROW), lambda: ap.undo(2, "c.p", now=NOW)):
            refused(step, SCRATCH.name)
            assert files() == before and SCRATCH.read_bytes() == scratch
        SCRATCH.unlink()  # as the message says
    pending([add()])
    apply()
    shutil.copyfile(FILE, SCRATCH)  # a copy taken before an edit
    edit("RM-001", notes="mine")
    is_refused()
    assert ap.undo(2, "c.p", now=NOW)["shown"]["changes"]
    pending([add()])
    ledger, scratch = interrupted()
    LEDGER.write_bytes(ledger)  # a kill, and then an edit
    SCRATCH.write_bytes(scratch)
    edit("RM-001", notes="mine")
    is_refused()
    assert apply()["outcome"] == "skipped" and "RM-010" not in items()  # the row stands: nothing is taken for free


def test_a_file_a_rename_would_replace_for_the_worse_is_refused():
    pending([add()])
    before = files()
    os.chmod(FILE, stat.S_IREAD)
    try:
        for settings in (DRY, ON, ON):
            refused(lambda: apply(settings), "read-only")
    finally:
        os.chmod(FILE, stat.S_IREAD | stat.S_IWRITE)
    assert files() == before and not SCRATCH.exists()
    real = TMP / "elsewhere.json"
    os.replace(FILE, real)
    try:
        os.symlink(real, FILE)
    except OSError:  # Windows: a link needs a privilege
        os.replace(real, FILE)
    else:
        for settings in (DRY, ON):
            refused(lambda: apply(settings), "is a link")
        assert FILE.is_symlink() and files() == before
        FILE.unlink()
        os.replace(real, FILE)
    assert apply()["outcome"] == "ok"


def test_text_no_file_can_hold_is_refused_in_both_modes():
    pending([add()], items=[item("RM-001", notes="half a pair: \ud83d"), item("RM-002")])
    before = files()
    for settings in (DRY, ON):
        refused(lambda: apply(settings), "UTF-8")
    assert files() == before


# Slice 4, AC-5: the daily cap holds in this step too.

def test_the_daily_cap_holds_when_it_applies():
    three = [add(title=f"Thing {n}") for n in range(3)]
    for cap, day, count in ((2, "2026-12-01", 2), (7, DAY, 2), (5, DAY, 0), (0, "2026-12-01", 0)):  # rev 1 added five
        pending(three)
        write(LEDGER, json.dumps({**lines(LEDGER)[0], "time": f"{day}T00:00:00Z"}) + "\n")
        row = apply({**ON, "max_new_items_per_day": cap})
        assert len(row.get("changed", [])) == count, (cap, day, row)
        assert all("max_new_items_per_day" in why for why in row["dropped"].values()) and len(row["dropped"]) == 3 - count


def test_a_clock_that_goes_back_gives_no_second_cap():
    pending([add()])
    assert apply({**ON, "max_new_items_per_day": 1})["changed"] == ["RM-010"]
    yesterday = NOW - timedelta(days=1)
    before = files()
    write(STATE / "proposals" / "2026-12-05.json", {**json.loads((STATE / "proposals" / f"{DAY}.json").read_text(encoding="utf-8")),
                                                    "date": "2026-12-05"})
    refused(lambda: apply({**ON, "max_new_items_per_day": 1}, now=yesterday), "clock")
    write(LEDGER, json.dumps(lines(LEDGER)[0]) + "\n")
    refused(lambda: apply(now=yesterday), "clock")  # the proposal of the later day is a record too
    assert FILE.read_bytes() == before[0]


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
    pending([add(stage="P2", confidence=0.7, effort=1)],
            items=[item("RM-001", stage="P1"), item("RM-002", depends_on=["RM-001"], **weak)])
    assert [i["ready"] for i in sync()["items"]] == [True, False]  # RM-002 waits for RM-001
    apply(factors=EVEN)
    assert items()["RM-003"]["confidence"] == 0.7
    # nor does another item of the autopilot's, here RM-005 with a score of 0.4
    pending([add(stage="P2", depends_on=[])], items=[item("RM-001"), {**ADDED[0], "depends_on": []}])
    apply(factors=EVEN)
    assert items()["RM-006"]["confidence"] == 0.6
    # 0.05 is the least it may write
    for theirs, got in ((0.06, 0.05), (0.05, None)):
        row, doc, now = written([item("RM-001", value=1, confidence=theirs, effort=1)], value=1, confidence=0.7, effort=1)
        assert now.get("RM-002", {}).get("confidence") == got, (theirs, row)


def test_an_item_the_proposal_does_not_name_keeps_its_rank():
    # RM-005 already scores above the operator's RM-001; only what an entry writes is held below the operator's items
    pending(supersedes=[supersede("RM-009")], items=[item("RM-001", value=1, confidence=0.1, effort=13),
                                                     {**ADDED[0], "depends_on": []}, ADDED[4]])
    before = items()["RM-005"]
    assert apply()["changed"] == ["RM-009"] and items()["RM-005"] == before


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
    assert propose(proposal([add(title="Other", signals=[S3])]), now=TOMORROW)["kept"] == 1
    pending([add()])
    assert apply(now=NOW + timedelta(days=2))["outcome"] == "skipped"  # too old


def test_a_signal_with_work_left_over_can_be_proposed_again():
    def next_day(*signals):
        return propose(proposal([add(title="Thing 1", signals=[S1])]), found=list(signals), now=TOMORROW)
    cap = {**ON, "max_new_items_per_day": 1}
    two = [add(title="Thing 0"), add(title="Thing 1")]
    pending(two)  # room for both when it was proposed, and for one when it applied
    assert apply(cap)["changed"] == ["RM-010"] and next_day(FOUND[0])["kept"] == 1
    review(f"E-1 PASS: {S1}\n", now=TOMORROW)
    assert apply(now=TOMORROW)["changed"] == ["RM-011"]
    later = NOW + timedelta(days=2)
    assert propose(proposal(), found=FOUND[:1], now=later)["reason"] == "no new signals"  # nothing is left over now
    start()
    propose(proposal(two), settings=cap)  # no room for the second when it was proposed
    review(f"E-1 PASS: {S1}\n")
    assert apply(cap)["changed"] == ["RM-010"] and next_day(FOUND[0])["kept"] == 1
    pending(two, text=f"E-1 PASS: {S1}\nE-2 FAIL: {S1} does not say this\n")
    assert apply()["changed"] == ["RM-010"] and next_day(FOUND[0])["kept"] == 1
    # an entry that broke a rule leaves nothing over, and a signal with every change applied has had its one, small or not
    for kinds in ({"adds": [add(), add(value=9)]}, {"rewrites": [rewrite()]}):
        pending(**kinds)
        apply()
        assert next_day(FOUND[0])["reason"] == "no new signals", kinds


def test_a_signal_gets_one_change_even_from_two_proposals():
    pending([add()])
    tomorrow = NOW + timedelta(days=1)
    propose(proposal([add(title="The same thing, said otherwise"), add(title="Other", signals=[S3])]), now=tomorrow)
    assert apply(now=tomorrow)["changed"] == ["RM-010"]  # today's is not reviewed yet, so yesterday's goes first
    stage = Stage(f"E-1 PASS: {S1}\nE-2 PASS: {S3}\n")
    review(stage, now=tomorrow)
    one, _ = json.loads((STATE / "proposals" / "2026-12-07.json").read_text(encoding="utf-8"))["entries"]
    assert "signals" in one["dropped"] and [e["n"] for e in json.loads(stage.calls[0][1]["entries.json"])] == ["E-2"]
    assert apply(now=tomorrow)["changed"] == ["RM-011"]
    # both are reviewed before either applies
    pending([add()])
    propose(proposal([add(title="The same thing, said otherwise"), add(title="Other", signals=[S3])]), now=tomorrow)
    review(f"E-1 PASS: {S1}\nE-2 PASS: {S3}\n", now=tomorrow)
    assert apply(now=tomorrow)["changed"] == ["RM-010"]
    row = apply(now=tomorrow)
    assert row["changed"] == ["RM-011"] and "signals" in row["dropped"]["E-1"], row


def test_no_review_is_spent_on_what_can_no_longer_apply():
    pending([add()])
    propose(proposal([add(title="The same thing, said otherwise")], [rewrite(signals=[S3])]), now=TOMORROW)
    apply(now=TOMORROW)
    edit("RM-005", pinned=True)
    stage = Stage(f"E-1 PASS: {S1}\nE-2 PASS: {S3}\n")
    assert review(stage, now=TOMORROW)["reason"] == "no entry left to review" and stage.calls == []
    # room is the day's when it applies, not the day's when it is reviewed
    pending([add()])
    propose(proposal([add(title="Other", signals=[S3])]), now=TOMORROW)
    cap = {**ON, "max_new_items_per_day": 1}
    apply(cap, now=TOMORROW)
    assert review(f"E-1 PASS: {S3}\n", settings=cap, now=TOMORROW)["kept"] == 1
    assert apply(cap, now=TOMORROW)["outcome"] == "skipped"
    assert apply(cap, now=TOMORROW + timedelta(days=1))["changed"] == ["RM-011"]


def test_an_older_reviewed_proposal_applies_before_a_newer_one():
    def two(first):
        pending(first)
        propose(proposal([add(title="Tomorrow's", signals=[S3])]), now=TOMORROW)
        review(f"E-1 PASS: {S3}\n", now=TOMORROW)
    two([add()])  # its own day refused it, so it is still there
    assert list(apply(DRY, now=TOMORROW)["would"].values())[0]["title"] == "Tomorrow's"  # in dry-run nothing is ever left
    assert apply(now=TOMORROW)["proposal"] == DAY and items()["RM-010"]["title"] == "Cache the export"
    assert apply(now=TOMORROW)["proposal"] == "2026-12-07" and items()["RM-011"]["title"] == "Tomorrow's"
    assert apply(now=TOMORROW)["reason"] == "no new reviewed proposal"
    two([add(depends_on=["RM-009"])])
    edit("RM-009", id="RM-099")  # nothing is left of the older one: it does not hold up the newer
    row = apply(now=TOMORROW)
    assert row["proposal"] == "2026-12-07" and len(row["changed"]) == 1, row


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
                       *((LEDGER, json.dumps({**row, **odd}) + "\n") for odd in (
                           {"signals": {"E-1": [["x"]]}}, {"signals": {"E-1": "x"}}, {"before": dict.fromkeys(row["before"], [])},
                           {"after": dict.fromkeys(row["after"])}, {"rev": True}, {"time": "2026-12-1T00:00:00Z"}, {"time": 5},
                           {"left": "S"}, {"left": [["x"]]}, {"left": None}, {"sha256": "x"}, {"sha256": None},
                           {"before": {"RM-" + "9" * 5000: None}, "after": {"RM-" + "9" * 5000: {}}})),
                       (LEDGER, '{"rev": ' + "[" * 200_000 + "\n"), (good, "[" * 200_000),
                       *((good, json.dumps({"items": [], "missing": [], "mismatches": [], **odd})) for odd in (
                           {"missing": "RM-010"}, {"missing": {"RM-010": 1}}, {"missing": [5]}, {"missing": None}, {"items": ""},
                           {"items": {}}, {"mismatches": ""}, {"mismatches": {}}, {"mismatches": [{"kind": "4", "id": "RM-010"}]},
                           {"mismatches": [{"kind": 4, "id": 10}]}, {"items": [{"id": 1, "ready": True}]})),
                       (good, '{"items": [], "missing": []}'), (good, '{"items": [], "missing": [], "mismatches": [{"kind": 4}]}'),
                       (good, '{"items": [], "missing": [["x"]], "mismatches": []}'),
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
