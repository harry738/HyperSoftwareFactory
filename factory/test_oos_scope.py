"""Explicit scope constraints (RM-010, slice 3): the items under the issue's `Out of scope` heading get IDs OOS-1,
OOS-2, ... by order, the spec must carry each word for word, and the code review must give RESPECTED for each under
`## Scope`. A VIOLATED or missing verdict turns its PASS into CHANGES, like a FAIL AC. No heading: nothing changes.

Run from anywhere: python factory/test_oos_scope.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import acceptance
from test_ac_verdicts import review, sync

AC = "> ## Acceptance\n> - feature.txt exists\n"
ISSUE = "# Issue #1: x\n\n## Body\n\n" + AC + "> ## Out of scope\n> - a settings page\n> - `docs/` changes\n"
SPEC = ("## Acceptance criteria\n1. AC-1: feature.txt exists. Check: ls\n\n"
        "## Out of scope\n- OOS-1: a settings page\n- OOS-2: docs/ changes, the issue says so\n")


def scope(*lines):
    return review("AC-1: PASS a:1").replace("\n## Findings", "\n## Scope\n" + "".join(f"- {l}\n" for l in lines) + "\n## Findings")


def test_out_of_scope_items_get_ids_by_order():
    assert acceptance.issue_criteria(ISSUE, acceptance.SCOPE_HEADING) == ["a settings page", "docs/ changes"]
    assert acceptance.issue_criteria(ISSUE) == ["feature.txt exists"], "the AC list stops at the next heading"
    label = "# Issue #1: x\n\n## Body\n\n" + AC + ">\n> Out of scope:\n> - one\n> **Why**\n> - not one\n"
    assert acceptance.issue_criteria(label, acceptance.SCOPE_HEADING) == ["one"]
    assert acceptance.scope_entries(SPEC)[0] == {"OOS-1": "a settings page", "OOS-2": "docs/ changes, the issue says so"}


def test_the_spec_must_carry_each_item_word_for_word():
    assert acceptance.problems(ISSUE, SPEC) == "", acceptance.problems(ISSUE, SPEC)
    dropped = acceptance.problems(ISSUE, SPEC.replace("- OOS-2: docs/ changes, the issue says so\n", ""))
    assert dropped == "OOS-2 must carry the issue's out-of-scope item 2 word for word under `## Out of scope`: \"docs/ changes\".", dropped
    assert acceptance.problems(ISSUE, SPEC.replace("a settings page", "a page")).startswith("OOS-1 must carry")
    assert "OOS-1 is given twice." in acceptance.problems(ISSUE, SPEC + "- OOS-1: a settings page\n")
    # Under the acceptance criteria instead of `## Out of scope`: not carried.
    moved = "## Acceptance criteria\n1. AC-1: feature.txt exists\n- OOS-1: a settings page\n- OOS-2: docs/ changes\n"
    assert "OOS-1 must carry" in acceptance.problems(ISSUE, moved)


def test_the_review_must_respect_each_item():
    check = acceptance.verdict_problems
    assert check(SPEC, scope("OOS-1: RESPECTED a:1", "OOS-2: RESPECTED b:1")) == ""
    assert check(SPEC, scope("OOS-1: RESPECTED", "OOS-2: VIOLATED docs/x.md:3")) == "review-code.md gives VIOLATED for OOS-2."
    said = check(SPEC, scope("OOS-1: RESPECTED"))
    assert said == "review-code.md gives no RESPECTED or VIOLATED for OOS-2 under `## Scope`.", said
    assert "OOS-1, OOS-2" in check(SPEC, review("AC-1: PASS a:1", "OOS-1: RESPECTED", "OOS-2: RESPECTED")), \
        "a scope verdict outside `## Scope` is no verdict"
    assert "VIOLATED for OOS-1" in check(SPEC, scope("OOS-1: VIOLATED x", "OOS-1: RESPECTED", "OOS-2: RESPECTED"))


def test_no_out_of_scope_heading_changes_nothing():
    plain, spec = "# Issue #1: x\n\n## Body\n\n" + AC, "## Acceptance criteria\n1. AC-1: feature.txt exists\n"
    assert acceptance.issue_criteria(plain, acceptance.SCOPE_HEADING) == []
    assert acceptance.problems(plain, spec) == ""
    assert acceptance.problems(plain, spec + "\n## Out of scope\n- a free-text note with no ID\n") == ""
    assert acceptance.verdict_problems(spec, review("AC-1: PASS a:1")) == ""


def test_job_sync_turns_a_violation_into_changes():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        assert sync(tmp, SPEC, {"code": scope("OOS-1: RESPECTED", "OOS-2: RESPECTED")}) == {"code": "PASS"}
        assert sync(tmp, SPEC, {"code": scope("OOS-1: RESPECTED", "OOS-2: VIOLATED")}) == {"code": "CHANGES"}
        assert sync(tmp, SPEC, {"code": review("AC-1: PASS a:1")}) == {"code": "CHANGES"}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
    print("all passed")
