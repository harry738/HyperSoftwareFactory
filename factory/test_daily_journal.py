"""`factory kaizen <project> --day YYYY-MM-DD --write` (RM-110, #365): the daily journal file
work/<project>/journal/YYYY-MM-DD.md, built from fixture events.jsonl, usage.jsonl, flakes.jsonl and job records.

Run from anywhere: python factory/test_daily_journal.py
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import kaizen  # noqa: E402

HOME = Path(tempfile.mkdtemp(prefix="factory-journal-test-")) / "home"
WORK = HOME / "work" / "demo"
JOBS = WORK / "jobs"
DAY = "2026-12-01"
JOURNAL = WORK / "journal" / f"{DAY}.md"
HEADINGS = ["## What Worked", "## What Didn't Work", "## What To Do Better Next Time"]


def setup():
    (HOME / "projects" / "demo").mkdir(parents=True)
    (HOME / "projects" / "demo" / "config.json").write_text(json.dumps({"repo": "your-org/project-alpha"}))
    events = [
        {"at": f"{DAY}T01:00:00Z", "job": "a", "from": None, "to": "intake", "issue": 11, "round": 1},
        {"at": f"{DAY}T05:00:00Z", "job": "a", "from": "merging", "to": "merged", "round": 2},
        {"at": f"{DAY}T02:00:00Z", "job": "b", "from": None, "to": "intake", "issue": 12, "round": 1},
        {"at": f"{DAY}T06:00:00Z", "job": "b", "from": "build", "to": "needs-human", "round": 2,
         "stop_reason": "timeout"},
        {"at": "2026-12-02T01:00:00Z", "job": "c", "from": None, "to": "intake", "issue": 13, "round": 1},
    ]
    JOBS.mkdir(parents=True)
    (JOBS / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    usage = {"a": [{"ok": True, "cost_usd": 1.25, "day": DAY, "agent": "builder", "round": 1},
                   {"ok": False, "cost_usd": 0.5, "day": DAY, "agent": "reviewer", "round": 1, "class": "timeout",
                    "why": "ran out\nof time"}],
             "b": [{"ok": False, "cost_usd": 2.0, "day": DAY, "agent": "builder", "round": 2, "class": "timeout"}]}
    for jid, runs in usage.items():
        (JOBS / jid).mkdir()
        (JOBS / jid / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs))
    (JOBS / "c").mkdir()
    (JOBS / "c" / "job.json").write_text(json.dumps({"issue": 13}))  # issue from the job record, not an event
    (JOBS / "flakes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [
        {"day": DAY, "job": "a", "check": "checks.sh", "round": 1},
        {"day": DAY, "job": "c", "check": "checks.sh", "round": 1}]))


def factory(*args):
    env = {**os.environ, "FACTORY_HOME": str(HOME), "PYTHONUTF8": "1"}
    return subprocess.run([sys.executable, str(BIN / "factory"), *args], env=env, capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)


def write():
    res = factory("kaizen", "demo", "--day", DAY, "--write")
    assert res.returncode == 0, res.stdout + res.stderr
    assert JOURNAL.is_file() and str(JOURNAL.name) in res.stdout, res.stdout
    return JOURNAL.read_bytes()


def test_ac1_writes_the_day_file_with_exactly_three_headings():
    body = write().decode("utf-8")
    heads = [line for line in body.splitlines() if line.startswith("#")]
    assert heads == HEADINGS, heads
    sections = re.split(r"^## .*$", body, flags=re.M)[1:]
    worked, didnt, better = sections
    assert "job a, issue #11: merged, rounds 2, 240 min, $1.75" in worked, worked
    assert "job b, issue #12: build -> needs-human (timeout)" in didnt, didnt
    assert "job a, issue #11: stage reviewer round 1 failed (timeout: ran out of time)" in didnt, didnt
    assert "job a, issue #11; job c, issue #13: flaky check checks.sh, 2 re-runs" in didnt, didnt
    assert "failure class timeout, 3x in 2026-11-24..2026-12-01" in better, better


def test_ac2_same_inputs_same_bytes_and_only_that_day_is_replaced():
    other = WORK / "journal" / "2026-11-30.md"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b"kept\n")
    first = write()
    assert write() == first, "re-run changed the bytes"
    assert b"\r" not in first and not re.search(rb"T[0-9]{2}:[0-9]{2}", first), first
    assert re.findall(rb"[0-9]{4}-[0-9]{2}-[0-9]{2}", first) and all(
        d in (b"2026-12-01", b"2026-11-24") for d in re.findall(rb"[0-9]{4}-[0-9]{2}-[0-9]{2}", first)), first
    assert other.read_bytes() == b"kept\n"
    assert sorted(p.name for p in other.parent.iterdir()) == ["2026-11-30.md", f"{DAY}.md"], "a temp file was left"
    with open(JOBS / "events.jsonl", "a") as f:  # a new move on that day: the re-run replaces the file
        f.write(json.dumps({"at": f"{DAY}T09:00:00Z", "job": "c", "from": "review", "to": "rejected",
                            "reason": "scope"}) + "\n")
    third = write()
    assert third != first and b"job c, issue #13: review -> rejected (scope)" in third, third
    assert other.read_bytes() == b"kept\n"


def test_ac3_every_line_links_its_job_and_issue():
    lines = [line for line in write().decode("utf-8").splitlines() if line.startswith("- ") and line != "- none"]
    assert len(lines) >= 5, lines
    for line in lines:
        assert re.match(r"^- job [a-z]+, issue #[0-9]+(; job [a-z]+, issue #[0-9]+)*: \S", line), line


def test_ac4_no_model_or_process_call():
    def refuse(*a, **k):
        raise AssertionError("journal must not start a process")
    saved = subprocess.Popen, subprocess.run
    subprocess.Popen = subprocess.run = refuse
    try:
        rep = kaizen.daily_report(JOBS, DAY)
        path = kaizen.write_journal(JOBS, rep)
    finally:
        subprocess.Popen, subprocess.run = saved
    assert path == JOURNAL and path.read_text(encoding="utf-8").startswith(f"Engineering journal, {DAY} (UTC)")


def test_an_empty_day_still_has_three_headings_and_none():
    res = factory("kaizen", "demo", "--day", "2026-01-01", "--write")
    assert res.returncode == 0, res.stdout + res.stderr
    body = (WORK / "journal" / "2026-01-01.md").read_text(encoding="utf-8")
    assert [line for line in body.splitlines() if line.startswith("#")] == HEADINGS, body
    assert body.count("- none") == 3, body


def test_write_needs_day_and_refuses_json():
    for args in (["--write"], ["--days", "7", "--write"], ["--day", DAY, "--write", "--json"],
                 ["--day", DAY, "--write", "--write"]):
        assert factory("kaizen", "demo", *args).returncode != 0, args
    res = factory("kaizen", "demo", "--write", "--day", DAY)
    assert res.returncode == 0, res.stdout + res.stderr


if __name__ == "__main__":
    setup()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
