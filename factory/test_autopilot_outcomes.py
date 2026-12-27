"""The roadmap autopilot's self-grading and self-stop (RM-026, slices 1 and 2; reference/design/rm024-autopilot.md 4.7):
one outcome per issue it queued, from job records, GitHub and the 14-day grading, and the stop on three failures.

Run from anywhere: python factory/test_autopilot_outcomes.py
Needs Python only: `gh` is a stand-in, so there is no network, no GitHub access and no model call.
"""

import contextlib
import json
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_autopilot import DRY, ON, ZERO, factory_home, files, lines, load, put, said

GH = '''"""A stand-in for gh: it answers from gh.json beside it and logs each call to gh.log."""
import json, sys
from pathlib import Path
here, args = Path(__file__).parent, sys.argv[1:]
world = json.loads((here / "gh.json").read_text(encoding="utf-8"))
with (here / "gh.log").open("a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\\n")
if any(word in " ".join(args) for word in world["fail"]):
    sys.exit("HTTP 502")
if args[:2] == ["issue", "list"]:
    print(json.dumps(world["issues"]))
elif args[:2] == ["pr", "list"]:
    print(json.dumps([p for p in world["prs"] if p["mergedAt"]] if "--search" in args else world["prs"]))
elif args[:2] == ["issue", "view"]:
    print(json.dumps({"state": world["alert"]}))
elif args[:2] == ["issue", "create"]:
    print("https://example.invalid/issues/900")
elif args[:2] != ["issue", "comment"]:
    sys.exit("unexpected gh call")
'''


def ago(**time):
    return (datetime.now(timezone.utc) - timedelta(**time)).strftime("%Y-%m-%dT%H:%M:%SZ")


class World:
    """What GitHub and the job folders say about the issues the autopilot queued."""

    def __init__(self, conf):
        self.conf, self.jobs = conf, conf.parents[1] / "work" / "demo" / "jobs"
        self.issues, self.prs, self.queued, self.runs, self.fail, self.alert = {}, {}, [], 0, [], "OPEN"
        self.at, self.bar = conf.parents[2], False
        (self.at / "gh.py").write_text(GH, encoding="utf-8")
        os.environ["FACTORY_GH"] = f'"{Path(sys.executable).as_posix()}" "{(self.at / "gh.py").as_posix()}"'

    def queue(self, n, state="OPEN", item="RM-001"):
        self.queued.append({"issue": n, "item": item, "draft": f"D-2026-01-02-{n:03}"})
        if state:
            self.issues[n] = {"number": n, "title": f"Part {n} ({item}, slice {n})", "state": state}

    def pr(self, n, closes=None, merged=None, state=None, title="Add it", body=""):
        self.prs[n] = {"number": n, "title": title, "body": body, "mergedAt": merged,
                       "state": state or ("MERGED" if merged else "OPEN"),
                       "closingIssuesReferences": [{"number": closes}] if closes else []}

    def job(self, n, stage, pr=None, decision="ACCEPT", **fields):
        path = self.jobs / f"{n:03}-part" / "job.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"id": f"{n:03}-part", "issue": n, "stage": stage, "round": 1, "pr": pr,
                                    "intake": {"decision": decision}, **fields}), encoding="utf-8")

    def merged(self, n, days=20, verdict="clean", item="RM-001"):
        """Issue n, closed by PR n*10 days ago, and the later PR that gives it that verdict."""
        self.queue(n, "CLOSED", item)
        self.pr(n * 10, closes=n, merged=ago(days=days))
        if verdict == "hot-fixed":
            self.pr(n * 10 + 1, merged=ago(days=days - 2), title="Fix it", body=f"Follow-up of #{n * 10}")
        if verdict == "reverted":
            self.pr(n * 10 + 1, merged=ago(days=days - 2), title='Revert "Add it"', body=f"Reverts #{n * 10}")

    def step(self, clean=True):
        """One `factory run` with a sync of its own. Returns what the step printed."""
        self.runs += 1
        nonce = f"{self.runs:016x}"
        with (self.conf / "roadmap.runs.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": ago(), "origin": "run", "outcome": "ok", "run": nonce,
                                "mismatches": ZERO if clean else {**ZERO, "4": 1, "total": 1}}) + "\n")
        put(self.conf / "autopilot" / "queued.jsonl", *self.queued)
        (self.at / "gh.json").write_text(json.dumps({
            "issues": list(self.issues.values()), "prs": list(self.prs.values()), "fail": self.fail,
            "alert": self.alert}), encoding="utf-8")
        ap = load()
        if self.bar:  # test_autopilot.py proves the bar itself
            ap.bar = lambda: {"why": []}
        out, code = said(ap.step, 0, nonce, 0)
        assert code == 0, out
        return out

    def calls(self, *start):
        return [c for c in lines(self.at / "gh.log") if c[:len(start)] == list(start)]

    def row(self, step="grade"):
        return [r for r in lines(self.conf / "autopilot" / "runs.jsonl") if r["step"] == step][-1]

    def graded(self):
        """{issue: its outcome} as grades.jsonl has it now: the last row for an issue holds."""
        return {r["issue"]: r["outcome"] for r in lines(self.conf / "autopilot" / "grades.jsonl")}


@contextlib.contextmanager
def world(project=DRY):
    with factory_home(project) as conf:
        yield World(conf)


# ---- slice 1: outcomes -----------------------------------------------------


def test_every_outcome_of_the_table():
    with world() as w:
        w.queue(1)
        w.queue(2)
        w.job(2, "rejected", decision="REJECT")
        w.queue(3, "CLOSED")  # its job folder is gone; the event log still says how it ended
        put(w.jobs / "events.jsonl", {"job": "003-part", "issue": 3, "from": "intake", "to": "rejected"},
            {"at": ago(), "approval": "job-retry", "target": "003-part", "ok": True})
        w.queue(4, "CLOSED")
        w.queue(5)
        w.pr(50, closes=5, state="CLOSED")
        w.queue(6)
        w.pr(60, closes=6, state="CLOSED")
        w.pr(61, closes=6)
        w.merged(7, days=3)
        w.merged(8)
        w.merged(9, verdict="hot-fixed")
        w.merged(10, verdict="reverted")
        w.queue(11, state=None)  # deleted or moved: nobody can say it went well
        w.queue(12, "CLOSED")  # the operator merged the job's PR by hand, and it does not name the issue
        w.pr(120, merged=ago(days=15))
        w.job(12, "needs-human", pr=120)
        w.queue(13)
        w.job(13, "build")
        w.step()
        assert w.graded() == {
            2: "failure: intake-rejected", 3: "failure: intake-rejected", 4: "failure: closed-unmerged",
            5: "failure: closed-unmerged", 8: "ok: clean", 9: "ok: hot-fixed", 10: "failure: reverted",
            11: "failure: closed-unmerged", 12: "ok: clean"}, w.graded()
        row = w.row()
        assert (row["outcome"], row["pending"], row["ok"], row["failures"]) == ("ok", 4, 3, 6), row
        got = next(r for r in lines(w.conf / "autopilot" / "grades.jsonl") if r["issue"] == 10)
        assert (got["item"], got["draft"], got["pr"], got["grade"], got["by"], got["policy_id"]) == (
            "RM-001", "D-2026-01-02-010", 100, "reverted", [101], "c0.p0"), got


def test_the_jobs_own_pr_is_the_one_graded():
    with world() as w:
        w.merged(1, days=20, verdict="reverted")  # PR 10, the job's
        w.job(1, "merged", pr=10)
        w.pr(5, closes=1, merged=ago(days=30))  # an earlier PR that names the issue too, and is fine
        w.step()
        assert w.graded() == {1: "failure: reverted"} and lines(w.conf / "autopilot" / "grades.jsonl")[0]["pr"] == 10


def test_a_merge_is_pending_for_fourteen_days():
    for days, want in ((13.99, {}), (14.01, {1: "ok: clean"})):
        with world() as w:
            w.merged(1)
            w.pr(10, closes=1, merged=ago(days=days))
            w.step()
            assert w.graded() == want, days


def test_the_same_outcome_is_written_once():
    with world() as w:
        w.merged(1)
        w.queued.append(dict(w.queued[0]))  # a line crash repair wrote twice is still one issue
        w.step()
        w.step()
        assert len(lines(w.conf / "autopilot" / "grades.jsonl")) == 1 and w.row()["ok"] == 1


def test_no_verdict_three_runs_in_a_row_is_a_failure():
    with world() as w:
        w.merged(1)
        w.fail = ["--search"]
        for want in ({}, {}, {1: "failure: ungraded"}, {1: "failure: ungraded"}):
            w.step()
            assert w.graded() == want, w.row()
        w.fail = []
        w.step()
        assert w.graded() == {1: "ok: clean"}, "the verdict it got in the end"
    with world() as w:  # two misses, then a verdict: the count starts again for the next PR
        w.merged(1)
        w.fail = ["--search"]
        w.step()
        w.step()
        w.fail = []
        w.step()
        w.merged(2)
        w.fail = ["--search 20 "]
        w.step()
        assert w.graded() == {1: "ok: clean"} and w.row()["ungraded"] == [20], w.row()


def test_a_failed_read_is_a_failed_grade_row_and_nothing_is_graded():
    for word in ("issue list", "--json number,state"):
        with world() as w:
            w.merged(1)
            w.fail = [word]
            out = w.step()
            assert w.row()["outcome"] == "failed" and "grade: failed" in out and w.graded() == {}, (word, out)
    with world() as w:
        w.merged(1)
        (w.jobs / "001-part").mkdir()
        (w.jobs / "001-part" / "job.json").write_text("{", encoding="utf-8")
        w.step()
        assert w.row()["outcome"] == "failed" and w.graded() == {}, w.row()


def test_a_job_ledger_that_cannot_be_read_refuses_at_the_gate():
    for name in ("events.jsonl", "grading.jsonl"):
        with world() as w:
            w.merged(1)
            (w.jobs / name).write_text('{"pr": 1', encoding="utf-8")
            assert "refused: state" in w.step() and w.graded() == {}, name


def test_the_worse_verdict_wins_and_changes_the_row_in_place():
    with world() as w:
        for n in (1, 2, 3):
            w.merged(n)
        w.step()
        assert w.graded() == {1: "ok: clean", 2: "ok: clean", 3: "ok: clean"}
        put(w.jobs / "grading.jsonl", {"pr": 20, "grade": "reverted", "by": [77]}, {"pr": 30, "grade": "clean", "by": []})
        w.step()
        assert w.graded() == {1: "ok: clean", 2: "failure: reverted", 3: "ok: clean"}
        assert w.row()["window"] == [1, 2, 3], "in queue order, not in the order the outcomes came in"
        put(w.jobs / "grading.jsonl", {"pr": 20, "grade": "clean", "by": []})
        w.step()
        assert w.graded()[2] == "failure: reverted", "a revert once seen stays"


def test_a_late_revert_is_found_by_one_new_look_a_day():
    with world() as w:
        w.merged(1)
        w.step()
        searches = len(w.calls("pr", "list", "--state", "merged"))
        w.pr(99, merged=ago(hours=1), title='Revert "Add it"', body="Reverts #10")
        w.step()
        assert w.graded() == {1: "ok: clean"} and len(w.calls("pr", "list", "--state", "merged")) == searches == 1
        ledger = w.conf / "autopilot" / "runs.jsonl"
        put(ledger, *({**r, "time": ago(days=1)} for r in lines(ledger)))
        w.step()
        assert w.graded() == {1: "failure: reverted"}, w.row()


def test_nothing_queued_asks_github_nothing():
    with world() as w:
        w.step()
        assert w.row()["outcome"] == "ok" and w.calls() == [], w.row()


# ---- slice 2: the self-stop ------------------------------------------------


def stopped(w):
    path = w.conf / "autopilot" / "stopped.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def fails(w, *issues):
    """Issues whose jobs intake rejected: failures that need no grading."""
    for n in issues:
        w.queue(n)
        w.job(n, "rejected", decision="REJECT")


def approve(w):
    out, code = said(load().main, ["resume"])
    assert code == 0, out
    return said(load().main, ["resume", out.split()[-1]])


def test_three_failures_stop_it_and_two_do_not():
    with world() as w:
        fails(w, 1, 2)
        w.queue(3)
        w.step()
        assert not stopped(w) and w.row("gate")["outcome"] == "ok"
        fails(w, 4)
        out = w.step()
        doc = stopped(w)
        assert "autopilot: stopped: 3 of the last 3" in out and [r["issue"] for r in doc["rows"]] == [1, 2, 4], (out, doc)
        assert "refused: stopped" in w.step() and w.row("gate")["check"] == "stopped"


def test_the_window_is_the_last_ten_settled_in_queue_order():
    for between, stops in ((7, True), (8, False)):
        with world() as w:
            fails(w, 1, 2)
            for n in range(3, 3 + between):
                w.merged(n)
            w.merged(11, days=2)  # pending: it neither counts nor pushes a failure out
            fails(w, 12)
            w.step()
            assert bool(stopped(w)) is stops, (between, w.row())


def test_a_stop_files_one_issue_that_nothing_picks_up():
    with world() as w:
        fails(w, 1, 2, 3)
        w.step()
        (create,) = w.calls("issue", "create")
        title, body = create[create.index("--title") + 1], create[create.index("--body") + 1]
        assert title.startswith("Roadmap autopilot stopped: 3 of the last 3") and "--label" not in create, create
        assert all(f"| #{n} |" in body for n in (1, 2, 3)) and "intake-rejected" in body and "policy c0.p0" in body, body
        assert (w.conf / "autopilot" / "stopped-issue").read_text().strip() == "https://example.invalid/issues/900"
        w.step()
        assert len(w.calls("issue", "create")) == 1 and not w.calls("issue", "comment"), "one alert for one stop"
        assert approve(w)[1] == 0
        fails(w, 4, 5, 6)
        w.step()
        assert stopped(w) and len(w.calls("issue", "create")) == 1 and len(w.calls("issue", "comment")) == 1, w.calls()
        assert approve(w)[1] == 0
        w.alert = "CLOSED"
        fails(w, 7, 8, 9)
        w.step()
        assert len(w.calls("issue", "create")) == 2, "the operator closed the first one, so a new stop gets a new issue"


def test_it_stops_even_when_the_alert_fails_and_the_next_run_tries_again():
    with world() as w:
        fails(w, 1, 2, 3)
        w.fail = ["issue create"]
        w.step()
        assert stopped(w) and w.row("alert")["outcome"] == "failed", w.row("alert")
        w.fail = []
        assert "refused: stopped" in w.step() and w.row("alert")["outcome"] == "ok"
        w.step()
        assert len(w.calls("issue", "create")) == 2, "one that failed and one that worked"
        ledger = w.conf / "autopilot" / "runs.jsonl"  # as when the process died between the stop and its alert
        put(ledger, *(r for r in lines(ledger) if r["step"] != "alert"))
        w.step()
        assert w.row("alert")["outcome"] == "ok" and len(w.calls("issue", "comment")) == 1, w.calls()
    with world() as w:  # the denylist refuses the text: nothing is published, and it is still stopped
        (w.conf.parents[1] / "denylist.txt").write_text("autopilot stopped\n", encoding="utf-8")
        fails(w, 1, 2, 3)
        w.step()
        assert stopped(w) and w.row("alert")["outcome"] == "failed" and not w.calls("issue", "create")


def test_resume_needs_the_approval_of_what_it_shows():
    with world() as w:
        out, code = said(load().main, ["resume"])
        assert code == 1 and "not stopped" in out
        fails(w, 1, 2, 3)
        w.step()
        before = files(w.at)
        out, code = said(load().main, ["resume"])
        assert code == 0 and "3 of the last 3" in out and "#2" in out and files(w.at) == before, out
        given = out.split()[-1]
        assert said(load().main, ["resume", "0" * 16])[1] == 1 and stopped(w)
        path = w.conf / "autopilot" / "stopped.json"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace('"issue": 3', '"issue": 4'), encoding="utf-8")
        assert said(load().main, ["resume", given])[1] == 1 and stopped(w), "it is not what was shown any more"
        path.write_text(text, encoding="utf-8")
        assert said(load().main, ["resume", given])[1] == 0 and not stopped(w)
        assert w.row("resume")["position"] == 3, w.row("resume")


def test_resume_waits_for_a_running_step():
    with world() as w:
        fails(w, 1, 2, 3)
        w.step()
        ap = load()
        given = said(ap.main, ["resume"])[0].split()[-1]
        with open(w.conf / "autopilot" / "autopilot.lock", "w") as held:
            assert ap.proc.try_lock(held)
            t = threading.Thread(target=ap.resume, args=(given,))
            t.start()
            t.join(0.6)
            assert t.is_alive() and stopped(w)
        t.join(30)
        assert not stopped(w)


def test_after_a_resume_only_new_failures_count():
    for by_hand in (False, True):
        with world() as w:
            fails(w, 1, 2, 3)
            w.queue(4)  # still open when the operator resumes
            w.step()
            if by_hand:
                (w.conf / "autopilot" / "stopped.json").unlink()
            else:
                assert approve(w)[1] == 0
            w.step()
            assert not stopped(w) and w.row("gate")["outcome"] == "ok", "the failures the operator has seen"
            assert ("by hand" in (w.row("resume")["reason"] or "")) is by_hand, w.row("resume")
            w.job(4, "rejected", decision="REJECT")
            fails(w, 5)
            w.step()
            assert not stopped(w) and w.row()["window"] == [4, 5], w.row()
            fails(w, 6)
            w.step()
            assert [r["issue"] for r in stopped(w)["rows"]] == [4, 5, 6]


def test_a_seen_success_that_turns_into_a_revert_counts_again():
    with world() as w:
        fails(w, 1, 2, 3)
        w.merged(4)
        w.step()
        assert approve(w)[1] == 0
        fails(w, 5, 6)
        put(w.jobs / "grading.jsonl", {"pr": 40, "grade": "reverted", "by": [41]})
        w.step()
        assert [r["issue"] for r in stopped(w)["rows"]] == [4, 5, 6]


def test_a_seen_failure_that_reopens_and_fails_again_counts_again():
    with world() as w:
        for n in (1, 2, 3):
            w.queue(n, "CLOSED")
        w.step()
        assert approve(w)[1] == 0
        ledger = w.conf / "autopilot" / "runs.jsonl"  # the resume was a minute ago: rows are timed to the second
        put(ledger, *({**r, "time": ago(minutes=1)} for r in lines(ledger)))
        for n in (1, 2, 3):
            w.issues[n]["state"] = "OPEN"
        w.step()
        assert w.graded() == {1: "pending", 2: "pending", 3: "pending"} and w.row()["pending"] == 3, w.graded()
        assert "settled: 0 ok, 0 failed, 3 pending" in said(load().main, ["report"])[0]
        for n in (1, 2, 3):
            w.issues[n]["state"] = "CLOSED"
        w.step()
        assert stopped(w) and w.row()["window"] == [1, 2, 3], "the operator saw the first failure, not this one"


def test_an_unclean_sync_after_the_bar_stops_it():
    for project, met, stops in ((ON, True, True), (ON, False, False), (DRY, True, False)):
        with world(project) as w:
            w.bar = met
            w.step(clean=False)
            assert bool(stopped(w)) is stops, (project, met, w.row("gate"))
            if stops:
                assert "sync" in stopped(w)["reason"] and len(w.calls("issue", "create")) == 1
    with world(ON) as w:  # no line of this run's own: refused, and nothing is known to have drifted
        w.bar = True
        w.step()
        ap = load()
        ap.bar = lambda: {"why": []}
        said(ap.step, 0, "f" * 16, 0)
        assert w.row("gate")["check"] == "sync" and not stopped(w)


def test_grading_that_fails_three_runs_in_a_row_stops_it():
    with world() as w:
        w.merged(1)
        w.fail = ["issue list"]
        w.step()
        w.step()
        assert not stopped(w)
        w.step()
        assert "grade" in stopped(w)["reason"], stopped(w)
        assert approve(w)[1] == 0
        w.step()
        assert not stopped(w), "the count starts again"


def test_a_stop_file_nobody_can_read_still_stops_it():
    with world() as w:
        w.step()
        (w.conf / "autopilot" / "stopped.json").write_text("{", encoding="utf-8")
        assert "refused: stopped" in w.step()
        out, code = said(load().main, ["resume"])
        assert code == 1 and "by hand" in out, out


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
