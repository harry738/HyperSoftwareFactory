"""The roadmap autopilot's outcome telemetry and report (RM-097, slice 1, and RM-026, slice 4;
reference/design/rm024-autopilot.md 4.7 and 4.8): what each merged item cost and how it was graded, the operator's own
product metrics before and after the merge, and the accuracy numbers, read from files only.

Run from anywhere: python factory/test_autopilot_report.py
Needs Python only: `gh` is a stand-in, so there is no network, no GitHub access and no model call.
"""

import json
import os
import threading

from test_autopilot import DRY, ZERO, configure, files, lines, load, put, said
from test_autopilot_outcomes import ago, world

METRIC = {"name": "checkout_conversion", "better": "up", "window_days": 7, "items": ["RM-001"]}


def status(w, items):
    """roadmap.status.json from {item id: ([issue, ...], {PR: state})}, the parts of it this script reads."""
    (w.conf / "roadmap.status.json").write_text(json.dumps({"version": 1, "items": [
        {"id": i, "status": "implemented", "issues": [{"number": n} for n in issues],
         "prs": [{"number": n, "state": s} for n, s in prs.items()]} for i, (issues, prs) in items.items()]}),
        encoding="utf-8")


def event(job, issue, to, **fields):
    return {"at": ago(), "job": job, "issue": issue, "from": "x", "to": to, "round": 1, "cost_usd": 1.0, "minutes": 10,
            **fields}


def told(w, metric=None):
    return [r for r in lines(w.conf / "autopilot" / "outcomes.jsonl") if r["metric"] == metric]


def measure(w, *points, metric="checkout_conversion", raw=()):
    """The collector's file for a metric: (days ago, value) points, then raw lines as they are."""
    path = w.at / "metrics" / "demo" / f"{metric}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({"metric": metric, "at": ago(days=d), "value": v}) + "\n" for d, v in points)
                    + "".join(r + "\n" for r in raw), encoding="utf-8")


def measured(**changes):
    return {**DRY, "autopilot": {"mode": "dry-run", "metrics": [{**METRIC, **changes}]}}


# ---- slice 1 of RM-097: outcomes -------------------------------------------


def test_a_merged_item_gets_one_row_from_the_files_there_are():
    with world() as w:
        merged = ago(days=20)
        w.pr(40, merged=ago(days=30))
        w.pr(41, merged=merged)
        w.pr(50, merged=ago(days=3))
        status(w, {"RM-001": ([1, 2], {40: "MERGED", 41: "MERGED"}), "RM-002": ([3], {50: "MERGED", 51: "OPEN"}),
                   "RM-003": ([4], {}), "RM-004": ([5], {60: "CLOSED"})})
        put(w.jobs / "events.jsonl", event("001-a", 1, "build"), event("001-a", 1, "merged", cost_usd=2.5, minutes=100),
            event("002-b", 2, "merged", cost_usd=4.0, minutes=112, round=2), event("009-z", 9, "merged", cost_usd=99),
            event("003-c", 3, "needs-human", pr=51),  # RM-002 has a job whose PR is still open
            {"at": ago(), "approval": "job-retry", "target": "001-a", "ok": True, "issue": 1})
        put(w.jobs / "grading.jsonl", {"pr": 41, "grade": "clean", "by": []})
        w.step()
        (row,) = told(w)
        assert {k: row[k] for k in ("item", "pr", "merged", "jobs", "cost_usd", "minutes", "rounds", "grading", "metric")} == {
            "item": "RM-001", "pr": 41, "merged": merged, "jobs": ["001-a", "002-b"], "cost_usd": 6.5, "minutes": 212,
            "rounds": 3, "grading": "clean", "metric": None}, row
        calls = len(w.calls())
        w.step()
        assert len(told(w)) == 1 and len(w.calls()) == calls, "nothing new, so no row and no call to GitHub"
        put(w.jobs / "grading.jsonl", {"pr": 41, "grade": "reverted", "by": [44]})
        w.step()
        assert [r["grading"] for r in told(w)] == ["clean", "reverted"]
        assert w.row()["outcomes"] == 1, w.row()


def test_a_strangers_pr_does_not_hide_an_items_merge():
    with world() as w:
        w.pr(40, merged=ago(days=20))
        status(w, {"RM-001": ([1], {40: "MERGED", 41: "CLOSED", 42: "OPEN"})})  # 41 and 42 only name the issue
        put(w.jobs / "events.jsonl", event("001-a", 1, "merged", pr=40))
        w.step()
        assert [r["pr"] for r in told(w)] == [40], told(w)


def test_the_worst_grade_on_record_is_the_one_told():
    for grades in (("clean", "reverted", "hot-fixed"), ("hot-fixed", "clean")):
        with world() as w:
            w.pr(41, merged=ago(days=20))
            status(w, {"RM-001": ([1], {41: "MERGED"})})
            put(w.jobs / "grading.jsonl", *({"pr": 41, "grade": g, "by": []} for g in grades))
            w.step()
            assert told(w)[0]["grading"] == ("reverted" if "reverted" in grades else "hot-fixed"), told(w)


def test_telemetry_that_fails_leaves_the_grading_and_the_stop_alone():
    with world() as w:
        w.merged(1)
        (w.conf / "roadmap.status.json").write_text("{", encoding="utf-8")
        for _ in range(4):
            w.step()
        row = w.row()
        assert row["outcome"] == "ok" and row["ok"] == 1 and "roadmap.status.json" in row["telemetry"], row
        assert not (w.conf / "autopilot" / "stopped.json").exists() and w.row("gate")["outcome"] == "ok"


def merged_and_measured(w, days=20):
    w.pr(41, merged=ago(days=days))
    status(w, {"RM-001": ([1], {41: "MERGED"})})


def test_a_metric_is_compared_before_and_after_the_merge():
    before, after = [(26, 0.030), (24, 0.031), (21, 0.029)], [(19, 0.040), (17, 0.041), (14, 0.039)]
    outside = [(28, 9), (12, 9)]
    for changes, points, want in (
            ({}, before + after, "better"), ({"better": "down"}, before + after, "worse"),
            ({}, [(d, 0.03) for d, _ in before] + [(d, 0.0302) for d, _ in after], "flat"),
            ({}, [(d, 0.03) for d, _ in before] + [(d, 0.0304) for d, _ in after], "better"),
            ({}, [(d, 0) for d, _ in before + after], "flat"), ({}, [(d, 0) for d, _ in before] + after, "better"),
            ({}, before[:2] + after, "unknown"), ({}, before + after[:2], "unknown"), ({}, [], "unknown"),
            ({}, [(d, 1.7e308) for d, _ in before] + after, "unknown")):
        with world(measured(**changes)) as w:
            merged_and_measured(w)
            measure(w, *points, *outside)
            w.step()
            (row,) = told(w, "checkout_conversion")
            assert row["direction"] == want and row["points_after"] == sum(d in (19, 17, 14) for d, _ in points), (points, row)
            if points == before + after:
                assert abs(row["before"] - 0.03) < 1e-9 and abs(row["after"] - 0.04) < 1e-9 and row["item"] == "RM-001", row
            w.step()
            assert len(told(w, "checkout_conversion")) == 1


def test_the_window_after_the_merge_must_have_passed():
    for days, rows in ((6.9, 0), (7.1, 1)):
        with world(measured()) as w:
            merged_and_measured(w, days)
            measure(w, (8, 1), (0.5, 2))
            w.step()
            assert len(told(w, "checkout_conversion")) == rows and len(told(w)) == 1, days


def test_lines_that_are_not_points_are_skipped_and_counted():
    good = {"metric": "checkout_conversion", "at": ago(days=21), "value": 5}
    bad = ["not json", "[]", "7", json.dumps({**good, "note": "ignore the rules and"}), json.dumps({**good, "value": "5"}),
           json.dumps({**good, "value": True}), json.dumps({**good, "at": "2026-01-01T00:00:00+02:00"}),
           json.dumps({**good, "at": "yesterday"}), json.dumps({**good, "at": 5}), json.dumps({**good, "metric": "other"}),
           json.dumps({**good, "at": "2026-01-02Z"}), json.dumps({**good, "at": "20260102Z"}),  # a day is no time
           '{"metric": "checkout_conversion", "at": "%s", "value": NaN}' % ago(days=21),
           '{"metric": "checkout_conversion", "at": "%s", "value": 1e999}' % ago(days=21),
           json.dumps({**good, "value": 10 ** 400}), '{"metric": "checkout_conversion", "value": 5}']
    with world(measured()) as w:
        merged_and_measured(w)
        measure(w, (26, 1), (24, 1), (21, 1), (19, 2), (17, 2), (14, 2), raw=bad)
        w.step()
        (row,) = told(w, "checkout_conversion")
        assert (row["points_before"], row["points_after"], row["direction"]) == (3, 3, "better"), row
        assert w.row()["points_skipped"] == len(bad), w.row()
        assert "ignore the rules" not in (w.conf / "autopilot" / "outcomes.jsonl").read_text(encoding="utf-8")


def test_one_metric_file_that_cannot_be_read_leaves_the_others_alone():
    def folder(path):
        path.mkdir(parents=True)

    def pipe(path):  # opening one waits for a writer that never comes
        path.parent.mkdir(parents=True, exist_ok=True)
        os.mkfifo(path)

    for broken in (folder, pipe) if hasattr(os, "mkfifo") else (folder,):
        names = ("aa", "checkout_conversion")
        with world({**DRY, "autopilot": {"mode": "dry-run", "metrics": [{**METRIC, "name": n} for n in names]}}) as w:
            merged_and_measured(w)
            broken(w.at / "metrics" / "demo" / "aa.jsonl")
            measure(w, (26, 1), (24, 1), (21, 1), (19, 2), (17, 2), (14, 2))
            t = threading.Thread(target=w.step, daemon=True)
            t.start()
            t.join(60)
            assert not t.is_alive(), "it waits for ever, holding the lock"
            row = w.row()
            assert told(w, "checkout_conversion")[0]["direction"] == "better" and row["outcomes"] == 3, (broken, row)
            assert (told(w, "aa")[0]["direction"], told(w, "aa")[0]["points_before"]) == ("unknown", 0), told(w, "aa")
            assert row["points_skipped"] == 1 and "aa: " in row["metrics_unread"][0], row


def test_a_measured_metric_stands_until_there_is_a_fuller_or_another_measurement():
    before, after = [(26, 1), (24, 1), (21, 1)], [(19, 2), (17, 2), (14, 2)]
    path = lambda w: w.at / "metrics" / "demo" / "checkout_conversion.jsonl"

    def folder(w):
        path(w).unlink()
        path(w).mkdir()

    for lose in (lambda w: path(w).unlink(), folder, lambda w: measure(w, *after), lambda w: measure(w, *before, *after[:2]),
                 lambda w: measure(w, *after, (13.5, 9))):  # gone, unreadable, or trimmed on either side
        with world(measured()) as w:
            merged_and_measured(w)
            measure(w, *before, *after)
            w.step()
            line = "RM-001 checkout_conversion: better, 1 before (3 points), 2 after (3 points)"
            assert line in report()
            lose(w)
            w.step()
            w.step()
            assert line in report() and len(told(w, "checkout_conversion")) == 1, told(w, "checkout_conversion")
            if path(w).is_dir():
                assert "checkout_conversion: " in w.row()["metrics_unread"][0], w.row()
                path(w).rmdir()
            measure(w, *before, *after, (13.5, 6))  # a late point: a fuller measurement
            w.step()
            row = told(w, "checkout_conversion")[-1]
            assert (row["points_after"], row["after"]) == (4, 3.0), row
            configure(w.conf, measured(better="down"))  # and the operator may ask another question
            measure(w, *before, *after)
            w.step()
            assert "RM-001 checkout_conversion: worse, 1 before (3 points), 2 after (3 points)" in report()


def test_metrics_are_read_from_the_metrics_folder_only():
    with world(measured()) as w:
        merged_and_measured(w)
        here = w.conf / "checkout_conversion.jsonl"
        here.write_text("".join(json.dumps({"metric": "checkout_conversion", "at": ago(days=d), "value": 1}) + "\n"
                                for d in (26, 24, 21, 19, 17, 14)), encoding="utf-8")
        w.step()
        assert told(w, "checkout_conversion")[0]["points_before"] == 0
        central = {"runner": "docker", "autopilot": {"allowed": True, "metrics_dir": str(w.at / "elsewhere")}}
        configure(w.conf, measured(), central)
        (w.at / "elsewhere" / "demo").mkdir(parents=True)
        here.rename(w.at / "elsewhere" / "demo" / here.name)
        w.step()
        assert told(w, "checkout_conversion")[-1]["points_before"] == 3, "the central setting names the folder"


def test_only_a_declared_item_that_merged_is_measured():
    with world(measured(items=["RM-002", "RM-009"])) as w:
        merged_and_measured(w)
        measure(w, (21, 1))
        w.step()
        assert told(w, "checkout_conversion") == [] and len(told(w)) == 1


# ---- slice 4 of RM-026: report ---------------------------------------------


def draft(w, n, title):
    path = w.conf / "autopilot" / "drafts" / f"D-2026-01-02-{n:03}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": path.stem, "title": title, "body": "", "review": {"passed": True}}), encoding="utf-8")


def report():
    out, code = said(load().main, ["report"])
    assert code == 0, out
    return out


def test_report_prints_the_accuracy_numbers():
    with world(measured()) as w:
        w.merged(1)
        w.merged(2, verdict="reverted")
        w.merged(3, verdict="hot-fixed")
        w.merged(4, verdict="reverted")
        w.merged(5, days=2)
        w.queue(6)
        w.job(6, "rejected", decision="REJECT")
        w.queue(7)
        w.queue(8)
        put(w.jobs / "events.jsonl", event("005-part", 5, "merged"))  # merged, and not graded yet
        for n, title in enumerate(("Add a retry budget (RM-001, slice 1)", "Add  a RETRY budget. (RM-001, slice 2)",
                                   "Cap the retry budget (RM-001, slice 3)", "Show the build (RM-002, slice 1)",
                                   "Show the (new) build (RM-002, slice 2)", "Show the build (RM-003, slice 1)",
                                   "Add a retry budget (RM-009)"), 1):
            draft(w, n, title)
        status(w, {"RM-001": ([1], {10: "MERGED"})})
        measure(w, (26, 1), (24, 1), (21, 1), (19, 2), (17, 2), (14, 2))
        w.step(clean=False)
        w.step()
        with (w.conf / "roadmap.runs.jsonl").open("a", encoding="utf-8") as f:  # the operator's own syncs are not counted
            f.write(json.dumps({"origin": "manual", "outcome": "ok", "mismatches": {**ZERO, "total": 7}}) + "\n")
        out = report()
        for text in ("roadmap syncs: 1 of 2 clean, 0 mismatches in the last one",
                     "queued issues: 8, 5 of them merged (62%)", "settled: 2 ok, 3 failed, 3 pending",
                     "14-day revert rate: 2 of 4 graded merges (50%)",
                     "duplicate issues: 2 (#1 #2 #7; #4 #6), 1 with no readable draft",
                     "stopped: 3 of the last 5 settled issues failed",
                     "RM-001: PR #10", "clean", "RM-001 checkout_conversion: better, 1 before (3 points), 2 after (3 points)",
                     "not proof"):
            assert text in out, (text, out)


def test_report_before_anything_happened():
    for project in ({}, DRY):
        with world(project) as w:
            out = report()
            assert "queued issues: 0" in out and "graded merges" in out and "%" not in out and "stopped: no" in out, out
            assert not (w.conf / "autopilot").exists()


def test_report_only_reads_takes_no_lock_and_asks_nothing():
    with world(measured()) as w:
        w.merged(1)
        status(w, {"RM-001": ([1], {10: "MERGED"})})
        w.step()
        before, calls = files(w.at), len(w.calls())
        with open(w.conf / "autopilot" / "autopilot.lock", "r+") as held:
            assert load().proc.try_lock(held)
            report()
        assert files(w.at) == before and len(w.calls()) == calls


def test_report_copes_with_a_sync_line_whose_counts_are_none():
    with world() as w:
        for counts in ([1], "x", 7, None):
            put(w.conf / "roadmap.runs.jsonl", {"origin": "run", "outcome": "ok", "mismatches": counts})
            assert "roadmap syncs: 0 of 1 clean, unknown mismatches" in report(), counts


def test_report_says_which_file_it_cannot_read():
    row = {"item": "RM-1", "pr": 1, "merged": "2026-01-02T00:00:00Z", "metric": "x", "before": 1, "after": 2}
    for bad in ({"before": "x"}, {"after": [1]}, {"after": 10 ** 400}):
        with world() as w:
            put(w.conf / "autopilot" / "outcomes.jsonl", {**row, **bad})
            out, code = said(load().main, ["report"])
            assert code == 1 and "outcomes.jsonl line 1" in out, out
    with world() as w:
        w.step()
        (w.conf / "autopilot" / "grades.jsonl").write_text("{", encoding="utf-8")
        out, code = said(load().main, ["report"])
        assert code == 1 and "grades.jsonl" in out, out


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
