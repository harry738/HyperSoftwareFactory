"""No silent narrowing (RM-010, slice 2): a spec that drops, merges or rewords an issue acceptance criterion is
refused unless a `NARROWED: AC-<n>: <why>` line says so, and a narrowing that is said stops the job for a person.

Run from anywhere: python factory/test_ac_narrowing.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import acceptance

ISSUE = "# Issue #1: x\n\n## Body\n\n> ## Acceptance\n> - feature.txt exists\n> - it holds the issue number\n"
KEPT = "## Acceptance criteria\n1. AC-1: feature.txt exists. Check: ls\n2. AC-2: it holds the issue number. Check: cat\n"
REWORDED = KEPT.replace("it holds the issue number", "it holds a number")
MERGED = "## Acceptance criteria\n1. AC-1: feature.txt exists and it holds the issue number\n"


def test_dropped_merged_or_reworded_without_a_reason_is_refused():
    assert acceptance.problems(ISSUE, KEPT) == ""
    for spec in (REWORDED, MERGED, KEPT.replace("2. AC-2: it holds the issue number. Check: cat\n", "")):
        why = acceptance.problems(ISSUE, spec)
        assert why.startswith("AC-2 must carry") and "NARROWED: AC-2" in why, why
        assert acceptance.narrowings(ISSUE, spec) == ""


def test_a_said_narrowing_passes_the_check_and_stops_for_a_person():
    for spec in (REWORDED, MERGED):
        said = spec + "\n## Notes\n- **NARROWED:** AC-2: the number is not known at build time\n"
        assert acceptance.problems(ISSUE, said) == "", acceptance.problems(ISSUE, said)
        stop = acceptance.narrowings(ISSUE, said)
        assert stop == 'AC-2: "it holds the issue number" is narrowed: the number is not known at build time.', stop
    assert acceptance.narrowings(ISSUE, KEPT) == ""


def test_a_narrowed_line_with_no_reason_or_a_wrong_id_does_not_count():
    assert acceptance.problems(ISSUE, REWORDED + "NARROWED: AC-2\n").startswith("AC-2 must carry")
    assert acceptance.narrowings(ISSUE, REWORDED + "NARROWED: AC-2:\n") == ""
    stray = acceptance.problems(ISSUE, KEPT + "NARROWED: AC-9: never was one\n")
    assert "NARROWED names AC-9" in stray, stray
    assert "NARROWED names AC-0" in acceptance.problems(ISSUE, KEPT + "NARROWED: AC-0: zero\n")
    assert acceptance.narrowed("NARROWED: AC-12x: no\nnot NARROWED: AC-1: mid-line\n") == {}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
