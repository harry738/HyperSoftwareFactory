"""RM-025 slice 5: undo puts back what one revision of roadmap.json changed, as a new revision, only on the operator's
approval of exactly that.

Run from the repo root: python factory/test_autopilot_undo.py
Uses the temp project of test_autopilot_collect.py: no model, no network, no GitHub.
"""

import json
import shutil
import threading
from datetime import timedelta

import test_autopilot_collect as base
from test_autopilot_apply import FILE, apply, edit, files, items, pending
from test_autopilot_collect import JOBS, NOW, STATE, ap, lines, refused, write
from test_autopilot_propose import (ADDED, FOUND, LEDGER, OPERATORS, add, book, proposal, propose, rewrite, signal,
                                    supersede)


def undo(rev, given=None, now=NOW):
    return ap.undo(rev, "c.p", given, now=now)


def approve(rev, now=NOW):
    """Undo rev as an operator does: look, then approve what was shown."""
    return undo(rev, undo(rev)["approval"], now)


def applied(adds=(), rewrites=(), supersedes=()):
    """A project whose revision 2 is this proposal, and its items before that."""
    pending(adds, rewrites, supersedes, items=[*OPERATORS, *ADDED])
    before = items()
    assert apply()["rev"] == 2
    return before


def approvals():
    return [(r["approval"], r["target"], r["ok"]) for r in lines(JOBS / "events.jsonl")]


# Slice 5, AC-1: undo restores what was there, as a new revision, only through proc.approved.

def test_undo_restores_what_the_revision_changed():
    before = applied([add()], [rewrite()], [supersede("RM-009")])
    after = items()
    row = approve(2)
    assert (row["step"], row["outcome"], row["rev"], row["undoes"]) == ("undo", "ok", 3, 2), row
    assert row["changed"] == ["RM-010", "RM-005", "RM-009"]
    now = items()
    # an item is never deleted, so one the revision added is closed instead
    assert now.pop("RM-010") == {**after["RM-010"], "closed": {"as": "superseded", "reason": "undone: revision 2"}}
    assert now == before
    last = lines(LEDGER)[-1]
    assert (last["rev"], last["undoes"], last["proposal"], last["policy_id"]) == (3, 2, None, "c.p")
    assert last["before"] == {n: after[n] for n in row["changed"]} and last["after"] == {n: items()[n] for n in row["changed"]}
    assert ap.script("roadmap").check(json.loads(FILE.read_text(encoding="utf-8"))) == []


def test_nothing_is_written_without_the_approval_of_what_was_shown():
    applied(rewrites=[rewrite()])
    before = files()
    preview = undo(2)
    assert preview["shown"]["changes"] == {"RM-005": {"effort": [5, 3]}} and preview["shown"]["edited_since"] == []
    assert files() == before and approvals() == []
    refused(lambda: undo(2, "0" * 16), "approval")
    refused(lambda: undo(2, ""), "approval")
    refused(lambda: undo(1, preview["approval"]), "approval")  # of another revision
    assert files() == before
    edit("RM-001", notes="changed after the preview")
    before = files()
    refused(lambda: undo(2, preview["approval"]), "approval")
    assert files() == before
    assert approvals() == [("autopilot-undo", "demo/2", False)] * 2 + [("autopilot-undo", "demo/1", False),
                                                                      ("autopilot-undo", "demo/2", False)]
    assert approve(2)["outcome"] == "ok" and approvals()[-1] == ("autopilot-undo", "demo/2", True)


def test_the_operators_later_edits_stay():
    applied([add()], [rewrite()])
    edit("RM-005", pinned=True, notes="mine now")
    edit("RM-010", title="Better words")
    assert undo(2)["shown"]["edited_since"] == ["RM-010", "RM-005"]
    approve(2)
    five, ten = items()["RM-005"], items()["RM-010"]
    assert (five["effort"], five["pinned"], five["notes"]) == (3, True, "mine now")
    assert ten["title"] == "Better words" and ten["closed"]["as"] == "superseded"
    applied([add()], [rewrite()])
    edit("RM-010", closed={"as": "done"})  # it was built, and stays built
    assert approve(2)["changed"] == ["RM-005"] and items()["RM-010"]["closed"] == {"as": "done"}


def test_an_undo_can_be_undone():
    applied([add()], [rewrite()])
    after = items()
    approve(2)
    assert approve(3)["rev"] == 4 and items() == after


def test_what_cannot_be_undone_is_refused():
    applied([add()], [rewrite(depends_on=["RM-001", "RM-002"])])
    for rev in (0, 3, -1, None, True, 2.0, "2", [2]):
        refused(lambda: undo(rev), "no revision")
    approve(2)
    refused(lambda: undo(2), "nothing")  # it is undone already
    applied([add()])
    doc = json.loads(FILE.read_text(encoding="utf-8"))
    write(FILE, {**doc, "items": [i for i in doc["items"] if i["id"] != "RM-010"]})
    refused(lambda: undo(2), "RM-010")
    # what it would put back needs an item that is gone
    applied(rewrites=[rewrite(depends_on=["RM-001", "RM-002"])])
    edit("RM-005", depends_on=["RM-002"])
    doc = json.loads(FILE.read_text(encoding="utf-8"))
    write(FILE, {**doc, "items": [i for i in doc["items"] if i["id"] != "RM-001"]})
    before = files()
    refused(lambda: undo(2), "not be valid")
    write(LEDGER, "{\n")
    refused(lambda: undo(2), LEDGER.name)
    assert files()[0] == before[0] and approvals() == []


def test_the_autopilot_leaves_alone_what_was_undone():
    applied([add()], [rewrite()])
    approve(2)
    tomorrow = NOW + timedelta(days=1)
    assert propose(proposal(), found=FOUND[:1], now=tomorrow)["reason"] == "no new signals"  # it had its change
    fresh = signal(1, day="2026-12-07")
    propose(proposal([add(signals=[fresh["id"]])], [rewrite(signals=[fresh["id"]])]), found=[fresh], now=tomorrow)
    one, two = book(STATE / "proposals" / "2026-12-07.json")["entries"]
    assert "duplicate" in one["dropped"] and "operator" in two["dropped"], (one, two)


# Slice 5, AC-2: undo waits for the lock every autopilot step holds.

def test_a_lock_that_cannot_be_opened_refuses():
    applied(rewrites=[rewrite()])
    before, lock = files(), STATE / "autopilot.lock"
    lock.mkdir()
    try:
        refused(lambda: undo(2), lock.name)
    finally:
        lock.rmdir()
    assert files() == before and undo(2)["approval"]


def test_undo_waits_for_a_running_step():
    applied(rewrites=[rewrite()])
    before, approval, done = files(), undo(2)["approval"], []
    with (STATE / "autopilot.lock").open("w") as held:
        base.proc.lock(held)
        waiting = threading.Thread(target=lambda: done.append(undo(2, approval)), daemon=True)
        waiting.start()
        waiting.join(1)
        assert waiting.is_alive() and files() == before and approvals() == []
    waiting.join(30)
    assert done and done[0]["outcome"] == "ok" and items()["RM-005"]["effort"] == 3


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print("ok", name)
    finally:
        shutil.rmtree(base.TMP, ignore_errors=True)
