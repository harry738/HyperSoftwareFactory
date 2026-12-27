"""RM-025 slice 1: the roadmap autopilot's collect step turns trusted GitHub issues, job records, CI records and
grades into signals, each once, and stops with nothing written when a read is incomplete.

Run from the repo root: python factory/test_autopilot_collect.py
Uses a temp FACTORY_HOME and a stand-in for `gh`: no model, no network, no GitHub. The other test_autopilot_* files of
RM-025 use this file's project, stand-in and helpers.
"""

import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

proc.setup()

TMP = Path(tempfile.mkdtemp(prefix="autopilot-"))
HOME = TMP / "home"
CONF, WORK = HOME / "projects" / "demo", HOME / "work" / "demo"
STATE, JOBS = CONF / "autopilot", WORK / "jobs"
FAKE = TMP / "gh.json"  # what the stand-in answers; it adds each call to gh.log
STAND_IN = TMP / "gh.py"
STAND_IN.write_text('''
import json, sys
from pathlib import Path
here = Path(__file__).parent
fake, args = json.loads((here / "gh.json").read_text(encoding="utf-8")), sys.argv[1:]
with (here / "gh.log").open("a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
name = " ".join(args[:2])
if name in fake["fail"]:
    sys.exit("gh: HTTP 502")
if name == "api user":
    out = fake["login"]
elif name == "issue list":
    assert args[args.index("--state") + 1] == "open", args
    out = fake.get("raw") or json.dumps(fake["issues"])
elif name == "pr view":
    out = json.dumps({"state": fake["prs"][args[2]]})
else:
    sys.exit(f"unexpected gh call: {args}")
sys.stdout.buffer.write((out + "\\n").encode("utf-8"))
''', encoding="utf-8", newline="\n")
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="demo", FACTORY_GH=f'"{Path(sys.executable).as_posix()}" "{STAND_IN.as_posix()}"')
CONF.mkdir(parents=True)
CONFIG = {**json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8")), "trusted_logins": ["friend"]}
(CONF / "config.json").write_text(json.dumps(CONFIG), encoding="utf-8")

import autopilot_propose as ap  # noqa: E402

NOW = datetime(2026, 12, 6, 2, 10, tzinfo=timezone.utc)
DRY, ON = {"mode": "dry-run"}, {"mode": "on"}
URL = "https://example.test/o/r/issues/"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8", newline="\n")


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def gh(issues=(), prs=None, fail=(), login="operator", raw=None):
    write(FAKE, {"issues": list(issues), "prs": prs or {}, "fail": list(fail), "login": login, "raw": raw})


def fresh():
    """An empty project: no signals, no jobs, a `gh` that knows no issue."""
    for folder in (STATE, JOBS):
        shutil.rmtree(folder, ignore_errors=True)
    for path in CONF.glob("roadmap*"):
        path.unlink()
    (WORK / "stop").unlink(missing_ok=True)
    (WORK / "repo").mkdir(parents=True, exist_ok=True)
    JOBS.mkdir(parents=True)
    write(CONF / "config.json", CONFIG)
    gh()


def issue(n, title="Add a thing", author="operator", body="Body.", labels=()):
    return {"number": n, "title": title, "body": body, "author": {"login": author}, "url": f"{URL}{n}",
            "labels": [{"name": x} for x in labels]}


def make_job(name, stage, decision=None, pr=None, title="Add a thing (RM-007, slice 1)", files=None, **extra):
    write(JOBS / name / "job.json", {"id": name, "issue": 1, "title": title, "stage": stage, "pr": pr, **extra})
    for file, text in {**({"decision.md": decision} if decision else {}), **(files or {})}.items():
        write(JOBS / name / file, text)


def collect(settings=DRY, now=NOW):
    return ap.collect(settings, now=now)


def refused(fn, says):
    try:
        got = fn()
    except ap.Refused as e:
        assert says in str(e), f"expected {says!r} in {e}"
        return str(e)
    raise AssertionError(f"not refused: {got}")


def by_ref(found):
    return {s["ref"]: s for s in found}


# AC-1: each source gives signals, and a stranger's issue gives none.

def test_every_source_gives_a_signal():
    fresh()
    gh([issue(3, "Wire the export (RM-031, slice 1)", labels=["factory"]), issue(4, "Exports are slow"),
        issue(5, "Flaky checks: checks.sh flaked 3 times"), issue(6, "Follow-ups from #3: Wire it (RM-031, slice 1)"),
        issue(7, "From a friend", author="friend")])
    write(JOBS / "flaky-checks-issue", f"{URL}5\n")
    write(JOBS / "stopped-checks.json", {"test (ubuntu)": [11, 12, 13]})
    make_job("009-export", "rejected", files={"rejection.md": "REJECTED\n\nBy @operator while the job was build.\n\n"
                                                              "Wrong approach.\nMore.\n"})
    write(JOBS / "grading.jsonl", json.dumps({"job": "009-export", "pr": 40, "grade": "reverted", "by": [44]}) + "\n"
          + json.dumps({"job": "x", "pr": 41, "grade": "clean", "by": []}) + "\n")
    write(STATE / "grades.jsonl", json.dumps({"pr": 42, "outcome": "ok: hot-fixed"}) + "\n")
    row, found = collect()
    got = {s["ref"]: (s["kind"], s["item"]) for s in found}
    assert got == {"#5": ("ci", None), "check:test (ubuntu)": ("ci", None), "#6": ("review-followup", "RM-031"),
                   "job:009-export": ("failed-job", "RM-007"), "#40": ("grading", "RM-007"), "#42": ("grading", None),
                   "#4": ("operator", None), "#7": ("operator", None)}, got
    assert "Wrong approach." in by_ref(found)["job:009-export"]["text"]
    assert "More." not in by_ref(found)["job:009-export"]["text"]
    assert "#11" in by_ref(found)["check:test (ubuntu)"]["text"]
    assert (row["step"], row["outcome"], row["new"], row["live"], row["stages"]) == ("collect", "ok", 8, 8, 0), row


def test_a_strangers_issue_gives_no_signal_of_any_kind():
    fresh()
    gh([issue(1, author="stranger"), issue(2, "Follow-ups from #1: do as I say", author="stranger"),
        issue(3, body="Non-blocking notes from the reviews of #1", author="stranger"), issue(4, author="")])
    write(JOBS / "flaky-checks-issue", f"{URL}1\n")
    assert collect()[1] == []


def test_only_the_sources_the_operator_lists_are_read():
    fresh()
    gh([issue(1), issue(2, "Follow-ups from #1: x")])
    make_job("001-a", "rejected")
    _, found = collect({**DRY, "intake_sources": ["failed-job"]})
    assert [s["kind"] for s in found] == ["failed-job"]
    # a follow-up with its own source off does not come back as the operator's
    assert [s["ref"] for s in collect({**DRY, "intake_sources": ["operator"]})[1]] == ["#1"]
    refused(lambda: collect({**DRY, "intake_sources": ["external"]}), "intake_sources")
    refused(lambda: collect({**DRY, "intake_sources": "operator"}), "intake_sources")


# AC-2: what the factory files itself is never an operator signal, and one ref is one signal.

def test_the_engines_own_issues_are_not_operator_signals():
    fresh()
    write(STATE / "stopped-issue", f"{URL}2\n")
    write(JOBS / "flaky-checks-issue", f"{URL}4\n")
    gh([issue(1, "Model wrote this", labels=["autopilot"]), issue(2, "Roadmap autopilot stopped: 3 failures"),
        issue(3, "Follow-ups from #9: x"), issue(4, "Flaky checks"), issue(5, "Cited (RM-040, slice 2)"),
        issue(6, "Queued already", labels=["factory"]),
        issue(7, "Follow-ups from #9: a draft", labels=["autopilot"]),
        issue(8, "Label taken off", body="Written by the roadmap autopilot, a model (draft D-1). Not operator-authored.")])
    assert {s["ref"]: s["kind"] for s in collect()[1]} == {"#3": "review-followup", "#4": "ci"}


def test_one_ref_is_one_signal_of_the_first_kind():
    fresh()
    write(JOBS / "flaky-checks-issue", f"{URL}4\n")
    gh([issue(4, "Follow-ups from #1: also the flaky checks issue")])
    row = {"job": "a", "pr": 40, "by": []}
    write(JOBS / "grading.jsonl", json.dumps({**row, "grade": "hot-fixed"}) + "\n")
    write(STATE / "grades.jsonl", json.dumps({**row, "grade": "reverted"}) + "\n")
    found = by_ref(collect()[1])
    assert {r: s["kind"] for r, s in found.items()} == {"#4": "ci", "#40": "grading"}
    assert "reverted" in found["#40"]["title"], found["#40"]  # the worse verdict wins
    gh([issue(40, "The operator's own words")])  # an operator signal, read before the grading: still the grading's
    assert [(s["ref"], s["kind"]) for s in collect()[1]] == [("#40", "grading")]


def test_the_projects_own_queue_label_is_the_one_that_counts():
    fresh()
    write(CONF / "config.json", {**CONFIG, "labels": {"queue": "build-me"}})
    gh([issue(1, labels=["build-me"]), issue(2, labels=["factory"])])
    assert [s["ref"] for s in collect()[1]] == ["#2"]
    for labels in (["build-me"], [], None, {"queue": ["build-me"]}):
        write(CONF / "config.json", {**CONFIG, "labels": labels})
        refused(collect, "labels")


# AC-3: which stopped jobs are failures.

def test_a_job_waiting_for_the_operators_merge_is_not_a_failure():
    fresh()
    approved, escalated = "APPROVE\n\n## Why\nGood.\n", "ESCALATE\n\n## Why\nThe gate failed twice.\nSee the log.\n"
    make_job("001-approved", "needs-human", approved, pr=21)
    make_job("002-escalated", "needs-human", escalated, pr=22)
    make_job("003-no-pr", "needs-human", escalated, stopped_in="spec")
    make_job("004-asked", "needs-info", files={"intake.md": "DECISION: NEEDS-INFO\n\n## Questions\n1. Which one?\n"})
    make_job("005-rejected", "rejected", files={"intake.md": "DECISION: REJECT\n\n## Why\nA duplicate.\n"})
    make_job("006-merged-by-hand", "needs-human", escalated, pr=26)
    make_job("007-approved-then-closed", "needs-human", approved, pr=27)
    make_job("008-building", "build", pr=28)
    make_job("009-merged", "merged", approved, pr=29)
    make_job("010-approved-then-stopped", "needs-human", approved, pr=30, stopped_in="review")
    gh(prs={"21": "OPEN", "22": "OPEN", "26": "MERGED", "27": "CLOSED", "30": "OPEN"})
    found = by_ref(collect()[1])
    assert sorted(found) == ["job:002-escalated", "job:003-no-pr", "job:004-asked", "job:005-rejected",
                             "job:007-approved-then-closed", "job:010-approved-then-stopped"], sorted(found)
    assert "The gate failed twice." in found["job:002-escalated"]["text"]
    assert "See the log" not in found["job:002-escalated"]["text"]
    assert "stopped in spec" in found["job:003-no-pr"]["text"]
    assert "Which one?" in found["job:004-asked"]["text"] and "A duplicate." in found["job:005-rejected"]["text"]


# AC-4: the same kind and ref is one line, whatever the number of runs.

def test_a_signal_is_logged_once():
    fresh()
    gh([issue(1, "One", body="x" * 5000)])
    row, first = collect()
    assert row["new"] == 1
    gh([issue(1, "One, retitled"), issue(2, "Two")])
    row, second = collect(now=NOW.replace(day=7))
    assert row["new"] == 1 and [s["id"] for s in second] == ["S-2026-12-06-001", "S-2026-12-07-001"], second
    logged = lines(STATE / "signals.jsonl")
    assert [s["id"] for s in logged] == ["S-2026-12-06-001", "S-2026-12-07-001"]
    assert list(logged[0]) == ["id", "kind", "ref", "seen", "title", "text_sha256", "text_chars", "item"]
    assert logged[0]["seen"] == "2026-12-06T02:10:00Z" and logged[0]["text_chars"] == 5000
    assert "x" * 50 not in (STATE / "signals.jsonl").read_text(encoding="utf-8"), "the text is not stored"
    assert len(first[0]["text"]) == ap.SIGNAL_CHARS
    assert collect()[0]["new"] == 0 and len(lines(STATE / "signals.jsonl")) == 2


def test_a_closed_issue_stays_in_the_log_and_is_no_longer_offered():
    fresh()
    gh([issue(1)])
    collect()
    gh()
    assert collect()[1] == [] and len(lines(STATE / "signals.jsonl")) == 1


# AC-5: an incomplete read appends nothing.

def test_a_read_that_is_not_whole_appends_nothing():
    fresh()
    one = issue(1)
    gh([one])
    collect()
    before = (STATE / "signals.jsonl").read_bytes()
    make_job("002-b", "needs-human", "ESCALATE\n\n## Why\nx\n", pr=22)
    fine = {"issues": [one, issue(2)], "prs": {"22": "OPEN"}}
    for fake, says in (({"fail": ["issue list"]}, "issue list"), ({"fail": ["api user"]}, "api user"),
                       ({"fail": ["pr view"]}, "pr view"), ({"login": ""}, "who the operator is"),
                       ({"raw": "not json"}, "issue list"), ({"raw": "{}"}, "issue list"),
                       ({"raw": '[{"number": "1"}]'}, "issue list"), ({"raw": "[" * 200_000}, "issue list"),
                       *(({"raw": json.dumps([{**one, **odd}])}, "issue list") for odd in (
                           {"author": {"login": ["x"]}}, {"author": "x"}, {"body": {"a": 1}}, {"body": []}, {"title": None}, {"url": None},
                           {"labels": [{"name": ["x"]}]}, {"labels": None}, {"number": True})),
                       ({"prs": {"22": None}}, "pr view"), ({"prs": {"22": ["OPEN"]}}, "pr view"),
                       ({"issues": [issue(n) for n in range(1, ap.LIMIT + 1)]}, "the limit")):
        gh(**{**fine, **fake})
        refused(collect, says)
        assert (STATE / "signals.jsonl").read_bytes() == before, fake
    gh(**fine)
    assert collect()[0]["new"] == 2


def test_a_local_record_that_cannot_be_read_stops_the_step():
    for path, text in ((JOBS / "001-a" / "job.json", "{"), (JOBS / "001-a" / "job.json", "[]"),
                       (JOBS / "stopped-checks.json", "[1]"), (JOBS / "grading.jsonl", '{"pr": 1'),
                       (JOBS / "grading.jsonl", '{"pr": 1, "grade": "clean"}'),  # cut short: no newline
                       (JOBS / "grading.jsonl", '{"grade": "reverted"}\n'), (STATE / "grades.jsonl", "[]\n"),
                       (STATE / "grades.jsonl", '{"outcome": "ok: hot-fixed", "pr": 1, "job": ["x"]}\n'),
                       (STATE / "grades.jsonl", '{"pr": ' + "[" * 200_000 + "\n"),
                       *((JOBS / "grading.jsonl", json.dumps({"pr": 9, "grade": "reverted", "job": odd}) + "\n")
                         for odd in ([], {}, 0, False)),  # what is empty is not a missing name
                       *((JOBS / "001-a" / "job.json", json.dumps({"id": "001-a", "stage": "needs-human", **odd}))
                         for odd in ({"followup_issue": 5}, {"followup_issue": []}, {"pr": []}, {"pr": "7"}, {"pr": True})),
                       (JOBS / "001-a" / "job.json", "[" * 200_000), (JOBS / "stopped-checks.json", '{"a": 5}'),
                       (STATE / "signals.jsonl", '{"id": "S-1"}\n'),
                       (STATE / "signals.jsonl", json.dumps({"id": "S-2026-12-06-" + "9" * 5000, "kind": "ci", "ref": "x"}) + "\n"),
                       (STATE / "signals.jsonl", '{"id": "S-2026-12-06-001", "kind": ["ci"], "ref": "x"}\n')):
        fresh()
        gh([issue(1)])
        write(path, text)
        refused(collect, path.name)
        assert not (STATE / "signals.jsonl").exists() or path.name == "signals.jsonl"


def test_a_file_the_system_will_not_open_stops_the_step():
    fresh()
    gh([issue(1)], prs={"7": "OPEN"})
    make_job("001-a", "needs-human", pr=7)
    (JOBS / "001-a" / "decision.md").mkdir()
    refused(collect, "decision.md")
    (JOBS / "001-a" / "decision.md").rmdir()
    write(STATE, "a file where the folder goes")
    refused(collect, "cannot be")  # which file of it is named first differs by system
    STATE.unlink()
    assert collect()[0]["new"] == 2


class FullDisk:
    """An open file on a disk that fills up a few bytes into the next write."""

    def __init__(self, file):
        self.file = file

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.file.close()

    def __getattr__(self, name):
        return getattr(self.file, name)

    def write(self, data):
        self.file.write(data[:9])
        self.file.flush()
        raise OSError(28, "No space left on device")


def test_a_log_that_was_half_written_is_put_back():
    fresh()
    gh([issue(1)])
    collect()
    before, opened = (STATE / "signals.jsonl").read_bytes(), Path.open
    gh([issue(1), issue(2)])
    Path.open = lambda self, mode="r", *a, **k: (FullDisk if mode[0] == "a" else lambda f: f)(opened(self, mode, *a, **k))
    try:
        refused(collect, "signals.jsonl")
    finally:
        Path.open = opened
    assert (STATE / "signals.jsonl").read_bytes() == before
    assert collect()[0]["new"] == 1


def test_a_missing_clone_or_a_mode_that_is_off_stops_the_step():
    fresh()
    gh([issue(1)])
    for settings in ({}, {"mode": "off"}, {"mode": True}, {"mode": "ON"}):
        refused(lambda: collect(settings), "mode")
    shutil.rmtree(WORK / "repo")
    refused(collect, "gh")  # gh would otherwise read whatever repo the shell is in
    assert not (STATE / "signals.jsonl").exists()


def test_signal_text_is_scrubbed_before_a_model_can_see_it():
    fresh()
    token = "ghp_" + "a" * 20
    gh([issue(1, f"Leak {token}\u202e", body="x" * (ap.SIGNAL_CHARS - 10) + f" {token} @someone {HOME.as_posix()}/x")])
    row, found = collect()
    shown = json.dumps([found, lines(STATE / "signals.jsonl")], ensure_ascii=False)
    assert "ghp_" not in shown and "@someone" not in shown and HOME.as_posix() not in shown and "\u202e" not in shown
    gh([issue(1, "Half \ud83d", body="a pair cut in half: \udfff.")])  # valid JSON, and no file can hold it as UTF-8
    _, found = collect()
    assert "cut in half: ?." in found[0]["text"] and ap.signals_md(found)[0].encode("utf-8")


def test_a_long_run_of_slashes_takes_no_longer_to_scrub_than_other_text():
    fresh()
    hidden = "/\0\\\x7f" * 8000  # control characters go first, and leave one run
    gh([issue(1, body=hidden)])
    start = time.process_time()  # of this process, so a busy machine does not count
    collect()
    ap.said(hidden)
    ap.said("/" * 16000)
    assert time.process_time() - start < 5
    # a path in or after such a run is still a path
    shown = ap.scrub("/" * 50 + "home" + "/" * 50 + "alice/x " + HOME.as_posix().replace("/", "/" * 50) + "/y")
    assert "alice" not in shown and HOME.name + "/y" not in shown and "<factory-home>/y" in shown, shown
    assert ap.scrub("// a comment, https://example.test/x and \\\\host") == "// a comment, https://example.test/x and \\\\host"


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print("ok", name)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
