"""`factory kaizen <project> [--days N] [--json]` (RM-068): the weekly report from fixture events.jsonl and usage.jsonl rows.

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


if __name__ == "__main__":
    setup()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
