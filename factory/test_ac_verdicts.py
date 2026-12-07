"""AC verdicts block approval (RM-079): the code review must give PASS for every AC ID in spec.md. A FAIL, an ID
with no verdict, a spec with no IDs or a file that cannot be read turns its VERDICT: PASS into CHANGES, so
`job advance <job> approve` is refused and the job goes back to the builder within the round budget.

Run from anywhere: python factory/test_ac_verdicts.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import acceptance

SPEC = "# Add feature\n\n## Acceptance criteria\n1. AC-1: feature.txt exists\n2. AC-2: it holds the issue number\n"


def review(*lines, verdict="PASS"):
    return (f"VERDICT: {verdict}\n\n## Summary\n- read it\n\n## Evidence\n- feature.txt:1: read it\n\n"
            "## Acceptance\n" + "".join(f"- {line}\n" for line in lines) + "\n## Findings\nNone.\n")


def test_every_id_needs_a_pass():
    check = acceptance.verdict_problems
    assert check(SPEC, review("AC-1: PASS feature.txt:1", "AC-2: PASS feature.txt:1")) == ""
    assert check(SPEC, review("AC-1: PASS a:1", "AC-2: FAIL no test")) == "review-code.md gives FAIL for AC-2."
    said = check(SPEC, review("AC-1: PASS a:1"))
    assert said == "review-code.md gives no PASS or FAIL for AC-2 under `## Acceptance`.", said
    said = check(SPEC, review("AC-1: FAIL a:1"))
    assert "FAIL for AC-1." in said and "no PASS or FAIL for AC-2" in said, said
    # A verdict outside `## Acceptance`, or a word that is not PASS or FAIL, is no verdict.
    assert "AC-1, AC-2" in check(SPEC, "VERDICT: PASS\n\n## Findings\n- AC-1: PASS\n- AC-2: PASS\n")
    assert "AC-2" in check(SPEC, review("AC-1: PASS a:1", "AC-2: FAILED"))
    # An ID given twice: a FAIL anywhere stands, whichever comes first.
    assert check(SPEC, review("AC-1: PASS a:1", "AC-2: PASS b:1", "AC-2: FAIL c:1")) == "review-code.md gives FAIL for AC-2."
    assert acceptance.verdicts(review("AC-1: FAIL a:1", "AC-1: PASS a:1")) == {"AC-1": "FAIL"}
    # Two verdicts on one line: each counts, and a FAIL stands.
    said = check(SPEC, review("AC-1: PASS a:1; AC-1: FAIL b:2", "AC-2: PASS c:1"))
    assert said == "review-code.md gives FAIL for AC-1.", said
    assert acceptance.proofs(review("AC-1: PASS a:1; AC-2: FAIL b:2")) == {"AC-1": ("PASS", "a:1"), "AC-2": ("FAIL", "b:2")}
    # An ID the spec does not have does not count either way.
    assert check(SPEC, review("AC-1: PASS a:1", "AC-2: PASS b:1", "AC-9: FAIL")) == ""


def test_it_fails_closed():
    check = acceptance.verdict_problems
    assert check("# spec\n\n## Acceptance criteria\n1. it works\n", review("AC-1: PASS a:1")) \
        == "spec.md has no AC IDs to check the code review against."
    assert check(None, review("AC-1: PASS a:1")) == "spec.md or review-code.md could not be read."
    assert check(SPEC, None) == "spec.md or review-code.md could not be read."


def sync(tmp, spec, reviews):
    """Run `job sync` on a job in review with these files; its job.json `reviews`."""
    home = tmp / "home"
    conf, jobs = home / "projects" / "demo", home / "work" / "demo" / "jobs"
    shutil.rmtree(home, ignore_errors=True)
    conf.mkdir(parents=True)
    shutil.copy(BIN.parent / "config.json", conf / "config.json")
    d = jobs / "001-demo"
    (d / "round-1").mkdir(parents=True)
    (d / "usage.jsonl").write_text("")
    if spec is not None:
        (d / "spec.md").write_text(spec)
    for r, text in reviews.items():
        (d / "round-1" / f"review-{r}.md").write_text(text)
    (d / "job.json").write_text(json.dumps({
        "id": "001-demo", "issue": 135, "title": "demo", "stage": "review", "round": 1, "round_limit": 3,
        "agents": {"reviewers": {r: "sonnet" for r in reviews}}, "gate": None, "reviews": {}, "cost_usd": 0.0}))
    env = dict(os.environ, FACTORY_HOME=str(home), FACTORY_PROJECT="demo")
    res = subprocess.run([sys.executable, str(BIN / "job"), "sync", "001-demo"], capture_output=True, text=True, env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads((d / "job.json").read_text())["reviews"]


def test_job_sync_turns_the_code_reviews_pass_into_changes():
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        good = review("AC-1: PASS a:1", "AC-2: PASS b:1")
        assert sync(tmp, SPEC, {"code": good, "security": good}) == {"code": "PASS", "security": "PASS"}
        failed = review("AC-1: PASS a:1", "AC-2: FAIL no test")
        assert sync(tmp, SPEC, {"code": failed, "security": good}) == {"code": "CHANGES", "security": "PASS"}
        assert sync(tmp, SPEC, {"code": review("AC-1: PASS a:1")}) == {"code": "CHANGES"}
        assert sync(tmp, None, {"code": good}) == {"code": "CHANGES"}, "no spec.md: fail closed"
        assert sync(tmp, "## Acceptance criteria\n1. it works\n", {"code": good}) == {"code": "CHANGES"}
        # Only the code reviewer answers per AC ID; CHANGES and BLOCKED stay what they were.
        assert sync(tmp, SPEC, {"code": review("AC-1: PASS a:1", verdict="CHANGES"), "ux": review()}) \
            == {"code": "CHANGES", "ux": "PASS"}
        assert sync(tmp, SPEC, {"code": "VERDICT: BLOCKED\n\n## Blocked\nno page\n"}) == {"code": "BLOCKED"}


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
