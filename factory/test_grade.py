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
STUB.write_text("import json, sys\nargs = sys.argv[1:]\n"
                "if args[:2] == ['pr', 'view']:\n"
                "    view = json.load(open(sys.argv[0][:-5] + 'view.json'))\n"
                "    print(json.dumps({'mergedAt': view[args[2]]}))\n"
                "    sys.exit(0)\n"
                "prs = json.load(open(sys.argv[0][:-5] + 'prs.json'))\n"
                "q = args[args.index('--search') + 1]\nopen(sys.argv[0][:-5] + 'q.log', 'a').write(q + '\\n')\n"
                "n = q.split()[0]\n"
                "if n == '15': sys.exit('gh: rate limited')\nlimit = int(args[args.index('--limit') + 1])\n"
                "print(json.dumps(prs.get(n, []) if n != '16' else [{'number': 900 + i} for i in range(limit)]))\n")


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds").replace("+00:00", "Z")


def merge(pr, days, old="merging"):
    return {"at": ago(days), "job": f"0{pr}-x", "from": old, "to": "merged", "pr": pr, "decision": "APPROVE",
            "reviews": {"code": "PASS"}, "policy_id": "p1", "risk": "low"}


def grade(project="demo"):
    res = subprocess.run([sys.executable, str(BIN / "grade")], capture_output=True, text=True, env={
        **os.environ, "FACTORY_HOME": str(HOME), "FACTORY_PROJECT": project,
        "FACTORY_GH": f'"{sys.executable}" "{STUB}"'})
    out = HOME / "work" / project / "jobs" / "grading.jsonl"
    rows = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []
    return res.returncode, {r["pr"]: r for r in rows}, len(rows)


def test_old_factory_merges_are_graded_once_and_nothing_else_is():
    (HOME / "projects" / "demo").mkdir(parents=True)
    (HOME / "projects" / "demo" / "config.json").write_text(json.dumps({"repo": "your-org/project-alpha"}))
    JOBS.mkdir(parents=True)
    (JOBS.parent / "repo").mkdir()
    events = [merge(10, 20), merge(11, 20), merge(12, 20), merge(13, 3), merge(14, 20, "needs-human"), merge(15, 20),
              merge(16, 20)]
    (JOBS / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    (TMP / "view.json").write_text(json.dumps({str(e["pr"]): e["at"] for e in events}))
    (TMP / "prs.json").write_text(json.dumps({
        "10": [{"number": 20, "title": 'Revert "x"', "body": "Reverts your-org/project-alpha#10", "mergedAt": ago(19)}],
        "11": [{"number": 21, "title": "Fix the crash from #11", "body": "", "mergedAt": ago(18)},
               {"number": 22, "title": "Fix #110", "body": "", "mergedAt": ago(18)}],
        "12": [{"number": 23, "title": "Fix an old bug from #12", "body": "", "mergedAt": ago(1)},
               {"number": 24, "title": "Docs", "body": "follows #12", "mergedAt": ago(18)}]}))
    code, got, n = grade()
    assert code == 1, "a failed gh call must fail the run"
    assert f"10 merged:>={events[0]['at'][:10]}" in (TMP / "q.log").read_text().splitlines(), "search from the merge on"
    assert sorted(got) == [10, 11, 12], got  # 13 too new, 14 a person's merge, 15 (gh failed), 16 (full page) retried
    assert (got[10]["grade"], got[10]["by"]) == ("reverted", [20]), got[10]
    assert (got[11]["grade"], got[11]["by"]) == ("hot-fixed", [21]), got[11]
    assert got[12]["grade"] == "clean", got[12]
    assert (got[10]["decision"], got[10]["policy_id"], got[10]["reviews"]) == ("APPROVE", "p1", {"code": "PASS"})
    code, again, m = grade()
    assert m == n == 3 and again == got, "a graded PR is never graded twice"


def test_a_missing_clone_grades_nothing():
    (HOME / "projects" / "bare").mkdir(parents=True)
    (HOME / "projects" / "bare" / "config.json").write_text("{}")
    (HOME / "work" / "bare" / "jobs").mkdir(parents=True)
    (HOME / "work" / "bare" / "jobs" / "events.jsonl").write_text(json.dumps(merge(12, 20)) + "\n")
    code, got, n = grade("bare")
    assert code == 1 and n == 0, "without the clone gh would search another repo and call every PR clean"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
