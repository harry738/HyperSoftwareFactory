"""RM-091 slice 2: the evidence bundle carries the code review's verdict on each of the spec's AC IDs
(factory/bin/acceptance.py evidence_entry), and fails closed: an ID with no verdict is None and the
problems say why the review cannot pass.

Run from anywhere: python factory/test_acceptance_evidence.py
Needs no git, Docker, network or model.
"""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import acceptance  # noqa: E402
import evidence  # noqa: E402

SPEC = "# Spec\n\n## Acceptance criteria\n\n- AC-1: feature.txt exists\n- AC-2: it says hello\n"


def test_every_ac_id_gets_its_verdict_and_a_clean_review_has_no_problems():
    review = "VERDICT: PASS\n\n## Acceptance\n\n- AC-1: PASS, feature.txt:1\n- AC-2: PASS, feature.txt:2\n"
    entry = acceptance.evidence_entry(SPEC, review)
    assert entry == {"kind": "acceptance", "verdicts": {"AC-1": "PASS", "AC-2": "PASS"}, "problems": ""}, entry


def test_a_fail_or_a_missing_verdict_is_recorded_with_why():
    entry = acceptance.evidence_entry(SPEC, "## Acceptance\n\n- AC-1: FAIL, no file\n")
    assert entry["verdicts"] == {"AC-1": "FAIL", "AC-2": None}, entry
    assert "FAIL for AC-1" in entry["problems"] and "AC-2" in entry["problems"], entry


def test_an_unreadable_spec_or_review_fails_closed():
    for spec, review in [(None, "## Acceptance\n- AC-1: PASS\n"), (SPEC, None)]:
        entry = acceptance.evidence_entry(spec, review)
        assert entry["problems"] and all(v is None for v in entry["verdicts"].values()), entry


def test_the_entry_chains_into_a_bundle_that_verifies():
    home = Path(tempfile.mkdtemp(prefix="factory-ac-evidence-"))
    entry = acceptance.evidence_entry(SPEC, "## Acceptance\n- AC-1: PASS\n- AC-2: PASS\n")
    evidence.write(home, home, [{"kind": "commit", "commit": "a" * 40}, entry, {"kind": "criteria", "map": {}}])
    bundle = json.loads((home / evidence.BUNDLE).read_text(encoding="utf-8"))
    assert bundle["entries"][1]["verdicts"] == {"AC-1": "PASS", "AC-2": "PASS"}, bundle
    assert evidence.verify(home, bundle) is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
