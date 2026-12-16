"""`factory kaizen <project> [--days N | --day [YYYY-MM-DD]] [--json]` (RM-068 / RM-110):
weekly and daily Kaizen reports from fixture events.jsonl, usage.jsonl, and flakes.jsonl rows.

Run from anywhere: python factory/test_kaizen.py
"""

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
HOME = Path(tempfile.mkdtemp(prefix="factory-kaizen-test-")) / "home"
JOBS = HOME / "work" / "demo" / "jobs"
NOW = datetime.now(timezone.utc)


def at(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def day(days_ago):
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def setup():
    (HOME / "projects" / "demo").mkdir(parents=True)
    (HOME / "projects" / "demo" / "config.json").write_text(json.dumps({"repo": "your-org/project-alpha"}))
    moves = [("old", 400, None, "intake", 1), ("old", 390, "approve", "merged", 1),  # before the window
             ("a", 30, None, "intake", 1), ("a", 20, "review", "build", 2), ("a", 10, "merging", "merged", 2),
             ("b", 48, None, "intake", 1), ("b", 40, "build", "needs-human", 3)]
    events = [{"at": at(h), "job": j, "from": f, "to": t, "round": r} for j, h, f, t, r in moves]
    events.append({"at": at(5), "job": "a", "type": "mcp"})  # typed rows are not stage changes
    JOBS.mkdir(parents=True)
    (JOBS / "events.jsonl").write_text("\n".join(map(json.dumps, events)) + "\nnot json\n")
    usage = {"a": [(True, 1.5, 0), (False, 0.5, 1)], "b": [(True, 2.0, 1)], "old": [(False, 9.0, 20)]}
    for job, runs in usage.items():
        (JOBS / job).mkdir()
        (JOBS / job / "usage.jsonl").write_text("".join(json.dumps({"ok": ok, "cost_usd": c, "day": day(d)}) + "\n"
                                                        for ok, c, d in runs))


def factory(*args):
    env = {**os.environ, "FACTORY_HOME": str(HOME), "PYTHONUTF8": "1"}
    return subprocess.run([sys.executable, str(BIN / "factory"), *args], env=env, capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)


def test_json_report_counts_only_the_window():
    res = factory("kaizen", "demo", "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    rep = json.loads(res.stdout)
    assert rep["days"] == 7 and rep["jobs_started"] == 2 and rep["jobs_merged"] == 1, rep
    assert rep["lead_time_hours_median"] == 20.0 and rep["rounds_per_job"] == 2.5, rep
    assert rep["escalation_rate"] == 0.5 and rep["failed_stage_rate"] == 0.33, rep
    assert rep["cost_usd"] == 4.0 and rep["cost_per_merged_job_usd"] == 4.0, rep


def test_days_widens_the_window_and_text_is_plain():
    rep = json.loads(factory("kaizen", "demo", "--days", "30", "--json").stdout)
    assert rep["jobs_merged"] == 2 and rep["jobs_started"] == 3 and rep["cost_usd"] == 13.0, rep
    res = factory("kaizen", "demo")
    assert res.returncode == 0 and "jobs merged             1" in res.stdout, res.stdout + res.stderr
    assert "cost per merged job     $4.0" in res.stdout, res.stdout


def test_bad_arguments_and_unknown_project_are_refused():
    for args in (["--days", "0"], ["--days"], ["--json", "--json"], ["--weeks", "2"]):
        assert factory("kaizen", "demo", *args).returncode != 0, args
    res = factory("kaizen", "nope")
    assert res.returncode != 0 and "no project 'nope'" in res.stderr, res.stderr


def test_an_empty_project_reports_dashes():
    (HOME / "projects" / "empty").mkdir()
    (HOME / "projects" / "empty" / "config.json").write_text("{}")
    res = factory("kaizen", "empty")
    assert res.returncode == 0 and "jobs started            0" in res.stdout and "rounds per job          -" in res.stdout, \
        res.stdout + res.stderr


def test_grading_section_counts_graded_merges_by_verdict_and_risk():  # RM-063, slice 2
    res = factory("kaizen", "demo")  # demo has no grading.jsonl yet
    assert "Post-merge grading (14 days on)\n  no grades yet" in res.stdout, res.stdout
    assert json.loads(factory("kaizen", "demo", "--json").stdout)["grading"] is None
    grades = [(1, "clean", "APPROVE with notes", "low"), (2, "reverted", "APPROVE", "high"),
              (3, "hot-fixed", "APPROVE", "low"), (2, "clean", "APPROVE", "low"),  # PR 2 again: the first row counts
              (4, "clean", None, None), (5, "pending", "APPROVE", "low"), (6, "clean", "\x1b[31m", "x\ny")]
    rows = [{"pr": pr, "job": f"j{pr}", "grade": g, "decision": d, "risk": r} for pr, g, d, r in grades]
    (JOBS / "grading.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\nnot json\n")
    try:
        rep = json.loads(factory("kaizen", "demo", "--json").stdout)["grading"]
        assert rep == {"graded": 5, "reverted": 1, "hot_fixed": 1,
                       "by_verdict": {"APPROVE": [3, 1, 1], "unknown": [2, 0, 0]},
                       "by_risk": {"high": [1, 1, 0], "low": [2, 0, 1], "unknown": [2, 0, 0]}}, rep
        out = factory("kaizen", "demo").stdout
        assert "  graded merges           5\n  reverted                1\n  hot-fixed               1" in out, out
        assert "  verdict APPROVE         3 graded, 1 reverted, 1 hot-fixed" in out, out
        assert "  risk unknown            2 graded, 0 reverted, 0 hot-fixed" in out, out
        assert "\x1b" not in out and out.index("Post-merge grading") < out.index("Ratchet gaps"), out
    finally:
        (JOBS / "grading.jsonl").unlink()


def setup_daily_project():
    (HOME / "projects" / "daily-demo").mkdir(parents=True)
    (HOME / "projects" / "daily-demo" / "config.json").write_text(json.dumps({"repo": "your-org/project-beta"}))
    djobs = HOME / "work" / "daily-demo" / "jobs"
    djobs.mkdir(parents=True)

    events = [
        # Outside 7-day window (d - 9 = 2026-06-01): must not count in 2026-06-10 lesson candidates
        {"at": "2026-06-01T10:00:00Z", "job": "j-old-1", "issue": 90, "from": None, "to": "intake", "round": 1},
        {"at": "2026-06-01T11:00:00Z", "job": "j-old-2", "issue": 91, "from": None, "to": "intake", "round": 1},
        # Inside 7-day window before target day (2026-06-03..2026-06-09)
        {"at": "2026-06-06T08:00:00Z", "job": "j-prev-budget", "issue": 95, "from": None, "to": "intake", "round": 1},
        {"at": "2026-06-06T09:00:00Z", "job": "j-prev-budget", "issue": 95, "from": "spec", "to": "needs-human",
         "round": 1, "stopped_in": "spec-writer", "decision": "ESCALATE"},
        {"at": "2026-06-09T22:00:00Z", "job": "j-prev", "issue": 101, "from": None, "to": "intake", "round": 1},
        # Target day (2026-06-10)
        {"at": "2026-06-10T01:30:00Z", "job": "j-prev", "issue": 101, "from": "merging", "to": "merged",
         "round": 2, "minutes": 210},
        {"at": "2026-06-10T03:00:00Z", "job": "j-win", "from": None, "to": "intake", "round": 1},
        {"at": "2026-06-10T04:00:00Z", "job": "j-win", "from": "merging", "to": "merged", "round": 1},
        {"at": "2026-06-10T04:30:00Z", "job": "j-esc", "issue": 103, "from": None, "to": "intake", "round": 1},
        {"at": "2026-06-10T05:00:00Z", "job": "j-esc", "issue": 103, "from": "spec", "to": "needs-human",
         "round": 2, "stopped_in": "spec-writer", "decision": "ESCALATE"},
        {"at": "2026-06-10T05:30:00Z", "job": "j-rej", "issue": 104, "from": None, "to": "intake", "round": 1},
        {"at": "2026-06-10T06:00:00Z", "job": "j-rej", "issue": 104, "from": "needs-human", "to": "rejected",
         "round": 1, "reason": "out-of-scope"},
        # Supervised APPROVE handoff to human is NOT a failure
        {"at": "2026-06-10T06:30:00Z", "job": "j-approved-wait", "issue": 105, "from": None, "to": "intake", "round": 1},
        {"at": "2026-06-10T07:00:00Z", "job": "j-approved-wait", "issue": 105, "from": "approve", "to": "needs-human",
         "round": 1, "decision": "APPROVE"},
        # Typed row on target day: not a stage move
        {"at": "2026-06-10T08:00:00Z", "job": "j-win", "type": "cleanup"},
        # Future day (2026-06-11): must not leak into 2026-06-10
        {"at": "2026-06-11T01:00:00Z", "job": "j-future", "issue": 106, "from": "merging", "to": "merged", "round": 1},
    ]
    (djobs / "events.jsonl").write_text("\n".join(map(json.dumps, events)) + "\nnot json\n", encoding="utf-8")

    # j-win gets its issue number from job.json fallback
    (djobs / "j-win").mkdir()
    (djobs / "j-win" / "job.json").write_text(json.dumps({"id": "j-win", "issue": 102}), encoding="utf-8")

    # Real decision.md files written by job.escalate() + run.budget_room() when reserve() stops a job
    for jid in ("j-prev-budget", "j-esc"):
        (djobs / jid).mkdir(exist_ok=True)
        (djobs / jid / "decision.md").write_text(
            "ESCALATE\n\n## Why\nThe job has spent $5.00 of its $5.00 budget, before the spec-writer stage.\n",
            encoding="utf-8",
        )

    usage = {
        "j-old-1": [{"agent": "builder", "ok": False, "class": "stall", "cost_usd": 1.0, "day": "2026-06-01"}],
        "j-old-2": [{"agent": "builder", "ok": False, "class": "stall", "cost_usd": 1.0, "day": "2026-06-01"}],
        "j-prev": [
            {"agent": "builder", "ok": False, "class": "timeout", "cost_usd": 1.0, "day": "2026-06-03", "round": 1},
            {"agent": "builder", "ok": True, "class": "ok", "cost_usd": 1.25, "day": "2026-06-09", "round": 2},
            {"agent": "approver", "ok": True, "class": "ok", "cost_usd": 0.75, "day": "2026-06-10", "round": 2},
        ],
        "j-prev-err": [
            {"agent": "reviewer-code", "ok": False, "class": "transient", "cost_usd": 0.4, "day": "2026-06-05", "round": 1},
        ],
        "j-single": [
            {"agent": "intake", "ok": False, "class": "config", "cost_usd": 0.1, "day": "2026-06-08", "round": 1},
        ],
        "j-win": [
            {"agent": "builder", "ok": True, "class": "ok", "cost_usd": 1.5, "day": "2026-06-10", "round": 1},
        ],
        "j-esc": [
            {"agent": "builder", "ok": False, "class": "transient", "cost_usd": 0.25, "day": "2026-06-10", "round": 1},
            {"agent": "builder", "ok": False, "class": "timeout", "cost_usd": 0.5, "day": "2026-06-10", "round": 2},
        ],
        "j-future": [
            {"agent": "intake", "ok": False, "class": "config", "cost_usd": 0.2, "day": "2026-06-11", "round": 1},
        ],
    }
    for jid, rows_list in usage.items():
        (djobs / jid).mkdir(exist_ok=True)
        (djobs / jid / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows_list), encoding="utf-8")

    flakes = [
        {"day": "2026-06-01", "job": "j-old-1", "round": 1, "check": "old-flake"},
        {"day": "2026-06-01", "job": "j-old-2", "round": 1, "check": "old-flake"},
        {"day": "2026-06-05", "job": "j-prev-err", "round": 1, "check": "test_api"},
        {"day": "2026-06-08", "job": "j-single", "round": 1, "check": "test_only_once"},
        {"day": "2026-06-10", "job": "j-win", "round": 1, "commit": "abc123", "merge": False},  # gate format -> checks.sh
        {"day": "2026-06-10", "job": "j-esc", "round": 1, "check": "test_api"},
        {"day": "2026-06-11", "job": "j-future", "round": 1, "check": "test_only_once"},
        {"job": "j-bad"},  # missing day: skipped
    ]
    (djobs / "flakes.jsonl").write_text("\n".join(map(json.dumps, flakes)) + "\nbad json\n", encoding="utf-8")


def test_daily_report_worked_didnt_work_and_lesson_candidates():
    setup_daily_project()
    before_files = sorted(p.relative_to(HOME).as_posix() for p in HOME.rglob("*"))

    res1 = factory("kaizen", "daily-demo", "--day", "2026-06-10", "--json")
    assert res1.returncode == 0 and res1.stderr == "", res1.stdout + res1.stderr
    res2 = factory("kaizen", "daily-demo", "--json", "--day", "2026-06-10")
    assert res2.returncode == 0 and res2.stdout == res1.stdout, "daily --json must be deterministic"

    rep = json.loads(res1.stdout)
    assert rep["version"] == 1 and rep["day"] == "2026-06-10" and rep["has_activity"] is True, rep
    assert rep["pattern_window_from"] == "2026-06-03" and rep["pattern_window_to"] == "2026-06-10", rep

    m = rep["metrics"]
    assert m["jobs_started"] == 4 and m["jobs_merged"] == 2, m
    assert m["lead_time_hours_median"] == 2.2 and m["rounds_per_job"] == 1.4, m
    assert m["escalation_rate"] == 0.2 and m["failed_stage_rate"] == 0.5, m
    assert m["cost_usd"] == 3.0 and m["cost_per_merged_job_usd"] == 1.5, m

    assert rep["worked"] == [
        {"job": "j-prev", "issue": 101, "rounds": 2, "minutes": 210, "cost_usd": 3.0},
        {"job": "j-win", "issue": 102, "rounds": 1, "minutes": 60, "cost_usd": 1.5},
    ], rep["worked"]

    assert rep["didnt_work"]["jobs"] == [
        {"job": "j-esc", "to": "needs-human", "stage": "spec-writer", "reason": "budget"},
        {"job": "j-rej", "to": "rejected", "stage": "needs-human", "reason": "out-of-scope"},
    ], rep["didnt_work"]["jobs"]
    assert rep["didnt_work"]["failed_stages"] == [
        {"job": "j-esc", "stage": "builder", "class": "transient", "reason": "transient", "round": 1},
        {"job": "j-esc", "stage": "builder", "class": "timeout", "reason": "timeout", "round": 2},
    ], rep["didnt_work"]["failed_stages"]
    assert rep["didnt_work"]["flakes"] == [
        {"check": "checks.sh", "count": 1, "jobs": ["j-win"]},
        {"check": "test_api", "count": 1, "jobs": ["j-esc"]},
    ], rep["didnt_work"]["flakes"]

    cands = {(c["kind"], c["pattern"]): (c["count"], c["jobs"]) for c in rep["lesson_candidates"]}
    assert cands == {
        ("failure_class", "transient"): (2, ["j-esc", "j-prev-err"]),
        ("flaky_check", "test_api"): (2, ["j-esc", "j-prev-err"]),
        ("stage_limit", "builder:timeout"): (2, ["j-esc", "j-prev"]),
        ("stage_limit", "spec-writer:budget"): (2, ["j-esc", "j-prev-budget"]),
    }, rep["lesson_candidates"]

    # Plain-text view is deterministic, stdout-only, and writes no files
    txt1 = factory("kaizen", "daily-demo", "--day", "2026-06-10")
    txt2 = factory("kaizen", "daily-demo", "--day", "2026-06-10")
    assert txt1.returncode == 0 and txt1.stderr == "" and txt1.stdout == txt2.stdout, txt1.stdout + txt1.stderr
    for needle in ("Kaizen daily, 2026-06-10", "Worked", "j-prev", "#101", "Didn't work", "j-esc", "j-rej",
                   "checks.sh", "test_api", "Lesson candidates", "builder (timeout)", "spec-writer (budget)", "transient"):
        assert needle in txt1.stdout, (needle, txt1.stdout)
    assert "test_only_once" not in txt1.stdout and "old-flake" not in txt1.stdout and "stall" not in txt1.stdout, txt1.stdout

    after_files = sorted(p.relative_to(HOME).as_posix() for p in HOME.rglob("*"))
    assert after_files == before_files, "kaizen must not write any files"


def test_daily_empty_day_prints_one_line():
    res = factory("kaizen", "daily-demo", "--day", "2026-05-01")
    assert res.returncode == 0 and res.stderr == "", res.stdout + res.stderr
    lines = res.stdout.strip().splitlines()
    assert "no activity" in lines[0].lower() and "2026-05-01" in lines[0], res.stdout
    assert lines[1:] == ["", "Ratchet gaps", "  none"], res.stdout  # RM-111: the section shows on an empty day

    jres = factory("kaizen", "daily-demo", "--day", "2026-05-01", "--json")
    assert jres.returncode == 0 and jres.stderr == "", jres.stdout + jres.stderr
    rep = json.loads(jres.stdout)
    assert rep["version"] == 1 and rep["has_activity"] is False, rep
    assert rep["worked"] == [] and rep["lesson_candidates"] == [], rep
    assert rep["didnt_work"] == {"jobs": [], "failed_stages": [], "flakes": []}, rep


def test_daily_without_date_defaults_to_yesterday_utc():
    (HOME / "projects" / "yday").mkdir(parents=True)
    (HOME / "projects" / "yday" / "config.json").write_text(json.dumps({"repo": "your-org/project-gamma"}))
    yjobs = HOME / "work" / "yday" / "jobs"
    yjobs.mkdir(parents=True)
    ydate = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    (yjobs / "events.jsonl").write_text(json.dumps({
        "at": f"{ydate}T12:00:00Z", "job": "j-y", "issue": 7, "from": "merging", "to": "merged", "round": 1, "minutes": 30,
    }) + "\n", encoding="utf-8")
    for args in (["--day", "--json"], ["--json", "--day"]):
        res = factory("kaizen", "yday", *args)
        assert res.returncode == 0 and res.stderr == "", (args, res.stdout + res.stderr)
        rep = json.loads(res.stdout)
        assert rep["day"] == ydate and rep["has_activity"] is True and len(rep["worked"]) == 1, (args, rep)


def test_daily_cross_stage_timeout_lists_failure_class():
    (HOME / "projects" / "xstage").mkdir(parents=True)
    (HOME / "projects" / "xstage" / "config.json").write_text(json.dumps({"repo": "your-org/project-delta"}))
    xjobs = HOME / "work" / "xstage" / "jobs"
    for jid, agent, d in (("j1", "builder", "2026-06-09"), ("j2", "reviewer-code", "2026-06-10")):
        (xjobs / jid).mkdir(parents=True)
        (xjobs / jid / "usage.jsonl").write_text(
            json.dumps({"agent": agent, "ok": False, "class": "timeout", "cost_usd": 0.5, "day": d}) + "\n",
            encoding="utf-8",
        )
    res = factory("kaizen", "xstage", "--day", "2026-06-10", "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    rep = json.loads(res.stdout)
    assert rep["lesson_candidates"] == [
        {"kind": "failure_class", "pattern": "timeout", "count": 2, "jobs": ["j1", "j2"]},
    ], rep["lesson_candidates"]


def test_daily_bad_dates_and_conflicting_flags_are_refused():
    bad = [
        ["--day", "2026-02-30"],
        ["--day", "2026-13-01"],
        ["--day", "2026-6-1"],
        ["--day", "not-a-date"],
        ["--day", ""],
        ["--day", "2026-06-10", "--days", "7"],
        ["--days", "7", "--day"],
        ["--days", "7", "--day", "2026-06-10"],
        ["--day", "--days", "7"],
        ["--day", "--json", "--days", "7"],
        ["--day", "--week"],
        ["--day", "2026-06-10", "--week", "2026-W24"],
        ["--day", "--day"],
        ["--day", "2026-06-10", "--day", "2026-06-09"],
        ["--days", "7", "--days", "14"],
    ]
    for args in bad:
        res = factory("kaizen", "daily-demo", *args)
        assert res.returncode != 0 and res.stdout == "" and "factory kaizen" in res.stderr, (args, res.stdout, res.stderr)


def test_daily_unreadable_input_and_malformed_usage_day_fail_closed():
    # Malformed usage day must not slip into the 7-day range check
    (HOME / "projects" / "edge").mkdir(parents=True)
    (HOME / "projects" / "edge" / "config.json").write_text(json.dumps({"repo": "your-org/project-edge"}))
    ejobs = HOME / "work" / "edge" / "jobs"
    (ejobs / "j1").mkdir(parents=True)
    (ejobs / "j1" / "usage.jsonl").write_text(
        json.dumps({"agent": "builder", "ok": False, "class": "limit", "cost_usd": 1.0, "day": "2026-06-05-junk"}) + "\n"
        + json.dumps({"agent": "builder", "ok": False, "class": "limit", "cost_usd": 1.0, "day": "2026-06-09"}) + "\n"
        + json.dumps({"agent": "builder", "ok": False, "class": "limit", "cost_usd": 1.0, "day": "2026-06-10"}) + "\n",
        encoding="utf-8",
    )
    res = factory("kaizen", "edge", "--day", "2026-06-10", "--json")
    assert res.returncode == 0 and res.stderr == "", res.stdout + res.stderr
    rep = json.loads(res.stdout)
    assert rep["lesson_candidates"] == [
        {"kind": "stage_limit", "pattern": "builder:limit", "stage": "builder", "limit": "limit",
         "count": 2, "jobs": ["j1"]},
    ], rep["lesson_candidates"]

    # Unreadable events.jsonl (a directory in its place) exits non-zero with nothing on stdout
    (ejobs / "events.jsonl").mkdir()
    bad_res = factory("kaizen", "edge", "--day", "2026-06-10", "--json")
    assert bad_res.returncode != 0 and bad_res.stdout == "" and bad_res.stderr.startswith("factory:"), \
        (bad_res.returncode, bad_res.stdout, bad_res.stderr)


if __name__ == "__main__":
    setup()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
