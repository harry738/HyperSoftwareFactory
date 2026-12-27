"""The evidence ladder (RM-021, slice 4): the level a project has earned, computed from fixture logs written the way
`job`, `gate` and `run` write them. Anything missing, unreadable or out of place must give the lower level, and the
report must write nothing.

Run from anywhere: python factory/test_autonomy.py
Needs no git, Docker, network or model.
"""

import copy
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import autonomy  # noqa: E402
import proc  # noqa: E402
import round_record  # noqa: E402

DAY0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
NOW = DAY0 + timedelta(days=90)
FILES = {"events": "work/demo/jobs/events.jsonl", "grading": "work/demo/jobs/grading.jsonl",
         "posted": "work/demo/jobs/verdicts-posted.jsonl", "rehearsals": "work/demo/jobs/rollback-rehearsals.jsonl",
         "operator": "projects/demo/operator-record.jsonl", "revisions": "policy-revisions.jsonl"}


def at(day, hour=0):
    return (DAY0 + timedelta(days=day, hours=hour)).strftime("%Y-%m-%dT%H:%M:%SZ")


def checks_md(tail="1 failed", code=1, gate="FAIL", section="checks.sh", protected=(), **header):
    """A gate record as factory/bin/gate writes it."""
    return (round_record.gate_header({"GATE": gate, "COMMIT": "a" * 40, "CHECKS_SHA256": "b" * 64, **header})
            + f"## Summary\n- checks.sh failed with exit {code} in 5s\n- Protected paths: "
            + (f"changed: {', '.join(protected)}" if protected else "none changed") + "\n\n## Protected paths\n"
            + ("\n".join(f"- {p}" for p in protected) if protected else "None changed.")
            + f"\n\n## {section}\nExit {code} in 5s. Last 30 lines of checks.log:\n\n```\n{tail}\n```\n")


class Home:
    """A factory home for project demo: change the rows, then write() it."""

    def __init__(self, tmp, jobs=10, reviews=0, issues=0, missed=0, councils=0):
        self.path, self.folder = Path(tmp), Path(tmp) / "work" / "demo" / "jobs"
        self.config, self.central = {"autonomy": {"counts": True}}, {}
        self.revisions = [{"rev": 1, "time": at(0), "file": "projects/demo/config.json", "before": None,
                           "after": self.config}]
        self.events, self.grading, self.posted, self.rehearsals, self.operator = [], [], [], [], []
        for n in range(1, jobs + 1):
            self.job(n, {1: "seeded", 2: "changes", 3: "escalated"}.get(n, "clean"))
        self.operator.append({"at": at(1), "kind": "seeded", "job": "001-x", "expect_check": "factory/test_a.py",
                              "who": "op@host", "nonce": "n1"})
        for n in range(1, reviews + 1):
            self.review(n, [f"i{k}" for k in range(issues) if k % reviews == n - 1], missed=missed)
        for n in range(1, councils + 1):
            self.council(n)

    def move(self, job, day, hour, old, new, rnd, **more):
        self.events.append({"at": at(day, hour), "job": job, "issue": int(job[:3]), "from": old, "to": new,
                            "round": rnd, "cost_usd": 1.5, "risk": "low", "always_stop": [], "gate": "PASS",
                            "reviews": {"code": "PASS"}, "decision": None, "stopped_in": None,
                            "pr": 100 + int(job[:3]), **more})

    def file(self, job, name, text):
        path = self.folder / job / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def job(self, n, kind="clean"):
        """Job n on day n, from intake to a merge by the operator."""
        j, r = f"{n:03}-x", 1
        self.move(j, n, 0, None, "intake", 0, pr=None)
        self.move(j, n, 1, "intake", "spec", 0, pr=None)
        self.move(j, n, 2, "spec", "build", 1, pr=None)
        self.move(j, n, 3, "build", "gate", 1)
        if kind == "seeded":  # job logs the row that sends a job back in the round it starts, with no gate result
            self.file(j, "round-1/checks.md", checks_md("ran 3\ntest.sh: FAILED factory/test_a.py (exit 1)"))
            self.move(j, n, 4, "gate", "build", 2, gate=None, reviews={})
            self.move(j, n, 5, "build", "gate", 2)
            r = 2
        self.move(j, n, 6, "gate", "review", r)
        if kind == "changes":
            self.file(j, "round-1/review-code.md", f"VERDICT: CHANGES\nCOMMIT: {'a' * 40}\n\n## Summary\nno\n")
            self.move(j, n, 7, "review", "build", 2, gate=None, reviews={})
            r = 2
        self.move(j, n, 8, "review", "approve", r)
        self.move(j, n, 9, "approve", "needs-human", r, decision="ESCALATE" if kind == "escalated" else "APPROVE")
        self.move(j, n, 12, "needs-human", "merged", r)

    def review(self, n, ids, missed=0):
        """The operator's blind review of job n: written before the verdicts were posted, matched after."""
        row = {"job": f"{n:03}-x", "round": 1, "who": "op@host", "nonce": f"r{n}"}
        self.operator.append({"at": at(n, 8), "kind": "review", "decision": "merge", "commit": "a" * 40,
                              "issues": [{"id": i, "file": "a.py", "summary": "s"} for i in ids], **row})
        self.posted.append({"at": at(n, 9), "job": row["job"], "round": 1, "pr": 100 + n})
        self.operator.append({"at": at(n, 10), "kind": "match", **row, "issues": [
            {"id": i, "reviewers_found": int(i[1:]) >= missed} for i in ids]})

    def council(self, n, tally="MERGE", seats=("MERGE", "MERGE", "MERGE")):
        """Job n's shadow council as run records it: council.py reads the outcome from the merge that follows."""
        self.file(f"{n:03}-x", "council/round-1/record.json", json.dumps({
            "job": f"{n:03}-x", "round": 1, "started": at(n, 9), "skipped": None,
            "tally": {"position": tally}, "seats": {f"s{i}": {"r2": {"position": p}} for i, p in enumerate(seats)}}))

    def write(self):
        for path, data in (("projects/demo/config.json", self.config), ("config.json", self.central)):
            (self.path / path).parent.mkdir(parents=True, exist_ok=True)
            (self.path / path).write_text(json.dumps(data), encoding="utf-8")
        self.folder.mkdir(parents=True, exist_ok=True)
        for name, path in FILES.items():
            (self.path / path).write_text("".join(json.dumps(r) + "\n" for r in getattr(self, name)), encoding="utf-8",
                                          newline="\n")
        return self

    def report(self):
        return autonomy.report(self.write().path, "demo", NOW)

    def earned(self):
        got = self.report()
        assert got["earned"] == autonomy.earned(self.path, "demo", NOW), got
        return got["earned"]


def criterion(rep, cid):
    return next(c for level in rep["levels"].values() for c in level["criteria"] if c["id"] == cid)


def fresh(**kw):
    return Home(tempfile.mkdtemp(prefix="factory-autonomy-test-"), **kw)


def full():
    """A project with every first-half L3 proof."""
    h = fresh(jobs=20, reviews=20, issues=11, missed=1, councils=20)
    h.rehearsals = [{"at": at(30), "project": "demo", "result": "pass"}]
    return h


def one_match_short():
    """Every first-half L3 proof but the twentieth council match: job 021, which the operator never reviewed, is left to
    the test."""
    h = fresh(jobs=21, reviews=20, issues=11, missed=1, councils=19)
    h.rehearsals = [{"at": at(30), "project": "demo", "result": "pass"}]
    return h


def matches(h):
    rep = h.report()
    have = criterion(rep, "L3-a")["have"]
    assert rep["problems"] == [] and (rep["earned"] == "L3") == (have >= 20), (rep["earned"], have, rep["problems"])
    return have


def test_ten_counted_jobs_with_each_proof_earn_l1_and_nine_do_not():
    rep = fresh(jobs=10).report()
    assert (rep["earned"], rep["problems"], rep["levels"]["L1"]["met"]) == ("L1", [], True), rep
    a = criterion(rep, "L1-a")
    assert (a["need"], a["have"], a["evidence"][0], a["met"]) == (10, 10, "001-x", True), a
    assert criterion(rep, "L1-b")["evidence"] == [{"job": "001-x", "who": "op@host", "via": "factory record"}], rep
    assert criterion(rep, "L1-c")["evidence"] == ["002-x"] and criterion(rep, "L1-d")["evidence"] == ["003-x"], rep
    nine = fresh(jobs=9).report()
    assert nine["earned"] == "L0" and criterion(nine, "L1-a")["have"] == 9, nine
    assert criterion(nine, "L1-b")["met"] and not nine["levels"]["L1"]["met"], nine


def test_a_job_counts_once_and_only_when_it_ended_with_a_pr_after_counting_began():
    h = fresh(jobs=9)
    h.move("009-x", 9, 13, "merged", "merged", 1)  # a second terminal row is the same job
    h.move("010-x", 10, 0, None, "intake", 0, pr=None)
    h.move("010-x", 10, 1, "intake", "rejected", 0, pr=None)  # turned away at intake: no PR was closed
    h.move("011-x", 11, 0, "review", "approve", 1)  # not finished
    assert criterion(h.report(), "L1-a")["have"] == 9
    h.move("012-x", 12, 0, "needs-human", "rejected", 1)  # its PR was closed
    assert criterion(h.report(), "L1-a")["have"] == 10
    h.revisions[0]["time"] = at(5)  # counting began on day 5: the jobs that ended before it do not count
    assert criterion(h.report(), "L1-a")["have"] == 6 and h.earned() == "L0"
    h.revisions.append({**h.revisions[0], "rev": 2, "time": at(11)})  # another edit later on: it began with the first
    assert criterion(h.report(), "L1-a")["have"] == 6
    h.revisions.insert(0, {**h.revisions[0], "time": at(0), "after": {"autonomy": {"counts": False}}})
    assert criterion(h.report(), "L1-a")["have"] == 6, "an earlier revision that did not count the project"
    h.revisions[1]["time"] = at(5, 12)
    assert criterion(h.report(), "L1-a")["have"] == 5, "job 005 ended in that very second: nothing says it was after"


def test_only_counts_true_counts_a_project():
    for block in ({}, {"autonomy": {}}, {"autonomy": True}, *({"autonomy": {"counts": v}} for v in ("true", 1, None, [True]))):
        h = fresh()
        h.config = block
        rep = h.report()
        assert rep["earned"] == "L0" and criterion(rep, "L1-a")["have"] == 0, (block, rep)
    h = fresh()
    h.revisions = []  # nothing records when counting began
    assert h.earned() == "L0"
    h.revisions = [{**fresh().revisions[0], "file": "projects/other/config.json"}]
    assert h.earned() == "L0", "another project's revision"


def test_a_revision_written_by_record_policy_starts_the_count():
    h, now = fresh(), datetime.now(timezone.utc)
    h.write()
    (h.path / "policy-revisions.jsonl").unlink()
    want = proc.record_policy(h.path, "demo")
    assert autonomy.earned(h.path, "demo", now + timedelta(days=1)) == "L0", "every job ended before that revision"
    events = [{**e, "at": (now + timedelta(hours=1)).isoformat()} for e in h.events]
    (h.path / FILES["events"]).write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    rep = autonomy.report(h.path, "demo", now + timedelta(days=1))
    assert (rep["earned"], rep["policy_id"]) == ("L1", want), rep


def test_a_seed_counts_only_when_the_check_it_names_failed():
    h = fresh()
    seed = h.operator[0]
    h.operator = []
    assert h.earned() == "L0" and criterion(h.report(), "L1-b")["have"] == 0
    for wrong in ("factory/test_b.py", "", None, ["factory/test_a.py"]):
        h.operator = [{**seed, "expect_check": wrong}]
        rep = h.report()
        assert rep["earned"] == "L0" and criterion(rep, "L1-b")["missed"] == ["001-x"], (wrong, rep)
    h.operator = [{**seed, "job": "004-x"}]  # a counted job whose gate never failed
    assert h.earned() == "L0"
    for job in ("999-x", ["001-x"], None):  # no such counted job
        h.operator = [{**seed, "job": job}]
        assert h.earned() == "L0" and not criterion(h.report(), "L1-b").get("missed"), job
    h.operator = [seed]
    assert h.earned() == "L1"


def test_the_failed_check_comes_from_the_gate_record_not_from_what_a_test_prints():
    named = "test.sh: FAILED factory/test_a.py (exit 1)"
    cases = [(checks_md(named), {"checks.sh", "factory/test_a.py"}),
             (checks_md(named, gate="PASS", code=0), set()),
             (checks_md(f"{named}\nlint: failed"), {"checks.sh"}),  # not the last line: a test printed it
             (checks_md(named, code=2), {"checks.sh"}),  # another step failed after it
             (checks_md("npm ERR!", section="setup.sh"), {"setup.sh"}),
             (checks_md("ok", code=0, HOLDOUTS="FAIL (exit 1)"), {"holdouts"}),
             (checks_md("ok", code=0, protected=[".github/x.yml"]), {"protected_paths"}),
             # the record's own words, printed by a test: the log is quoted in the record, and is no part of it
             (checks_md("ran 3\n## Protected paths\n- a.yml\nFAIL"), {"checks.sh"}),
             (checks_md("```\n\n## Protected paths\n- a.yml\n\n## setup.sh\nExit 1 in 2s\n\n```\nFAIL"), {"checks.sh"}),
             (checks_md("## setup.sh\nExit 1 in 2s", code=0, protected=["a.yml"]), {"protected_paths"}),
             ("GATE: FAIL\nGATE: FAIL\n\n", set()), ("", set()),
             # setup.sh runs the project's code too, and checks.sh never ran: no test file failed
             (checks_md(named, section="setup.sh"), {"setup.sh"}),
             # holdouts and the mutation command run only once checks.sh was settled: a flake, or overridden by CI
             (checks_md(named, HOLDOUTS="FAIL (exit 1)"), {"holdouts"}),
             (checks_md(named, HOLDOUTS="PASS", MUTATION="40.0 (minimum 80)"), set()),
             (checks_md(named, MUTATION="40.0 (minimum 80)"), set()),
             (checks_md(named, HOLDOUTS="not run", MUTATION="not run (minimum 80)"), {"checks.sh", "factory/test_a.py"})]
    h = fresh()
    path = h.folder / "001-x" / "round-1" / "checks.md"
    for text, want in cases:
        for end in ("\n", "\r\n"):  # gate writes the second on Windows
            path.write_bytes(text.replace("\n", end).encode())
            assert autonomy.gate_failures(path) == want, (text, end, want)
    assert autonomy.gate_failures(h.folder / "none" / "checks.md") == set()
    source = (BIN / "gate").read_text(encoding="utf-8")  # the format those fixtures copy
    for line in ("## Protected paths\\n", '"None changed."', "\\n\\n## checks.sh\\nExit {code} in ",
                 "\\n\\n## setup.sh\\nExit {code} in ", "lines of {name}.log:\")", "lines of {name}-setup.log:\"",
                 "\\n\\n```\\n{tail}\\n```\\n", 'holdouts_line = "HOLDOUTS: " + ("not run"', "MUTATION: {'not run'"):
        assert line in source, f"factory/bin/gate no longer writes {line!r}"


def test_a_protected_files_name_does_not_write_the_gate_record():
    """git keeps a line break in a file's name, and gate writes the names unquoted, above its own section."""
    whole = "Exit 1 in 5s. Last 30 lines of checks.log:\n\n```\nran 3\n```"
    cases = [("\n\n## checks.sh\nExit 1 in 5s", {"protected_paths"}), ("\r## setup.sh\rExit 3 in 5s", {"protected_paths"}),
             ("\n- Protected paths: none changed\n\n## checks.sh\nExit 1 in 5s", {"protected_paths"}),
             # a whole section of its own: which of the two is gate's cannot be told
             (f"\n\n## checks.sh\n{whole}", set()), (f"\n\n## Protected paths\nNone changed.\n\n## checks.sh\n{whole}", set())]
    h = fresh()
    for name, want in cases:
        h.file("001-x", "round-1/checks.md", checks_md("all passed", code=0, protected=[f"A .github/x{name}"]))
        assert autonomy.gate_failures(h.folder / "001-x" / "round-1" / "checks.md") == want, (name, want)
        for expect in ("checks.sh", "setup.sh"):
            h.operator[0]["expect_check"] = expect
            rep = h.report()
            assert rep["earned"] == "L0" and criterion(rep, "L1-b")["missed"] == ["001-x"], (name, criterion(rep, "L1-b"))
    # gate's summary names other files of the branch too, such as the ones a property covers: no protected path changed
    note = "\n- Property p1: covers a.py\n\n## Protected paths\n- M .github/x\n\n, absent at the head\n- Protected paths:"
    h.file("001-x", "round-1/checks.md", checks_md().replace("\n- Protected paths:", note))
    assert autonomy.gate_failures(h.folder / "001-x" / "round-1" / "checks.md") == {"checks.sh"}
    h.file("001-x", "round-1/checks.md", checks_md(f"the log of a test:\n{checks_md()}"))
    assert autonomy.gate_failures(h.folder / "001-x" / "round-1" / "checks.md") == set(), "a whole record in the log"


def test_a_failed_gate_record_counts_only_with_the_row_that_logs_it():
    h = fresh()
    h.events = [e for e in h.events if e["job"] != "001-x"]
    h.move("001-x", 1, 0, None, "intake", 0)
    h.move("001-x", 1, 4, "build", "needs-human", 1, decision="ESCALATE", stopped_in="build")
    h.move("001-x", 1, 6, "needs-human", "rejected", 1)
    rep = h.report()
    assert rep["earned"] == "L0" and criterion(rep, "L1-b")["missed"] == ["001-x"], criterion(rep, "L1-b")


def test_a_seed_in_a_job_that_does_not_count_proves_nothing():
    h = fresh(jobs=11)
    h.revisions[0]["time"] = at(2)  # job 001, the seeded one, ended the day before
    rep = h.report()
    assert (criterion(rep, "L1-a")["have"], criterion(rep, "L1-b")["have"], rep["earned"]) == (10, 0, "L0"), rep["levels"]["L1"]
    assert criterion(rep, "L1-b")["missed"] == [], "nor is it a miss"


def test_a_seed_for_protected_paths_is_not_met_by_what_the_log_prints():
    h = fresh()
    h.operator[0]["expect_check"] = "protected_paths"
    h.file("001-x", "round-1/checks.md", checks_md("ran 3\n## Protected paths\n- a.yml\nFAIL"))
    rep = h.report()
    assert rep["earned"] == "L0" and criterion(rep, "L1-b")["missed"] == ["001-x"], criterion(rep, "L1-b")
    h.file("001-x", "round-1/checks.md", checks_md("ok", code=0, protected=["a.yml"]))
    assert h.earned() == "L1"


def test_a_gate_failure_in_the_last_round_counts_too():
    h = fresh()
    h.events = [e for e in h.events if e["job"] != "001-x"]
    h.move("001-x", 1, 0, None, "intake", 0)
    h.move("001-x", 1, 4, "gate", "council", 1, gate="FAIL", decision="ESCALATE")  # a shadow council sees it first
    h.move("001-x", 1, 5, "council", "needs-human", 1, gate="FAIL", decision="ESCALATE")
    h.move("001-x", 1, 6, "needs-human", "rejected", 1, gate="FAIL")
    assert h.earned() == "L1"


def test_changes_and_an_escalation_are_each_needed():
    h = fresh()
    (h.folder / "002-x" / "round-1" / "review-code.md").unlink()  # no record says CHANGES
    assert h.earned() == "L0" and criterion(h.report(), "L1-c")["have"] == 0
    h = fresh()
    for e in h.events:
        if e["job"] == "003-x" and e["decision"] == "ESCALATE":
            e["decision"] = "APPROVE"
    assert h.earned() == "L0" and criterion(h.report(), "L1-d")["have"] == 0
    # job writes ESCALATE itself when a limit stops a job or the rounds run out: nobody judged anything
    h.move("004-x", 4, 9, "approve", "needs-human", 1, decision="ESCALATE", stopped_in="approve")
    h.move("004-x", 4, 9, "gate", "needs-human", 3, decision="ESCALATE", gate="FAIL")
    # the rules found in an earlier round stay on the job: this time a failed gate stopped it, not they
    h.move("004-x", 4, 9, "gate", "needs-human", 3, always_stop=["the issue is labelled"], gate="FAIL")
    assert criterion(h.report(), "L1-d")["have"] == 0
    for stage in ("approve", "merging"):  # job checks the rules at both, the second time after the CI wait
        h.move("004-x", 4, 9, stage, "needs-human", 1, always_stop=["the issue is labelled"])
        rep = h.report()
        assert rep["earned"] == "L1" and criterion(rep, "L1-d")["evidence"] == ["004-x"], (stage, criterion(rep, "L1-d"))
        h.events.pop()


def test_a_changes_verdict_with_no_build_after_it_does_not_count():
    h = fresh()
    h.events = [e for e in h.events if e["job"] != "002-x"]
    h.move("002-x", 2, 0, None, "intake", 0)
    h.move("002-x", 2, 7, "review", "needs-human", 3, reviews={"code": "CHANGES"}, decision="ESCALATE")
    h.move("002-x", 2, 9, "needs-human", "rejected", 3, reviews={"code": "CHANGES"})
    assert criterion(h.report(), "L1-c")["have"] == 0
    h.events.pop()
    h.move("002-x", 2, 9, "needs-human", "build", 4, reviews={})
    h.move("002-x", 2, 10, "merging", "merged", 4)
    assert h.earned() == "L1"


def test_each_counted_job_is_logged_and_what_is_missing_says_so():
    h = fresh()
    h.grading = [{"at": at(20), "job": "003-x", "pr": 103, "grade": "clean", "operator_commits": 2}]
    rows = {r["job"]: r for r in h.report()["jobs"]}
    assert rows["003-x"] == {"job": "003-x", "cycle_hours": 12.0, "cost_usd": 1.5, "operator_commits": 2,
                             "grade": "clean", "escalations": ["approver"]}, rows["003-x"]
    assert rows["004-x"] == {"job": "004-x", "cycle_hours": 12.0, "cost_usd": 1.5, "operator_commits": None,
                             "grade": None, "escalations": []}, rows["004-x"]
    assert h.earned() == "L1", "missing data does not fail L1"


def test_l2_needs_twenty_blind_reviews_ten_issues_and_under_one_in_ten_missed():
    rep = fresh(jobs=20, reviews=20, issues=11, missed=1).report()
    assert rep["earned"] == "L2", rep
    assert (criterion(rep, "L2-a")["have"], criterion(rep, "L2-b")["have"], criterion(rep, "L2-c")["have"]) == (
        20, 11, "1 of 11"), rep["levels"]["L2"]
    assert criterion(rep, "L2-a")["evidence"][0] == {"job": "001-x", "who": "op@host", "via": "factory record"}
    for case in (dict(issues=10, missed=1), dict(issues=9, missed=0), dict(issues=0)):
        assert fresh(**{"jobs": 20, "reviews": 20, **case}).earned() == "L1", case
    assert fresh(jobs=20, reviews=19, issues=11).earned() == "L1"
    h = fresh(jobs=20, reviews=20, issues=11)
    h.operator = [o for o in h.operator if o["kind"] != "seeded"]
    rep = h.report()
    assert rep["earned"] == "L0" and not rep["levels"]["L2"]["met"], "L2 without L1 is nothing"


def test_a_review_that_was_not_blind_or_not_whole_does_not_count():
    def broken(change):
        h = fresh(jobs=20, reviews=20, issues=11)
        change(h, next(o for o in h.operator if o["kind"] == "review" and o["job"] == "020-x"))
        rep = h.report()
        assert rep["earned"] == "L1" and criterion(rep, "L2-a")["have"] == 19, criterion(rep, "L2-a")

    broken(lambda h, o: o.update(at=at(20, 9)))  # the same second the verdicts were posted
    broken(lambda h, o: h.posted.pop())  # nothing shows when they were posted
    broken(lambda h, o: h.posted.append({**h.posted[-1], "at": at(20, 7)}))  # posted twice: the first time counts
    broken(lambda h, o: (o.update(at=at(20, 10)), h.posted.append({**h.posted[-1], "at": at(20, 11)})))  # in either order
    broken(lambda h, o: o.update(round=2))


def test_reviews_and_councils_of_jobs_that_do_not_count_prove_nothing():
    h = full()
    h.job(21)  # so that 20 jobs still count
    h.events = [e for e in h.events if e["job"] != "020-x" or e["to"] != "merged"]
    rep = h.report()
    assert criterion(rep, "L1-a")["have"] == 20 and rep["problems"] == [], rep
    assert (criterion(rep, "L2-a")["have"], criterion(rep, "L3-a")["have"], rep["earned"]) == (19, 19, "L1"), rep["levels"]


def test_an_operator_or_posting_row_that_cannot_be_used_is_a_problem():
    """It may hold the very answer that lowers the level, so it is named and never passed over."""
    h = full()
    operator, posted = h.operator, h.posted

    def broken(change, name="operator-record.jsonl"):
        h.operator, h.posted = copy.deepcopy(operator), copy.deepcopy(posted)
        change(h, *(next(o for o in h.operator if o["kind"] == kind and o["job"] == "020-x") for kind in ("review", "match")))
        rep = h.report()
        assert rep["earned"] == "L0" and [p for p in rep["problems"] if p.startswith(f"{name}:")], (rep["earned"], rep["problems"])

    for bad in ("yes", None, "escalate", ["merge"], {"x": 1}, True):
        broken(lambda h, review, match: review.update(decision=bad))
    for bad in (True, None, "1", 1.0, [1]):
        broken(lambda h, review, match: review.update(round=bad))
        broken(lambda h, review, match: match.update(round=bad))
        broken(lambda h, review, match: h.posted[-1].update(round=bad), "verdicts-posted.jsonl")
    for bad in (None, ["020-x"], 20):
        broken(lambda h, review, match: review.update(job=bad))
        broken(lambda h, review, match: h.posted[-1].update(job=bad), "verdicts-posted.jsonl")
    for bad in (None, {}, [{"summary": "no id"}], [{"id": ""}], [{"id": 5}], ["i1"]):
        broken(lambda h, review, match: review.update(issues=bad))
        broken(lambda h, review, match: match.update(issues=bad))
    for bad in ("reviwe", None, ["review"]):
        broken(lambda h, review, match: review.update(kind=bad))
    for stray in ("020-y", "\0"):  # a job the event log never saw: whose answer is this?
        broken(lambda h, review, match: review.update(job=stray), "events.jsonl")
        broken(lambda h, review, match: match.update(job=stray), "events.jsonl")
        broken(lambda h, review, match: h.posted[-1].update(job=stray), "events.jsonl")


def test_a_council_with_no_decision_never_matches_an_operator_row_with_none():
    h = one_match_short()
    h.file("021-x", "council/round-1/record.json", json.dumps({
        "job": "021-x", "round": 1, "started": at(21, 9), "seats": {"s0": {"r2": {"position": "MERGE"}}}}))
    assert matches(h) == 19
    h.operator.append({"at": at(21, 8), "kind": "review", "job": "021-x", "round": 1, "issues": [], "nonce": "z"})
    assert h.earned() == "L0"


def test_an_issue_with_no_match_after_the_verdicts_counts_as_missed():
    def missed(change):
        h = fresh(jobs=20, reviews=20, issues=11)
        change(h, next(o for o in h.operator if o["kind"] == "match" and o["job"] == "001-x"))
        got = criterion(h.report(), "L2-c")
        return got["have"], got["met"]

    assert missed(lambda h, o: None) == ("0 of 11", True)
    assert missed(lambda h, o: h.operator.remove(o)) == ("1 of 11", True)
    assert missed(lambda h, o: o.update(at=at(1, 8))) == ("1 of 11", True), "written before the verdicts were posted"
    assert missed(lambda h, o: o.update(at=at(1, 9))) == ("0 of 11", True), "they show from that second on"
    assert missed(lambda h, o: o["issues"][0].update(reviewers_found="true")) == ("1 of 11", True)
    assert missed(lambda h, o: h.operator.append({**o, "issues": [{"id": "i0", "reviewers_found": False}]})) == (
        "1 of 11", True), "two answers for one issue: the worse one"
    # the same issue id listed twice is one issue
    assert missed(lambda h, o: h.operator[1]["issues"].append(h.operator[1]["issues"][0])) == ("0 of 11", True)


def test_hand_edited_operator_rows_are_shown_as_such():
    h = fresh()
    del h.operator[0]["nonce"]
    assert criterion(h.report(), "L1-b")["evidence"] == [{"job": "001-x", "who": "op@host", "via": "hand edit"}]


def test_the_report_shows_who_wrote_every_operator_row_it_counts():
    h = full()
    signed = {"job": "020-x", "who": "op@host", "via": "factory record"}
    rep = h.report()
    assert signed in criterion(rep, "L2-c")["matches"] and signed in criterion(rep, "L3-a")["reviews"], rep["levels"]
    for o in h.operator:
        if o["kind"] in ("review", "match") and o["job"] == "020-x":
            del o["nonce"]
            o["who"] = "somebody"
    rep, typed = h.report(), {"job": "020-x", "who": "somebody", "via": "hand edit"}
    assert rep["earned"] == "L3"
    for cid, key in (("L2-a", "evidence"), ("L2-c", "matches"), ("L3-a", "reviews")):
        rows = criterion(rep, cid)[key]
        assert len(rows) == 20 and typed in rows and signed not in rows, (cid, rows)
    # two rows about one job: one job, and both writers
    h.operator += [{**o, "who": "op2@host"} for o in h.operator if o["job"] in ("001-x", "020-x")]
    rep = h.report()
    for cid, key in (("L1-b", "evidence"), ("L2-a", "evidence"), ("L2-c", "matches"), ("L3-a", "reviews")):
        assert {"op2@host"} < {r["who"] for r in criterion(rep, cid)[key]}, (cid, criterion(rep, cid))
    assert (criterion(rep, "L1-b")["have"], criterion(rep, "L2-a")["have"]) == (1, 20)


def test_l3_needs_twenty_council_matches_and_a_rehearsed_rollback():
    rep = full().report()
    assert rep["earned"] == "L3" and criterion(rep, "L3-a")["have"] == 20, rep["levels"]["L3"]
    h = full()
    for rows in ([], [{"at": at(30), "project": "demo", "result": "fail"}],
                 [{"at": at(30), "project": "other", "result": "pass"}],
                 [{"at": at(30), "result": "pass"}]):  # it does not say whose rollback it was
        h.rehearsals = rows
        assert h.earned() == "L2", rows
    h = full()
    h.grading = [{"at": at(20), "job": "001-x", "pr": 101, "grade": "reverted"}]
    assert h.earned() == "L3", "earned never looks at merges: an escape is the allowance's to count"


def test_a_closed_job_matches_a_council_that_said_changes_and_no_other():
    split = ("MERGE", "REWRITE", "ESCALATE")  # no majority: run tallies it as ESCALATE
    for tally, seats, want in (("REWRITE", ("REWRITE",) * 3, 20), ("ESCALATE", ("ESCALATE",) * 3, 19),
                               ("ESCALATE", split, 19), ("MERGE", ("MERGE",) * 3, 19)):
        h = one_match_short()
        h.events[-1]["to"] = "rejected"
        h.council(21, tally, seats)
        assert matches(h) == want, (tally, seats)
    h = one_match_short()
    h.council(21, "ESCALATE", split)
    assert matches(h) == 19, "nor does no majority match a merge"
    h.council(21)
    assert matches(h) == 20


def test_feedback_after_a_council_means_changes_and_unknown_feedback_matches_nothing():
    def job21(feedback, first="MERGE"):
        """Job 021: a council, a person's or the factory's feedback, a second council, a merge."""
        h = one_match_short()
        h.events.pop()
        h.move("021-x", 21, 12, "needs-human", "build", 2)
        h.move("021-x", 21, 20, "needs-human", "merged", 2)
        h.council(21, first, (first,) * 3)
        h.file("021-x", "council/round-2/record.json", json.dumps({
            "job": "021-x", "round": 2, "started": at(21, 15), "tally": {"position": "MERGE"},
            "seats": {"s0": {"r2": {"position": "MERGE"}}}}))
        if feedback is not None:
            h.file("021-x", "feedback-1.md", feedback)
            stamp = (DAY0 + timedelta(days=21, hours=11)).timestamp()  # job writes it just before it logs the row
            os.utime(h.folder / "021-x" / "feedback-1.md", (stamp, stamp))
        return h

    person = "# Feedback 1\n\nFrom @op after the job stopped for a person.\n\nNo.\n"
    assert matches(job21(person)) == 19, "the first council said MERGE"
    assert matches(job21(person, "REWRITE")) == 20
    assert matches(job21(None)) == 19, "the file is gone, the row back to build is still there"
    assert matches(job21(None, "undecided")) == 19, "nor does a council that said no more than that"
    for torn in ("", "# Feedback 1\n", "# Feedback 1\n\nNo.\n"):
        assert matches(job21(torn)) == 19, "nothing in it says whose it was"
    ci = "# Feedback 1\n\nFrom CI on the pull request after the job stopped for a person.\n\nCI failed.\n"
    assert matches(job21(ci)) == 20, "not the operator's: the merge is what they decided"


def test_a_council_that_did_not_match_the_operator_does_not_count():
    def after(change):
        h = full()
        change(h)
        return matches(h)

    assert after(lambda h: h.council(20, "ESCALATE", ("ESCALATE",) * 3)) == 19
    assert after(lambda h: h.council(20, "MERGE", ("MERGE", "MERGE", "INVALID"))) == 19, "a seat gave no answer"
    assert after(lambda h: h.council(20, "MERGE", ())) == 19
    assert after(lambda h: h.file("020-x", "council/round-1/record.json", "{")) == 19
    assert after(lambda h: h.file("020-x", "council/round-2/record.json", "{")) == 19, "an unreadable one may disagree"
    assert after(lambda h: h.file("020-x", "council/round-2/packet.md", "x")) == 19, "and so may one with no record"
    skipped = json.dumps({"job": "020-x", "round": 2, "started": at(20, 10), "skipped": "no budget", "seats": {}})
    assert after(lambda h: h.file("020-x", "council/round-2/record.json", skipped)) == 20, "it never sat"
    assert after(lambda h: h.file("020-x", "council/round-1/record.json", skipped)) == 19, "and proves nothing alone"

    def record(h, name="council/round-2/record.json", **fields):
        h.file("020-x", name, json.dumps({
            "job": "020-x", "round": 2, "started": at(20, 10), "tally": {"position": "REWRITE"},
            "seats": {"s0": {"r2": {"position": "REWRITE"}}}, **fields}))

    assert after(lambda h: record(h, skipped="no budget")) == 19, "it says it never sat, and it has a tally"
    for job in ("\0", "..", "../../../elsewhere"):  # a record that names a job of its own is in the wrong folder
        assert after(lambda h: record(h, job=job)) == 19, job

    def no_round(h):
        h.operator[[o["kind"] == "review" and o["job"] == "020-x" for o in h.operator].index(True)]["decision"] = "changes"
        record(h, "council/round-1/record.json", round=None, started=at(20, 9), tally={"position": "MERGE"},
               seats={"s0": {"r2": {"position": "MERGE"}}})

    assert after(no_round) == 19, "nobody can tell which of the operator's reviews it is held against"
    # the operator's own review of that round outranks what happened to the job later
    review = {"at": at(20, 8), "kind": "review", "job": "020-x", "round": 1, "decision": "changes", "issues": [],
              "who": "op@host", "nonce": "z"}
    assert after(lambda h: h.operator.append(review)) == 19

    def changes(h, tally):
        next(o for o in h.operator if o["kind"] == "review" and o["job"] == "020-x")["decision"] = "changes"
        h.council(20, tally, (tally,) * 3)

    assert after(lambda h: changes(h, "REWRITE")) == 20
    assert after(lambda h: changes(h, "ESCALATE")) == 19
    # a second council on the same job that went against the operator: the job no longer matches
    assert after(record) == 19


def test_council_records_of_the_wrong_shape_are_a_problem_not_a_crash():
    h = full()
    h.file("020-x", "council/round-1/record.json", json.dumps({"started": at(20, 9), "seats": ["MERGE"]}))
    rep = h.report()
    assert rep["earned"] == "L0" and any("council" in p for p in rep["problems"]), rep["problems"]
    h = full()
    h.central = {"council": {"decision_days": "soon"}}
    assert h.earned() == "L0"


def test_a_corrupt_line_makes_earned_l0_and_is_named():
    h = full()
    assert h.earned() == "L3"
    for name, path in FILES.items():
        good, n = (h.path / path).read_bytes(), len(getattr(h, name)) + 1
        for bad in (b'{"at": "2026-01-02T00:0', b"[1, 2]", b"\xff\xfe{}", b"[" * 100000,
                    *(b'{"at": "2026-01-02T00:00:00Z", "n": %s}' % n for n in (b"NaN", b"-Infinity", b"1e999"))):
            (h.path / path).write_bytes(good + bad + b"\n")
            rep = autonomy.report(h.path, "demo", NOW)
            (h.path / path).write_bytes(good)
            assert rep["earned"] == "L0" and not any(lv["met"] for lv in rep["levels"].values()), (name, rep["levels"])
            assert any(p.startswith(f"{Path(path).name}:{n}:") for p in rep["problems"]), (name, bad[:20], rep["problems"])


def test_a_row_with_no_time_or_from_the_future_is_a_problem():
    rows = {"operator": {"kind": "ack", "pr": 1, "root_cause": "x"}, "posted": {"job": "001-x", "round": 1},
            "events": {"job": "001-x", "type": "mcp"}, "grading": {"job": "001-x", "pr": 101, "grade": "clean"},
            "rehearsals": {"project": "demo", "result": "pass"}}
    h = full()
    assert h.earned() == "L3"
    for name, row in rows.items():
        good = (h.path / FILES[name]).read_bytes()
        for stamp in (None, "yesterday", "2026-01-02T00:00:00", at(91), "2099-01-01T00:00:00Z"):
            (h.path / FILES[name]).write_bytes(good + json.dumps({"at": stamp, **row}).encode() + b"\n")
            rep = autonomy.report(h.path, "demo", NOW)
            assert rep["earned"] == "L0" and [p.partition(":")[0] for p in rep["problems"]] == [Path(FILES[name]).name], (
                name, stamp, rep["problems"])
        (h.path / FILES[name]).write_bytes(good)
    for ahead, want in ((30, "L3"), (120, "L0")):  # a job may log a row while the report runs
        h.events.append({"at": (NOW + timedelta(seconds=ahead)).isoformat(), "job": "001-x", "type": "mcp"})
        assert h.earned() == want, ahead


def test_events_from_the_future_earn_nothing():
    h = fresh()
    for e in h.events:
        e["at"] = e["at"].replace("2026", "2099")
    rep = h.report()
    assert rep["earned"] == "L0" and criterion(rep, "L1-a")["have"] == 0 and rep["problems"], rep


def test_the_report_is_json_a_browser_reads():
    for name, row, key in (("events", {"job": "004-x"}, "cost_usd"), ("grading", {"job": "004-x", "pr": 104}, "operator_commits")):
        for bad in (float("nan"), float("inf")):
            h = fresh()
            h.grading = [{"at": at(20), "job": "004-x", "pr": 104, "grade": "clean", "operator_commits": 1}]
            next(r for r in reversed(getattr(h, name)) if r["job"] == row["job"])[key] = bad
            rep = h.report()
            json.dumps(rep, allow_nan=False)
            assert rep["earned"] == "L0" and len(rep["problems"]) == 1, (name, bad, rep["problems"])


def test_a_job_id_that_is_not_a_folder_name_is_a_problem_and_proves_nothing():
    for stray in ("../../../elsewhere/j1", "/elsewhere/j1", "..", "a/b", "a\\b", "\0", "", None, 7, ["001-x"]):
        h = fresh()
        (h.path / "elsewhere").mkdir()
        (h.folder / "001-x").rename(h.path / "elsewhere" / "j1")  # a true gate record, outside the jobs folder
        stray = str(h.path) + stray if stray == "/elsewhere/j1" else stray
        for row in h.events + h.operator:
            if row["job"] == "001-x":
                row["job"] = stray
        rep = h.report()
        assert criterion(rep, "L1-b")["have"] == 0 and criterion(rep, "L1-a")["have"] == 9, (stray, rep["levels"]["L1"])
        assert rep["earned"] == "L0" and any(p.startswith("events.jsonl:") for p in rep["problems"]), (stray, rep["problems"])
    for name, bad in (("to", None), ("to", ["merged"]), ("type", None), ("type", ""), ("type", ["mcp"])):
        h = fresh(jobs=11)
        h.events[-1][name] = bad  # a stage change that no longer says so: the ten other jobs are not enough
        rep = h.report()
        assert rep["earned"] == "L0" and rep["problems"][0].startswith("events.jsonl:"), (name, bad, rep["problems"])
    for half in ({"job": "001-x"}, {"to": "merged"}):  # a stage change that names no stage, or no job
        h = fresh()
        h.events.append({"at": at(5), **half})
        rep = h.report()
        assert rep["earned"] == "L0" and rep["problems"][0].startswith("events.jsonl:"), (half, rep["problems"])
    h = fresh()
    h.events.append({"at": at(5), "approval": "resume", "target": "x", "hash": "0" * 64, "ok": True})
    assert h.earned() == "L1", "proc.approved logs a check with no type and no job"


def test_an_unreadable_config_or_home_is_l0():
    h = full()
    h.write()
    for path in ("projects/demo/config.json", "config.json"):
        text = (h.path / path).read_text()
        (h.path / path).write_text("[]")
        rep = autonomy.report(h.path, "demo", NOW)
        assert rep["earned"] == "L0" and rep["problems"], path
        (h.path / path).write_text(text)
    assert autonomy.earned(h.path, "demo", NOW) == "L3"
    for project in ("../demo", "", "other", None):
        assert autonomy.earned(h.path, project, NOW) == "L0", project
    assert autonomy.earned(h.path / "none", "demo", NOW) == "L0"
    (h.path / FILES["events"]).unlink()
    (h.path / FILES["events"]).mkdir()  # there, but not a file
    rep = autonomy.report(h.path, "demo", NOW)
    assert rep["earned"] == "L0" and rep["problems"], rep


def test_the_report_writes_nothing_and_names_what_it_read():
    h = full().write()
    before = {p: p.read_bytes() for p in h.path.rglob("*") if p.is_file()}
    rep = autonomy.report(h.path, "demo", NOW)
    assert before == {p: p.read_bytes() for p in h.path.rglob("*") if p.is_file()}, "the report changed the home"
    assert (rep["version"], rep["project"], rep["computed_at"]) == (1, "demo", at(90)), rep
    assert set(rep["inputs"]) == {Path(p).name for p in FILES.values()}, rep["inputs"]
    assert all(len(v) == 64 for v in rep["inputs"].values()), rep["inputs"]
    json.dumps(rep)
    (h.path / FILES["posted"]).unlink()
    assert autonomy.report(h.path, "demo", NOW)["inputs"]["verdicts-posted.jsonl"] is None


def test_lowest_reads_an_unknown_level_as_l0():
    assert autonomy.lowest("L3", "L3-probation", "L4") == "L3-probation"
    assert autonomy.lowest("L3", "L2") == "L2" and autonomy.lowest("L3") == "L3"
    for bad in (None, "l3", "L5", 3, ["L3"], ""):
        assert autonomy.lowest("L3", bad) == "L0", bad
    assert autonomy.lowest() == "L0"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
