"""`factory kaizen` ratchet gaps (RM-111, #389): escapes in jobs/grading.jsonl and escape / work-loss rows in
journal/rows.jsonl with no jobs/ratchet.jsonl row holding both a guard and a test. Fixture files only.

Run from anywhere: python factory/test_ratchet_check.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import kaizen  # noqa: E402

HOME = Path(tempfile.mkdtemp(prefix="factory-ratchet-test-")) / "home"
JOBS = HOME / "work" / "demo" / "jobs"
EXPECTED = [
    {"ref": "j-rev", "kind": "reverted", "at": "2026-01-02T00:00:00Z", "missing": ["guard", "test"]},
    {"ref": "WL-1", "kind": "work-loss", "at": "2026-03-01T09:00:00Z", "missing": ["test"]},
    {"ref": "E-2", "kind": "escape", "at": "2026-04-01T09:00:00Z", "missing": ["guard"]},
]


def lines(*rows):  # garbage, including a line that is not UTF-8, is skipped
    return "".join(json.dumps(r) + "\n" for r in rows).encode() + b"not json\n[1, 2]\n\xff\xfe garbage\n"


def setup():
    for p in ("demo", "empty"):
        (HOME / "projects" / p).mkdir(parents=True)
        (HOME / "projects" / p / "config.json").write_text(json.dumps({"repo": "your-org/project-alpha"}))
    JOBS.mkdir(parents=True)
    (JOBS / "events.jsonl").write_text(json.dumps({  # one merged job, so --day 2026-06-10 has activity
        "at": "2026-06-10T12:00:00Z", "job": "j-day", "issue": 7, "from": "merging", "to": "merged", "round": 1,
    }) + "\n", encoding="utf-8")
    (JOBS / "grading.jsonl").write_bytes(lines(
        {"at": "2026-01-02T00:00:00Z", "job": "j-rev", "pr": 1, "grade": "reverted", "by": [2]},  # older than any window
        {"at": "2026-01-03T00:00:00Z", "job": "j-hot", "pr": 3, "grade": "hot-fixed", "by": [4]},
        {"at": "2026-01-04T00:00:00Z", "job": "j-clean", "pr": 5, "grade": "clean", "by": []},
    ))
    (JOBS.parent / "journal").mkdir()
    (JOBS.parent / "journal" / "rows.jsonl").write_bytes(lines(
        {"v": 1, "day": "2026-03-01", "at": "2026-03-01T09:00:00Z", "heading": "didnt_work", "kind": "work-loss",
         "ref": "WL-1", "source": "operator", "text": "lost a worktree"},
        {"v": 1, "day": "2026-03-02", "at": "2026-03-02T09:00:00Z", "heading": "worked", "kind": "merged",
         "ref": "W-1", "job": "j-ok", "source": "events", "text": "merged"},
        {"v": 1, "day": "2026-04-01", "at": "2026-04-01T09:00:00Z", "heading": "didnt_work", "kind": "escape",
         "ref": "E-2", "source": "operator", "text": "bug shipped"},
    ))
    (JOBS / "ratchet.jsonl").write_bytes(lines(
        {"ref": "j-hot", "kind": "hot-fixed", "guard": "checks.sh: lint", "test": "test_x.py", "commit": "abc"},
        {"ref": "WL-1", "kind": "work-loss", "guard": "hooks/guard.py", "test": "  "},  # whitespace is empty
        {"ref": "E-2", "kind": "escape", "guard": "gate rule", "test": ""},
        {"ref": "E-2", "kind": "escape", "guard": "", "test": "test_e2.py"},  # split rows never link; last tie wins
    ))


def factory(*args):
    env = {**os.environ, "FACTORY_HOME": str(HOME), "PYTHONUTF8": "1"}
    return subprocess.run([sys.executable, str(BIN / "factory"), *args], env=env, capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)


def files():
    return sorted(p.relative_to(HOME).as_posix() for p in HOME.rglob("*"))


def test_gaps_in_weekly_and_daily_json_cover_old_incidents():
    before = files()
    for args in ((), ("--days", "1"), ("--day", "2026-06-10")):
        res = factory("kaizen", "demo", *args, "--json")
        assert res.returncode == 0 and res.stderr == "", res.stdout + res.stderr
        assert json.loads(res.stdout)["ratchet_gaps"] == EXPECTED, (args, res.stdout)
    assert files() == before, "kaizen must not write any files"


def test_gaps_in_text_on_days_with_and_without_activity():
    week = factory("kaizen", "demo")
    day = factory("kaizen", "demo", "--day", "2026-06-10")
    quiet = factory("kaizen", "demo", "--day", "2026-06-11")
    want = ["", "Ratchet gaps", "  j-rev  reverted  missing guard, test", "  WL-1  work-loss  missing test",
            "  E-2  escape  missing guard"]
    for res in (week, day, quiet):
        assert res.returncode == 0 and res.stderr == "", res.stdout + res.stderr
        assert res.stdout.splitlines()[-5:] == want, res.stdout
    assert "no activity" not in day.stdout and "  j-day  #7  rounds 1" in day.stdout, day.stdout
    assert "no activity" in quiet.stdout.splitlines()[0], quiet.stdout
    for never in ("j-hot", "j-clean", "W-1"):
        assert never not in week.stdout + day.stdout + quiet.stdout, never


def test_line_separators_inside_a_row_do_not_hide_it():
    jobs = Path(tempfile.mkdtemp(prefix="factory-ratchet-sep-")) / "p" / "jobs"
    (jobs.parent / "journal").mkdir(parents=True)
    (jobs.parent / "journal" / "rows.jsonl").write_bytes("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in (
        {"at": "2026-05-01T00:00:00Z", "kind": "work-loss", "ref": "WL-9", "text": "pasted line"},
        {"at": "2026-05-02T00:00:00Z", "kind": "escape", "ref": "E-9", "text": "nel\x85and para"},
    )).encode("utf-8"))
    assert [(g["ref"], g["missing"]) for g in kaizen.ratchet_gaps(jobs)] == \
        [("WL-9", ["guard", "test"]), ("E-9", ["guard", "test"])]


def test_no_input_files_prints_none():
    for args in ((), ("--day", "2026-06-10")):
        res = factory("kaizen", "empty", *args)
        assert res.returncode == 0 and res.stdout.splitlines()[-3:] == ["", "Ratchet gaps", "  none"], res.stdout
        jres = factory("kaizen", "empty", *args, "--json")
        assert json.loads(jres.stdout)["ratchet_gaps"] == [], jres.stdout


def test_no_process_call():
    def refuse(*a, **k):
        raise AssertionError("ratchet_gaps must not start a process")
    saved = subprocess.Popen, subprocess.run
    subprocess.Popen = subprocess.run = refuse
    try:
        gaps = kaizen.ratchet_gaps(JOBS)
    finally:
        subprocess.Popen, subprocess.run = saved
    assert gaps == EXPECTED, gaps


def test_unreadable_ratchet_file_fails_closed():
    jobs = HOME / "work" / "empty" / "jobs"
    (jobs / "ratchet.jsonl").mkdir(parents=True)  # a directory in its place
    res = factory("kaizen", "empty", "--json")
    assert res.returncode != 0 and res.stdout == "" and res.stderr.startswith("factory:"), (res.stdout, res.stderr)


if __name__ == "__main__":
    setup()
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
