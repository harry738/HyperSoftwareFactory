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
made = here / "made.json"  # the alerts filed so far
alerts = json.loads(made.read_text(encoding="utf-8")) if made.exists() else []
if args[:2] == ["issue", "list"] and "--author" in args:
    assert args[args.index("--author") + 1] == "@me" and args[args.index("--state") + 1] == "open"
    print(json.dumps(alerts if world["alert"] == "OPEN" else []))
elif args[:2] == ["issue", "list"]:
    print(json.dumps(world["issues"]))
elif args[:2] == ["pr", "list"]:
    print(json.dumps([p for p in world["prs"] if p["mergedAt"]] if "--search" in args else world["prs"]))

elif args[:2] == ["issue", "create"]:
    alerts.append({"title": args[args.index("--title") + 1], "url": f"https://example.invalid/issues/{900 + len(alerts)}"})
    made.write_text(json.dumps(alerts), encoding="utf-8")
    print(alerts[-1]["url"])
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
        self.at, self.bar, self.tweak = conf.parents[2], False, lambda ap: None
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

    def step(self, clean=True, **sync):
        """One `factory run` with a sync of its own, its line changed by `sync`. Returns what the step printed."""
        self.runs += 1
        nonce = f"{self.runs:016x}"
        with (self.conf / "roadmap.runs.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": ago(), "origin": "run", "outcome": "ok", "run": nonce,
                                "mismatches": ZERO if clean else {**ZERO, "4": 1, "total": 1}, **sync}) + "\n")
        put(self.conf / "autopilot" / "queued.jsonl", *self.queued)
        (self.at / "gh.json").write_text(json.dumps({
            "issues": list(self.issues.values()), "prs": list(self.prs.values()), "fail": self.fail,
            "alert": self.alert}), encoding="utf-8")
        ap = load()
        if self.bar:  # test_autopilot.py proves the bar itself
            ap.bar = lambda: {"why": []}
        self.tweak(ap)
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
        w.job(5, "needs-human", pr=50)
        w.pr(50, closes=5, state="CLOSED")
        w.queue(6)
        w.job(6, "ci", pr=61)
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
        w.queue(14)  # either sign of a rejection is one
        w.job(14, "needs-info", decision="REJECT")
        w.queue(15)
        w.job(15, "rejected")
        w.step()
        assert w.graded() == {
            2: "failure: intake-rejected", 3: "failure: intake-rejected", 4: "failure: closed-unmerged",
            5: "failure: closed-unmerged", 8: "ok: clean", 9: "ok: hot-fixed", 10: "failure: reverted",
            11: "failure: closed-unmerged", 12: "ok: clean", 14: "failure: intake-rejected",
            15: "failure: intake-rejected"}, w.graded()
        row = w.row()
        assert (row["outcome"], row["pending"], row["ok"], row["failures"]) == ("ok", 4, 3, 8), row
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


def test_a_strangers_pr_neither_makes_nor_hides_a_failure():
    with world() as w:  # anyone can open and close a PR whose text says it closes an issue
        for n in (1, 2, 3):
            w.queue(n)
            w.job(n, "build")
            w.pr(n * 10, closes=n, state="CLOSED", title="spam")
        w.queue(4)  # no job yet
        w.pr(40, closes=4, state="CLOSED")
        w.step()
        assert w.graded() == {} and w.row()["pending"] == 4 and not stopped(w), w.graded()
        for n in (1, 2, 3):  # now the jobs' own PRs are closed, and a stranger opens one that names the issue
            w.job(n, "needs-human", pr=n * 10 + 1)
            w.pr(n * 10 + 1, closes=n, state="CLOSED")
            w.pr(n * 10 + 2, closes=n)
        w.step()
        assert w.graded() == dict.fromkeys((1, 2, 3), "failure: closed-unmerged") and stopped(w), w.graded()


def test_a_job_whose_folder_is_gone_keeps_the_pr_its_events_name():
    with world() as w:
        for n, state in ((1, None), (2, "CLOSED")):
            w.queue(n, "OPEN" if state else "CLOSED")
            w.pr(n * 10, merged=None if state else ago(days=15), state=state)  # it does not name the issue
        put(w.jobs / "events.jsonl", *({"job": f"{n:03}-part", "issue": n, "from": "x", "to": to, "pr": pr}
                                       for n in (1, 2) for to, pr in (("build", None), ("needs-human", n * 10))))
        w.step()
        assert w.graded() == {1: "ok: clean", 2: "failure: closed-unmerged"}, w.graded()
        w.queue(2)
        w.job(2, "build")  # a new job of the same issue, with no PR of its own yet
        w.queued.pop()
        w.step()
        assert w.graded()[2] == "pending", w.graded()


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


def test_only_misses_in_a_row_count():
    with world():
        ap = load()
        miss, hit = ({"step": "grade", "outcome": "ok", "ungraded": u} for u in ([10], [20]))
        failed, gate = {"step": "grade", "outcome": "failed"}, {"step": "gate", "outcome": "ok"}
        for runs, want in (([miss, miss, hit, miss], 1), ([miss, miss, hit], 0), ([hit, miss, gate, failed, miss, gate], 2),
                           ([miss] * 3, 3), ([], 0)):
            assert ap.missed(runs, 10) == want, runs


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
    for name, bad in (("grading.jsonl", ('{"pr": 1', '{"pr": [1]}', '{"pr": 1, "by": 2}')), ("events.jsonl", (
            '{"pr": 1', '{"pr": [1]}', '{"issue": [1], "to": "x"}', '{"to": ["x"]}', '{"job": {}, "to": "x"}',
            '{"to": "x", "cost_usd": "1"}', '{"to": "x", "cost_usd": 1e999}', '{"to": "x", "minutes": [1]}'))):
        with world() as w:
            w.merged(1)
            for text in bad:
                (w.jobs / name).write_text(text, encoding="utf-8")
                assert "refused: state" in w.step() and w.graded() == {}, (name, text)
                out, code = said(load().main, ["report"])
                assert name == "grading.jsonl" or code == 1 and "events.jsonl line 1" in out, (text, out)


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


def test_a_late_revert_is_found_on_the_next_run_with_no_new_search():
    with world() as w:
        w.merged(1)
        w.step()
        searches = len(w.calls("pr", "list", "--state", "merged"))
        w.pr(97, title='Revert "Add it"', body="Reverts #10")  # not merged
        w.pr(98, merged=ago(hours=1), title='Revert "Other"', body="Reverts #100 and other/repo#10")
        w.step()
        assert w.graded() == {1: "ok: clean"}, w.graded()
        w.pr(99, merged=ago(hours=1), title='Revert "Add it"', body="Reverts #10")
        w.step()
        assert w.graded() == {1: "failure: reverted"}, w.row()
        assert lines(w.conf / "autopilot" / "grades.jsonl")[-1]["by"] == [99]
        assert len(w.calls("pr", "list", "--state", "merged")) == searches == 1
        w.prs.pop(99)
        w.step()
        assert w.graded() == {1: "failure: reverted"}, "a revert once seen stays"


def test_a_revert_in_the_list_counts_though_the_grading_fails():
    with world() as w:
        w.merged(1, verdict="reverted")
        w.fail = ["--search"]
        w.step()
        assert w.graded() == {1: "failure: reverted"} and w.row()["ungraded"] == [], w.row()


def test_a_late_revert_is_found_however_old_the_merge_is():
    with world() as w:
        for n in range(1, 13):
            w.merged(n)
        w.step()
        assert w.row()["window"] == list(range(3, 13)), w.row()
        w.pr(199, merged=ago(hours=1), title='Revert "Add it"', body="Reverts #10")
        w.step()
        assert w.graded()[1] == "failure: reverted" and w.row()["failures"] == 1, w.row()
        assert "14-day revert rate: 1 of 12" in said(load().main, ["report"])[0]


def test_a_late_revert_of_an_issue_that_settled_after_the_resume_trips_the_stop():
    with world() as w:
        w.merged(1, days=13)  # pending when it stops
        fails(w, 2, 3, 4)
        for n in range(5, 12):
            w.merged(n)
        w.step()
        assert stopped(w) and approve(w)[1] == 0
        w.pr(10, closes=1, merged=ago(days=15))
        w.step()
        assert w.graded()[1] == "ok: clean" and w.row()["window"] == [1], w.row()
        w.pr(199, merged=ago(hours=1), title='Revert "Add it"', body="Reverts #10")
        fails(w, 12, 13)
        w.step()
        assert [r["issue"] for r in stopped(w)["rows"]] == [1, 12, 13], w.row()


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


def test_nothing_that_is_only_reported_stands_before_the_stop():
    with world() as w:
        fails(w, 1, 2, 3)
        (w.conf / "autopilot" / "calibration.json").mkdir(parents=True)  # it cannot be replaced
        w.step()
        assert stopped(w) and w.row()["outcome"] == "ok" and w.row()["calibration"], w.row()
    for name in ("telemetry", "calibrate"):
        with world() as w:  # killed there
            fails(w, 1, 2, 3)

            def killed(*a):
                raise KeyboardInterrupt
            w.tweak = lambda ap: setattr(ap, name, killed)
            with contextlib.suppress(KeyboardInterrupt):
                w.step()
            assert stopped(w), name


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


def test_an_alert_issue_that_is_gone_is_replaced_by_a_new_one():
    with world() as w:
        fails(w, 1, 2, 3)
        path = w.conf / "autopilot" / "stopped-issue"
        path.parent.mkdir()
        path.write_text("https://example.invalid/issues/5\n", encoding="utf-8")  # deleted or moved: gh cannot show it
        w.fail = ["issue view"]
        w.step()
        assert w.row("alert")["outcome"] == "ok" and len(w.calls("issue", "create")) == 1, w.row("alert")
        assert path.read_text(encoding="utf-8").strip() == "https://example.invalid/issues/900"


def dies(ap, owner, name, when):
    """The process dies when owner.name is called with arguments that `when` picks."""
    real = getattr(owner, name)

    def call(*args, **kwargs):
        if when(*args):
            raise KeyboardInterrupt
        return real(*args, **kwargs)
    setattr(owner, name, call)


def test_a_step_that_dies_while_it_stops_still_alerts_once():
    for owner, name, when in ((lambda ap: ap, "log", lambda step, *a: step == "stop"),
                              (lambda ap: ap.roadmap, "write", lambda path, *a: path.name == "stopped-issue"),
                              (lambda ap: ap, "log", lambda step, *a: step == "alert")):
        with world() as w:
            fails(w, 1, 2, 3)
            w.tweak = lambda ap: dies(ap, owner(ap), name, when)
            with contextlib.suppress(KeyboardInterrupt):
                w.step()
            w.tweak = lambda ap: None
            assert stopped(w)
            for _ in range(3):
                assert "refused: stopped" in w.step()
            assert len(w.calls("issue", "create")) == 1 and w.row("alert")["outcome"] == "ok", (name, w.calls("issue"))
            assert (w.conf / "autopilot" / "stopped-issue").read_text().strip() == "https://example.invalid/issues/900"
            (w.conf / "autopilot" / "stopped.json").unlink()
            w.step()
            assert not stopped(w) and "by hand" in w.row("resume")["reason"], "the operator has seen these three"


def test_a_later_stop_that_dies_before_its_row_still_alerts():
    with world() as w:
        fails(w, 1, 2, 3)
        w.step()
        assert w.row("alert")["outcome"] == "ok" and approve(w)[1] == 0
        fails(w, 4, 5, 6)
        w.tweak = lambda ap: dies(ap, ap, "log", lambda step, *a: step == "stop")
        with contextlib.suppress(KeyboardInterrupt):
            w.step()
        w.tweak = lambda ap: None
        assert stopped(w) and w.row("stop")["rows"][0]["issue"] == 1 and not w.calls("issue", "comment")
        w.step()
        w.step()
        assert w.row("stop")["rows"][0]["issue"] == 4 and len(w.calls("issue", "comment")) == 1, w.calls("issue")


def test_a_stop_file_the_operator_wrote_stops_it_without_an_alert():
    for text in ("", "{}", '{"reason": "I am looking at it"}', '{"reason": "x", "rows": [{}], "time": 1}'):
        with world() as w:
            w.step()
            (w.conf / "autopilot" / "stopped.json").write_text(text, encoding="utf-8")
            assert "refused: stopped" in w.step() and not w.calls("issue", "create"), text
            (w.conf / "autopilot" / "stopped.json").unlink()
            w.step()
            assert w.row("gate")["outcome"] == "ok"


def test_a_stop_file_the_operator_wrote_sends_no_alert_of_an_older_stop():
    for looked in (True, False):  # with a run between the resume by hand and the new file, or without one
        with world() as w:
            fails(w, 1, 2, 3)
            w.fail = ["--author"]
            w.step()
            path = w.conf / "autopilot" / "stopped.json"
            path.unlink()
            if looked:
                w.step()
                assert w.row("alert")["outcome"] == "failed" and w.row("gate")["outcome"] == "ok"
            w.fail = []
            path.write_text("{}", encoding="utf-8")
            assert "refused: stopped" in w.step() and "refused: stopped" in w.step()
            assert not w.calls("issue", "create") and not w.calls("issue", "comment"), (looked, w.calls("issue"))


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


def test_resume_before_the_autopilot_ever_ran_says_so():
    with world() as w:
        before = files(w.at)
        for given in ([], ["0" * 16]):
            out, code = said(load().main, ["resume", *given])
            assert code == 1 and "not stopped" in out and files(w.at) == before, (given, out)


def test_a_resume_that_dies_half_way_leaves_it_stopped():
    with world() as w:
        fails(w, 1, 2, 3)
        w.step()
        ap = load()
        given = said(ap.main, ["resume"])[0].split()[-1]
        dies(ap, ap, "log", lambda step, *a: step == "resume")
        with contextlib.suppress(KeyboardInterrupt):
            said(ap.main, ["resume", given])
        assert stopped(w), "the file goes last, so what the operator saw is on record first"
        assert approve(w)[1] == 0 and not stopped(w)


def test_a_resume_that_cannot_remove_the_file_says_so_and_is_not_logged():
    @contextlib.contextmanager
    def held_open(path):  # Windows: a viewer, a backup or a scanner is reading it
        with open(path, encoding="utf-8"):
            yield

    @contextlib.contextmanager
    def refused(path):
        real = os.replace

        def replace(a, b):
            if Path(a) == path:
                raise PermissionError(13, "in use")
            return real(a, b)
        os.replace = replace
        try:
            yield
        finally:
            os.replace = real

    for busy in (refused, held_open) if os.name == "nt" else (refused,):
        with world() as w:
            fails(w, 1, 2, 3)
            w.step()
            given = said(load().main, ["resume"])[0].split()[-1]
            with busy(w.conf / "autopilot" / "stopped.json"):
                out, code = said(load().main, ["resume", given])
            assert code == 1 and "still stopped" in out and "resume: ok" not in out and stopped(w), out
            ledger = lines(w.conf / "autopilot" / "runs.jsonl")
            assert [r for r in ledger if r["step"] == "resume"] == [], ledger[-1]
            assert "refused: stopped" in w.step()
            assert [r["step"] for r in lines(w.conf / "autopilot" / "runs.jsonl")].count("stop") == 1
            assert len(w.calls("issue", "create")) == 1 and not w.calls("issue", "comment"), w.calls("issue")
            assert said(load().main, ["resume", given])[1] == 0 and not stopped(w), "the same approval still holds"
            assert w.row("resume")["outcome"] == "ok"
            assert not [p.name for p in (w.conf / "autopilot").iterdir() if p.name.startswith("stopped.json")]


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
    for clock in (ago(), ago(hours=1), ago(hours=-1)):  # the second of the resume, or a clock set back or on since
        with world() as w:
            for n in (1, 2, 3):
                w.queue(n, "CLOSED")
            w.step()
            assert approve(w)[1] == 0
            w.tweak = lambda ap: setattr(ap, "now", lambda: clock)
            w.step()
            assert not stopped(w) and w.row()["window"] == [], "nothing new has happened"
            for n in (1, 2, 3):
                w.issues[n]["state"] = "OPEN"
            w.step()
            assert w.graded() == {1: "pending", 2: "pending", 3: "pending"} and w.row()["pending"] == 3, w.graded()
            assert "settled: 0 ok, 0 failed, 3 pending" in said(load().main, ["report"])[0]
            for n in (1, 2, 3):
                w.issues[n]["state"] = "CLOSED"
            w.step()
            assert stopped(w) and w.row()["window"] == [1, 2, 3], "the operator saw the first failure, not this one"


def test_outcomes_that_went_from_the_ledger_after_a_resume_count_again():
    with world() as w:
        for state in ("CLOSED", "OPEN", "CLOSED"):
            for n in (1, 2, 3):
                w.queue(n, state)
            w.step()
            if state == "CLOSED":
                assert stopped(w) and approve(w)[1] == 0
        w.step()
        assert not stopped(w)
        (w.conf / "autopilot" / "grades.jsonl").unlink()
        w.step()
        assert stopped(w), "what the operator saw cannot be told from what is new, so it stops"


def test_an_unclean_sync_after_the_bar_stops_it():
    for project, met, stops in ((ON, True, True), (ON, False, False), (DRY, True, False)):
        with world(project) as w:
            w.bar = met
            w.step(clean=False)
            assert bool(stopped(w)) is stops, (project, met, w.row("gate"))
            if stops:
                assert "sync" in stopped(w)["reason"] and len(w.calls("issue", "create")) == 1
    for sync in ({"outcome": "halted", "mismatches": None}, {"outcome": "invalid", "mismatches": None}, {"mismatches": None}):
        with world(ON) as w:  # a sync that did not finish is as unclean as one that found something
            w.bar = True
            w.step(**sync)
            assert stopped(w), (sync, w.row("gate"))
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
