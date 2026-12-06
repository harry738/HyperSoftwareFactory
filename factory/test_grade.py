"""14-day post-merge grading (RM-063, slice 1): `grade` reads factory merges from events.jsonl, asks a stand-in gh for
PRs citing each one, and appends reverted / hot-fixed / clean rows to grading.jsonl, once per PR, report only.

Run from anywhere: python factory/test_grade.py
Needs no git, Docker, network or model.
"""

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-grade-test-"))
HOME, JOBS = TMP / "home", TMP / "home" / "work" / "demo" / "jobs"
STUB = TMP / "gh.py"
STUB.write_text("import json, sys\nprs = json.load(open(sys.argv[0][:-5] + 'prs.json'))\n"
                "n = sys.argv[sys.argv.index('--search') + 1]\nif n == '15': sys.exit('gh: rate limited')\n"
                "print(json.dumps(prs.get(n, [])))\n")


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds").replace("+00:00", "Z")


def merge(pr, days, old="merging"):
    return {"at": ago(days), "job": f"0{pr}-x", "from": old, "to": "merged", "pr": pr, "decision": "APPROVE",
            "reviews": {"code": "PASS"}, "policy_id": "p1", "risk": "low"}


def grade():
    res = subprocess.run([sys.executable, str(BIN / "grade")], capture_output=True, text=True, env={
        **os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": "demo", "FACTORY_GH": f'"{sys.executable}" "{STUB}"'})
    rows = [json.loads(x) for x in (JOBS / "grading.jsonl").read_text().splitlines()]
    return res.returncode, {r["pr"]: r for r in rows}, len(rows)


def test_old_factory_merges_are_graded_once_and_nothing_else_is():
    (HOME / "projects" / "demo").mkdir(parents=True)
    (HOME / "projects" / "demo" / "config.json").write_text("{}")
    JOBS.mkdir(parents=True)
    events = [merge(10, 20), merge(11, 20), merge(12, 20), merge(13, 3), merge(14, 20, "needs-human"), merge(15, 20)]
    (JOBS / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    (TMP / "prs.json").write_text(json.dumps({
        "10": [{"number": 20, "title": 'Revert "x"', "body": "Reverts your-org/project-alpha#10", "mergedAt": ago(19)}],
        "11": [{"number": 21, "title": "Fix the crash from #11", "body": "", "mergedAt": ago(18)},
               {"number": 22, "title": "Fix #110", "body": "", "mergedAt": ago(18)}],
        "12": [{"number": 23, "title": "Fix an old bug from #12", "body": "", "mergedAt": ago(1)},
               {"number": 24, "title": "Docs", "body": "follows #12", "mergedAt": ago(18)}]}))
    code, got, n = grade()
    assert code == 1, "a failed gh call must fail the run"
    assert sorted(got) == [10, 11, 12], got  # 13 is too new, 14 a person's merge, 15 retried next run
    assert (got[10]["grade"], got[10]["by"]) == ("reverted", [20]), got[10]
    assert (got[11]["grade"], got[11]["by"]) == ("hot-fixed", [21]), got[11]
    assert got[12]["grade"] == "clean", got[12]
    assert (got[10]["decision"], got[10]["policy_id"], got[10]["reviews"]) == ("APPROVE", "p1", {"code": "PASS"})
    code, again, m = grade()
    assert m == n == 3 and again == got, "a graded PR is never graded twice"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
