"""Checks `factory roadmap <project> sync`: it links issues, PRs and jobs to roadmap items, computes
each item's status and evidence, reports mismatches 4, 5, 6 and 8, writes roadmap.status.json in one
step, and halts with nothing written when a read is incomplete.

Run from anywhere: python factory/test_roadmap_sync.py
Needs Python only. `gh` is a stand-in; no GitHub access and no model calls.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FACTORY = ROOT / "factory" / "bin" / "factory"
PY = Path(sys.executable).as_posix()

# Serves `issue list` and `pr list` from gh-state.json beside it and logs every call to gh-calls.jsonl.
# FAKE_GH_FAIL, FAKE_GH_JUNK, FAKE_GH_BYTES, FAKE_GH_ESC and FAKE_GH_FULL name a call ("issue list", "pr list") that
# fails, prints text that is not JSON, prints bytes that are not UTF-8, fails with terminal control characters in its
# error, or returns exactly as many rows as its --limit.
FAKE_GH = r'''
import json, os, sys
from pathlib import Path
here = Path(__file__).parent
a = sys.argv[1:]
with open(here / "gh-calls.jsonl", "a") as f:
    f.write(json.dumps(a) + "\n")
call = " ".join(a[:2])
state = json.loads((here / "gh-state.json").read_text())
if call not in ("issue list", "pr list"):
    sys.exit(f"fake gh: no such call {a}")
if os.environ.get("FAKE_GH_FAIL") == call:
    sys.exit("fake gh: failed\n  To get started with GitHub CLI, run:  gh auth login")
if os.environ.get("FAKE_GH_ESC") == call:
    sys.exit("fake gh: \x1b[31mfailed\x1b[0m\x07")
if os.environ.get("FAKE_GH_BYTES") == call:
    sys.stdout.buffer.write(b"[\xff\xfe\x81]")
    sys.exit(0)
if os.environ.get("FAKE_GH_JUNK") == call:
    print("this is not JSON")
    sys.exit(0)
rows = state["issues" if a[0] == "issue" else "prs"]
if os.environ.get("FAKE_GH_FULL") == call:
    limit = int(a[a.index("--limit") + 1])
    rows = [{"number": n + 1, "title": "Filler", "state": "CLOSED", "updatedAt": "2026-01-01T00:00:00Z"}
            for n in range(limit)]
print(json.dumps(rows))
'''

STAMP = "2026-01-01T00:00:00Z"
GREEN = [{"__typename": "CheckRun", "name": "test", "conclusion": "SUCCESS"},
         {"__typename": "CheckRun", "name": "lint", "conclusion": "SKIPPED"},
         {"__typename": "StatusContext", "context": "ci", "state": "SUCCESS"}]


def item(id, closed=None, evidence=()):
    return {"id": id, "title": f"Item {id}", "value": 3, "confidence": 1, "effort": 2, "depends_on": [],
            "blocker": False, "pinned": False, "never_queue": False, "source": "operator", "closed": closed,
            "evidence": [{"level": lv, "ref": "example.test/ref"} for lv in evidence], "notes": ""}


def roadmap(*items):
    return {"version": 1, "scoring": {"value": 1, "confidence": 1, "effort": 1}, "items": list(items)}


def issue(number, title, state="OPEN", updated=STAMP):
    return {"number": number, "title": title, "state": state, "updatedAt": updated}


def pr(number, state="OPEN", closes=(), checks=(), updated=STAMP):
    return {"number": number, "title": f"PR {number}", "state": state, "updatedAt": updated,
            "closingIssuesReferences": [{"number": n, "repository": {"name": "project-alpha"}} for n in closes],
            "statusCheckRollup": list(checks)}


def job(id, issue_number, stage="merged", pr_number=None, cost=1.25, started=STAMP, ended=None):
    return {"id": id, "issue": issue_number, "pr": pr_number, "stage": stage, "cost_usd": cost,
            "started": started, "ended": ended}


class Home:
    """A temporary factory home for project-alpha, and a gh stand-in in a folder of its own."""

    def __init__(self, doc=None, issues=(), prs=(), jobs=(), text=None):
        self.root = Path(tempfile.mkdtemp())
        self.conf = self.root / "projects" / "project-alpha"
        self.conf.mkdir(parents=True)
        (self.conf / "config.json").write_text("{}\n")
        (self.root / "work" / "project-alpha" / "repo").mkdir(parents=True)
        self.jobs = self.root / "work" / "project-alpha" / "jobs"
        self.status = self.conf / "roadmap.status.json"
        self.stand = Path(tempfile.mkdtemp())
        (self.stand / "fake_gh.py").write_text(FAKE_GH)
        self.set_roadmap(doc, text)
        self.set_gh(issues, prs)
        for j in jobs:
            self.add_job(j)

    def set_roadmap(self, doc=None, text=None):
        if doc is not None:
            text = json.dumps(doc)
        if text is not None:
            (self.conf / "roadmap.json").write_text(text, encoding="utf-8")

    def set_gh(self, issues=(), prs=()):
        (self.stand / "gh-state.json").write_text(json.dumps({"issues": list(issues), "prs": list(prs)}))

    def add_job(self, record, text=None):
        folder = self.jobs / (record["id"] if record else "broken")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "job.json").write_text(text if text is not None else json.dumps(record, indent=1))

    def run(self, *args, **env):
        full = {**os.environ, "FACTORY_HOME": str(self.root), "PYTHONDONTWRITEBYTECODE": "1",
                "FACTORY_GH": f"{PY} {(self.stand / 'fake_gh.py').as_posix()}",
                "FAKE_GH_FAIL": "", "FAKE_GH_JUNK": "", "FAKE_GH_FULL": "", "FAKE_GH_BYTES": "", "FAKE_GH_ESC": "",
                **env}
        full.pop("FACTORY_PROJECT", None)
        return subprocess.run([sys.executable, str(FACTORY), "roadmap", "project-alpha", *(args or ("sync",))],
                              env=full, capture_output=True, text=True, timeout=60)

    def run_script(self, *args, **env):
        """factory/bin/roadmap itself, as factory/bin/run calls it: `sync --run`."""
        full = {**os.environ, "FACTORY_HOME": str(self.root), "FACTORY_PROJECT": "project-alpha",
                "PYTHONDONTWRITEBYTECODE": "1", "FACTORY_GH": f"{PY} {(self.stand / 'fake_gh.py').as_posix()}",
                "FAKE_GH_FAIL": "", "FAKE_GH_JUNK": "", "FAKE_GH_FULL": "", **env}
        return subprocess.run([sys.executable, str(ROOT / "factory" / "bin" / "roadmap"), *args],
                              env=full, capture_output=True, text=True, timeout=60)

    def runs(self):
        log = self.conf / "roadmap.runs.jsonl"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def sync(self, **env):
        res = self.run(**env)
        assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
        return res, json.loads(self.status.read_text(encoding="utf-8"))

    def calls(self):
        log = self.stand / "gh-calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def entry(out, id):
    return next(i for i in out["items"] if i["id"] == id)


def status_of(doc, issues=(), prs=(), jobs=(), id="R1.1"):
    return entry(Home(doc, issues, prs, jobs).sync()[1], id)["status"]


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in root.rglob("*")}


# 1
def test_sync_writes_the_status_file():
    h = Home(roadmap(item("R1.1")))
    res, out = h.sync()
    last = res.stdout.splitlines()[-1]
    assert last.startswith("synced: ") and str(h.status) in last, res.stdout
    assert last.endswith(": 1 items, 0 unmapped, 0 mismatches"), last
    assert list(out) == ["version", "items", "missing", "unmapped", "mismatches", "mismatch_counts", "changes"], out
    assert out["mismatch_counts"] == {"4": 0, "5": 0, "6": 0, "7": 0, "8": 0, "total": 0}, out


# 2
def test_refused_roadmap_writes_nothing_and_calls_no_gh():
    for doc, text in ((dict(roadmap(item("R1.1")), version=2), None), (None, None), (None, "{not json")):
        h = Home(doc, text=text)
        res, checked = h.run(), h.run("check")
        assert res.returncode == 1 and checked.returncode == 1, (res.returncode, res.stderr)
        assert res.stdout == checked.stdout and res.stdout, (res.stdout, checked.stdout)
        assert not h.status.exists() and h.calls() == [], h.calls()


# 3
def test_issue_links_to_the_cited_item():
    h = Home(roadmap(item("R1.1"), item("R1.2")),
             issues=[issue(12, "Do the thing (R1.1, first slice)"), issue(13, "Fix (R1.2) the thing (R1.1)")])
    out = h.sync()[1]
    assert [i["number"] for i in entry(out, "R1.1")["issues"]] == [12, 13], out
    assert entry(out, "R1.2")["issues"] == [], out


# 4
def test_pr_linked_through_a_job_record():
    h = Home(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)")], prs=[pr(30), pr(31)],
             jobs=[job("004-thing", 12, pr_number=30)])
    out = h.sync()[1]
    assert entry(out, "R1.1")["prs"] == [{"number": 30, "state": "OPEN"}], out


def test_pr_linked_through_closing_references():
    h = Home(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)"), issue(14, "Other")],
             prs=[pr(30, closes=[12]), pr(31, closes=[14])])
    out = h.sync()[1]
    assert entry(out, "R1.1")["prs"] == [{"number": 30, "state": "OPEN"}], out


# 5
def test_urgent_is_unmapped():
    out = Home(roadmap(item("R1.1")), issues=[issue(12, "Fix it (urgent)")]).sync()[1]
    assert [u["number"] for u in out["unmapped"]] == [12] and out["mismatches"] == [], out


def test_follow_up_is_unmapped():
    out = Home(roadmap(item("R1.1")), issues=[issue(12, "Tidy up (follow-up)")]).sync()[1]
    assert [u["number"] for u in out["unmapped"]] == [12] and out["mismatches"] == [], out


def test_unknown_citation_is_mismatch_4():
    res, out = Home(roadmap(item("R1.1")), issues=[issue(15, "Something (R9.9)")]).sync()
    assert out["mismatches"] == [{"kind": 4, "issue": 15, "id": "R9.9"}], out
    assert out["mismatch_counts"]["4"] == 1 and out["mismatch_counts"]["total"] == 1, out
    assert out["unmapped"] == [], out
    assert "mismatch 4: issue #15 cites R9.9, which is not in the roadmap" in res.stdout.splitlines(), res.stdout


def test_mismatch_4_escapes_the_cited_token():
    res, out = Home(roadmap(item("R1.1")), issues=[issue(16, "Something (R9_<b>*x*</b>)")]).sync()
    assert out["mismatches"] == [{"kind": 4, "issue": 16, "id": "R9_<b>*x*</b>"}], out
    line = r"mismatch 4: issue #16 cites R9\_\<b\>\*x\*\</b\>, which is not in the roadmap"
    assert line in res.stdout.splitlines(), res.stdout


# 6
def test_no_parentheses_is_unmapped():
    out = Home(roadmap(item("R1.1")), issues=[issue(14, "Tidy up")]).sync()[1]
    assert out["unmapped"] == [{"number": 14, "state": "OPEN", "title": "Tidy up"}], out
    assert out["mismatch_counts"]["total"] == 0, out


# 7
def test_status_planned():
    assert status_of(roadmap(item("R1.1"))) == "planned"
    assert status_of(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)", "CLOSED")]) == "planned"


def test_status_in_progress():
    assert status_of(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)")]) == "in progress"
    assert status_of(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)", "CLOSED")],
                     prs=[pr(30, "MERGED", closes=[12])]) == "in progress"


def test_status_blocked():
    for stage in ("needs-human", "needs-info"):
        assert status_of(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)")],
                         jobs=[job("004-thing", 12, stage=stage)]) == "blocked", stage


def test_status_implemented():
    assert status_of(roadmap(item("R1.1", {"as": "done"})), issues=[issue(12, "Thing (R1.1)", "CLOSED")],
                     prs=[pr(30, "MERGED", closes=[12])]) == "implemented"


def test_status_superseded():
    assert status_of(roadmap(item("R1.1", {"as": "superseded", "reason": "by R1.2"})),
                     issues=[issue(12, "Thing (R1.1)")]) == "superseded"


def test_status_verified():
    assert status_of(roadmap(item("R1.1", {"as": "done"}, ["real-project verified"]))) == "verified"


def test_status_released():
    assert status_of(roadmap(item("R1.1", {"as": "done"}, ["real-project verified", "release gate met"]))) == "released"
    assert status_of(roadmap(item("R1.1", {"as": "done"}, ["release gate met"]))) == "implemented"


# 8
def test_evidence():
    def evidence(prs):
        return entry(Home(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)", "CLOSED")], prs=prs).sync()[1],
                     "R1.1")["evidence"]
    assert evidence([pr(30, "MERGED", closes=[12], checks=GREEN)]) == "stand-in tested"
    failed = GREEN + [{"__typename": "CheckRun", "name": "e2e", "conclusion": "FAILURE"}]
    assert evidence([pr(30, "MERGED", closes=[12], checks=failed)]) == "none"
    assert evidence([pr(30, "MERGED", closes=[12])]) == "none"
    assert evidence([pr(30, "OPEN", closes=[12], checks=GREEN)]) == "none"
    assert evidence([]) == "none"


# 9
def test_mismatch_5_open_issue():
    res, out = Home(roadmap(item("R1.2", {"as": "done"})), issues=[issue(16, "Thing (R1.2)")]).sync()
    assert entry(out, "R1.2")["status"] == "in progress", out
    assert out["mismatches"] == [{"kind": 5, "id": "R1.2", "issues": [16], "prs": []}], out
    assert out["mismatch_counts"]["5"] == 1, out
    assert "mismatch 5: R1.2 is closed as done with open work: #16" in res.stdout.splitlines(), res.stdout


def test_mismatch_5_open_pr():
    out = Home(roadmap(item("R1.2", {"as": "done"})), issues=[issue(16, "Thing (R1.2)", "CLOSED")],
               prs=[pr(31, closes=[16])]).sync()[1]
    assert entry(out, "R1.2")["status"] == "in progress", out
    assert out["mismatches"] == [{"kind": 5, "id": "R1.2", "issues": [], "prs": [31]}], out
    assert out["mismatch_counts"]["5"] == 1, out


# 10
def test_mismatch_6():
    for closed in ({"as": "superseded"}, {"as": "superseded", "reason": ""}):
        res, out = Home(roadmap(item("R1.3", closed))).sync()
        assert entry(out, "R1.3")["status"] == "superseded", out
        assert out["mismatches"] == [{"kind": 6, "id": "R1.3"}] and out["mismatch_counts"]["6"] == 1, out
        assert "mismatch 6: R1.3 is closed as superseded with no reason" in res.stdout.splitlines(), res.stdout
    out = Home(roadmap(item("R1.3", {"as": "superseded", "reason": "by R1.4"}))).sync()[1]
    assert out["mismatches"] == [], out


# 11
def test_mismatch_8_until_the_item_returns():
    h = Home(roadmap(item("R1.1"), item("R1.9")))
    assert h.sync()[1]["missing"] == []
    h.set_roadmap(roadmap(item("R1.1")))
    for _ in range(2):
        res, out = h.sync()
        assert out["mismatches"] == [{"kind": 8, "id": "R1.9"}] and out["mismatch_counts"]["8"] == 1, out
        assert out["missing"] == ["R1.9"], out
        assert "mismatch 8: R1.9 was in the last status file and is not in the roadmap" in res.stdout, res.stdout
    h.set_roadmap(roadmap(item("R1.1"), item("R1.9")))
    out = h.sync()[1]
    assert out["missing"] == [] and out["mismatches"] == [], out


# 12
def assert_halted(h, before, view_before=None, page_before=None, **env):
    res = h.run(**env)
    assert res.returncode == 2, (env, res.returncode, res.stdout, res.stderr)
    assert res.stderr.startswith("roadmap: ") and len(res.stderr.splitlines()) == 1, (env, res.stderr)
    view, page = h.conf / "ROADMAP.md", h.conf / "ROADMAP.html"
    if before is None:
        assert not h.status.exists() and not view.exists() and not page.exists(), env
    else:
        assert h.status.read_bytes() == before, env
        assert (view.read_bytes() if view.exists() else None) == view_before, env
        assert (page.read_bytes() if page.exists() else None) == page_before, env
    assert not [p.name for p in h.conf.iterdir() if p.name.endswith(".tmp")], env


def test_halted_reads_write_nothing():
    h = Home(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)")])
    h.sync()
    before, view_before = h.status.read_bytes(), (h.conf / "ROADMAP.md").read_bytes()
    page_before = (h.conf / "ROADMAP.html").read_bytes()
    h.set_gh([issue(12, "Thing (R1.1)", "CLOSED")])  # a completed sync would change all three files
    for env in ({"FAKE_GH_FULL": "issue list"}, {"FAKE_GH_FULL": "pr list"}, {"FAKE_GH_FAIL": "issue list"},
                {"FAKE_GH_FAIL": "pr list"}, {"FAKE_GH_JUNK": "issue list"}, {"FAKE_GH_JUNK": "pr list"},
                {"FAKE_GH_BYTES": "issue list"}, {"FAKE_GH_BYTES": "pr list"}, {"FAKE_GH_ESC": "issue list"}):
        assert_halted(h, before, view_before, page_before, **env)
    h.add_job(None, text="{not json")
    assert_halted(h, before, view_before, page_before)


def test_halt_drops_control_characters():
    h = Home(roadmap(item("R1.1")))
    res = h.run(FAKE_GH_ESC="issue list")
    assert res.returncode == 2 and "failed" in res.stderr, res.stderr
    assert all(c.isprintable() for c in res.stderr.rstrip("\n")), repr(res.stderr)
    assert all(c.isprintable() for c in h.runs()[0]["reason"]), h.runs()


def test_undecodable_gh_output_halts():
    h = Home(roadmap(item("R1.1")))
    res = h.run(FAKE_GH_BYTES="issue list")
    assert res.returncode == 2 and "Traceback" not in res.stderr, res.stderr
    assert res.stderr.startswith("roadmap: gh issue list printed output that is not UTF-8"), res.stderr


def test_halted_read_with_no_previous_file():
    h = Home(roadmap(item("R1.1")))
    assert_halted(h, None, FAKE_GH_FAIL="issue list")


def test_unreadable_previous_status_file_halts():
    h = Home(roadmap(item("R1.1")))
    h.status.write_text("{not json")
    assert_halted(h, b"{not json")


# 13
def test_two_gh_calls_only():
    h = Home(roadmap(item("R1.1")))
    h.sync()
    calls = h.calls()
    assert [c[:2] for c in calls] == [["issue", "list"], ["pr", "list"]], calls
    for c in calls:
        assert c[c.index("--state") + 1] == "all" and "--limit" in c, c


# 14
def test_writes_only_the_status_file():
    h = Home(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)")], prs=[pr(30, closes=[12])],
             jobs=[job("004-thing", 12, pr_number=30)])
    before = snapshot(h.root)
    h.sync()
    after = snapshot(h.root)
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    assert changed == {str(Path("projects/project-alpha/roadmap.status.json")),
                       str(Path("projects/project-alpha/ROADMAP.md")),
                       str(Path("projects/project-alpha/ROADMAP.html")),
                       str(Path("projects/project-alpha/roadmap.runs.jsonl")),
                       str(Path("projects/project-alpha/roadmap.lock"))}, changed  # empty: held, never written
    assert [k for k in after if k.endswith(".lock")] == [str(Path("projects/project-alpha/roadmap.lock"))]
    assert not [k for k in after if k.endswith(".tmp")], after.keys()


# 15
def test_same_inputs_give_the_same_bytes():
    def make():
        return Home(roadmap(item("R1.1"), item("R1.2", {"as": "done"})),
                    issues=[issue(12, "Thing (R1.1) é"), issue(14, "Tidy up"), issue(15, "Odd (R9.9)")],
                    prs=[pr(30, "MERGED", closes=[12], checks=GREEN)], jobs=[job("004-thing", 12, pr_number=30)])
    a, b = make(), make()
    a.sync(), b.sync()
    first = a.status.read_bytes()
    assert first == b.status.read_bytes()
    a.sync()
    assert a.status.read_bytes() == first
    assert b"\r" not in first and first.endswith(b"}\n"), first[-5:]


# 16
def test_no_temporary_file_after_a_sync():
    h = Home(roadmap(item("R1.1")))
    h.sync()
    assert not (h.conf / "roadmap.status.json.tmp").exists()


# 17
def test_entry_contents():
    h = Home(roadmap(item("R1.1"), item("R1.2")),
             issues=[issue(12, "Do the thing (R1.1, first slice)", "CLOSED", "2026-01-02T03:04:05Z")],
             prs=[pr(30, "MERGED", closes=[12], updated="2026-01-03T00:00:00Z")],
             jobs=[job("004-do-the-thing", 12, pr_number=30, cost=2.5, started="2026-01-01T00:00:00Z",
                       ended="2026-01-04T05:06:07Z")])
    out = h.sync()[1]
    assert entry(out, "R1.1") == {
        "id": "R1.1", "status": "in progress", "evidence": "none",
        "issues": [{"number": 12, "state": "CLOSED", "title": "Do the thing (R1.1, first slice)"}],
        "prs": [{"number": 30, "state": "MERGED"}],
        "jobs": [{"id": "004-do-the-thing", "issue": 12, "stage": "merged", "cost_usd": 2.5}],
        "last_activity": "2026-01-04T05:06:07Z", "rank": 1, "ready": True}, out
    assert entry(out, "R1.2")["last_activity"] is None, out


# 18: the run log, roadmap.runs.jsonl (slice 4)
STATUSES = {"planned": 0, "in progress": 0, "blocked": 0, "implemented": 0, "superseded": 0, "verified": 0,
            "released": 0}
KEYS = ["time", "origin", "outcome", "items", "unmapped", "mismatches", "reason", "hsf"]


def test_a_sync_appends_one_line_with_its_counts():
    h = Home(roadmap(item("R1.1"), item("R1.2", {"as": "done"})),
             issues=[issue(12, "Thing (R1.1)"), issue(14, "Tidy up"), issue(15, "Odd (R9.9)")])
    h.sync()
    [line] = h.runs()
    assert list(line) == KEYS, line
    assert line["origin"] == "manual" and line["outcome"] == "ok" and line["reason"] is None, line
    assert line["items"] == {**STATUSES, "in progress": 1, "implemented": 1}, line
    assert line["unmapped"] == 1, line
    assert line["mismatches"] == {"4": 1, "5": 0, "6": 0, "7": 0, "8": 0, "total": 1}, line
    assert len(line["time"]) == 20 and line["time"].endswith("Z"), line


def test_the_run_log_is_only_appended_to():
    h = Home(roadmap(item("R1.1")))
    h.sync()
    first = (h.conf / "roadmap.runs.jsonl").read_bytes()
    h.sync()
    after = (h.conf / "roadmap.runs.jsonl").read_bytes()
    assert after.startswith(first) and len(h.runs()) == 2 and b"\r" not in after, after
    for args in (("check",), ("view",), ("view", "--table")):  # only the sync writes it
        assert h.run(*args).returncode == 0, args
    assert (h.conf / "roadmap.runs.jsonl").read_bytes() == after


def test_each_line_records_its_origin():
    h = Home(roadmap(item("R1.1")))
    h.sync()
    res = h.run_script("sync", "--run")
    assert res.returncode == 0 and "synced: " in res.stdout, (res.stdout, res.stderr)
    assert [r["origin"] for r in h.runs()] == ["manual", "run"], h.runs()
    assert h.run_script("sync").returncode == 0  # without --run, a sync is manual
    assert [r["origin"] for r in h.runs()] == ["manual", "run", "manual"], h.runs()


def assert_failed_line(line, outcome, origin="manual"):
    assert list(line) == KEYS, line
    assert line["outcome"] == outcome != "ok" and line["origin"] == origin, line
    assert line["items"] is None and line["unmapped"] is None and line["mismatches"] is None, line
    assert isinstance(line["reason"], str) and line["reason"], line


def test_an_invalid_roadmap_logs_a_line():
    for doc, text in ((dict(roadmap(item("R1.1")), version=2), None), (None, "{not json")):
        h = Home(doc, text=text)
        res = h.run_script("sync", "--run")
        assert res.returncode == 1 and not h.status.exists(), (res.stdout, res.stderr)
        [line] = h.runs()
        assert_failed_line(line, "invalid", "run")
    h = Home()  # no roadmap.json: nothing to sync and nothing logged
    assert h.run().returncode == 1 and h.runs() == []


def test_a_halted_read_logs_a_line():
    h = Home(roadmap(item("R1.1")))
    for env in ({"FAKE_GH_FAIL": "issue list"}, {"FAKE_GH_FULL": "pr list"}):
        assert h.run(**env).returncode == 2, env
    assert not h.status.exists()
    lines = h.runs()
    assert len(lines) == 2, lines
    for line in lines:
        assert_failed_line(line, "halted")
    assert "gh issue list failed" in lines[0]["reason"], lines[0]


def test_an_unexpected_error_logs_a_line():
    h = Home(roadmap(item("R1.1")))
    (h.conf / "ROADMAP.md").mkdir()  # the view cannot be written over a folder
    res = h.run_script("sync", "--run")
    assert res.returncode == 3, (res.returncode, res.stdout, res.stderr)
    assert "roadmap: unexpected error" in res.stderr, res.stderr
    [line] = h.runs()
    assert_failed_line(line, "error", "run")


# 14
def state(status, evidence="none"):
    return {"status": status, "evidence": evidence}


def test_changes_since_the_last_sync():
    h = Home(roadmap(item("R1.1"), item("R1.2", {"as": "done"}), item("R1.4")),
             issues=[issue(13, "Done (R1.2)", "CLOSED")], prs=[pr(31, "MERGED", closes=[13])])
    assert h.sync()[1]["changes"] == []
    h.set_roadmap(roadmap(item("R1.1"), item("R1.2", {"as": "done"}), item("R1.3"), item("R1.4")))
    h.set_gh([issue(12, "Thing (R1.1)"), issue(13, "Done (R1.2)", "CLOSED")],
             [pr(31, "MERGED", closes=[13], checks=GREEN)])
    out = h.sync()[1]
    assert out["changes"] == [
        {"id": "R1.1", "from": state("planned"), "to": state("in progress")},
        {"id": "R1.2", "from": state("implemented"), "to": state("implemented", "stand-in tested")},
        {"id": "R1.3", "from": None, "to": state("planned")},
    ], out["changes"]
    assert [list(c) for c in out["changes"]] == [["id", "from", "to"]] * 3
    assert list(out["changes"][0]["from"]) == ["status", "evidence"]
    assert list(out)[-1] == "changes", list(out)


def test_first_sync_has_no_changes():
    h = Home(roadmap(item("R1.1")))
    out = h.sync()[1]
    assert out["changes"] == [] and '"changes": []' in h.status.read_text(encoding="utf-8"), out


def test_only_status_and_evidence_are_changes():
    h = Home(roadmap(item("R1.1"), item("R1.2")), issues=[issue(12, "Thing (R1.1)")])
    first = h.sync()[1]
    h.set_roadmap(roadmap(item("R1.1"), item("R1.2"), dict(item("R1.0"), pinned=True)))
    h.set_gh([issue(12, "Thing (R1.1)"), issue(14, "More (R1.1)")])
    out = h.sync()[1]
    assert len(entry(out, "R1.1")["issues"]) == 2 and entry(out, "R1.2")["rank"] != entry(first, "R1.2")["rank"]
    assert out["changes"] == [{"id": "R1.0", "from": None, "to": state("planned")}], out["changes"]


def test_changes_sort_numbers_as_numbers():
    h = Home(roadmap(item("R1.1")))
    h.sync()
    h.set_roadmap(roadmap(item("R1.10"), item("R1.1"), item("R1.9")))
    assert [c["id"] for c in h.sync()[1]["changes"]] == ["R1.9", "R1.10"]


def test_a_removed_item_is_not_a_change_and_comes_back_as_added():
    h = Home(roadmap(item("R1.1"), item("R1.9")))
    h.sync()
    h.set_roadmap(roadmap(item("R1.1")))
    out = h.sync()[1]
    assert out["missing"] == ["R1.9"] and out["changes"] == [], out
    h.set_roadmap(roadmap(item("R1.1"), item("R1.9")))
    out = h.sync()[1]
    assert out["changes"] == [{"id": "R1.9", "from": None, "to": {"status": "planned", "evidence": "none"}}], out


def test_previous_item_with_a_bad_status_or_evidence_halts():
    h = Home(roadmap(item("R1.1")))
    h.sync()
    good = json.loads(h.status.read_text(encoding="utf-8"))
    view_before, page_before = (h.conf / "ROADMAP.md").read_bytes(), (h.conf / "ROADMAP.html").read_bytes()
    cases = ({"status": None}, {"status": 3}, {"status": ["planned"]}, {"status": "<script>alert(1)</script>"},
             {"evidence": None}, {"evidence": "real-project verified"})
    for case in cases:
        bad = json.loads(json.dumps(good))
        for k, v in case.items():
            if v is None:
                del bad["items"][0][k]
            else:
                bad["items"][0][k] = v
        h.status.write_text(json.dumps(bad), encoding="utf-8")
        before = h.status.read_bytes()
        assert_halted(h, before, view_before, page_before)
        res = h.run()
        assert "Traceback" not in res.stderr and "is not a roadmap status file" in res.stderr, (case, res.stderr)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print("all passed")
