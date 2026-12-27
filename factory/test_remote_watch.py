"""The remote watchdog (RM-067, slice 2a): factory/bin/remote.py scan() turns the files the engine already writes into
alerts, each once, and changes none of them. Fixture homes in a temporary folder: no network, no Telegram, no model.

Run from anywhere: python factory/test_remote_watch.py
"""

import copy
import hashlib
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import remote  # noqa: E402

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
LATER = "2026-12-06T15:00:00Z"  # a quota window that has not reset yet
WATCHING = "watching {} from now; earlier events are not alerted"


def at(minutes=0):
    return (NOW + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Home:
    """A factory home with projects alpha and beta, the scan state it reached, and the minute it is."""

    def __init__(self, remote_block=None, central=None, projects=("alpha", "beta")):
        self.home = Path(tempfile.mkdtemp(prefix="factory-remote-watch-")) / "home"
        self.block = {"enabled": True, "telegram": {"user_id": 1001, "chat_id": 1001}, "projects": list(projects),
                      "commands": [], **(remote_block or {})}
        self.central, self.state, self.minute = central or {}, {"locked": False, "flooded": False}, 0
        for project in projects:
            self.jobs(project).mkdir(parents=True)
            self.config(project)
        self.save()

    def save(self):
        (self.home / "config.json").write_text(json.dumps({**self.central, "remote": self.block}), encoding="utf-8")

    def jobs(self, project="alpha"):
        return self.home / "work" / project / "jobs"

    def config(self, project="alpha", **settings):
        folder = self.home / "projects" / project
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.json").write_text(json.dumps(settings), encoding="utf-8")

    def event(self, *rows, project="alpha", end="\n"):
        with (self.jobs(project) / "events.jsonl").open("a", encoding="utf-8", newline="") as f:
            for row in rows:
                f.write((row if isinstance(row, str) else json.dumps(row)) + end)

    def write(self, name, value, project="alpha"):
        """A file under work/<project>/, as JSON unless it is text already."""
        path = self.home / "work" / project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
        return path

    def scan(self, minutes=1):
        """The next scan's messages; .result is the heartbeat's scan field."""
        self.minute += minutes
        before = copy.deepcopy(self.state)
        messages, state, self.result = remote.scan(self.home, self.state, NOW + timedelta(minutes=self.minute))
        assert self.state == before, "scan changed the state it was given"
        self.state = json.loads(json.dumps(state))  # as state.json would give it back
        return messages

    def keys(self, minutes=1):
        return [m["key"] or m["text"] for m in self.scan(minutes)]


def move(job, old, new, round=1, **more):
    return {"at": at(), "job": job, "issue": 4, "from": old, "to": new, "round": round, "cost_usd": 3.1, "pr": 12,
            "stopped_in": None, "why": None, **more}


def started(**kw):
    h = Home(**kw)
    assert h.keys() == [WATCHING.format(p) for p in h.block["projects"]], "the first scan sends one notice per project"
    return h


def tree(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "folder"
            for p in folder.rglob("*")}


def test_each_alert_in_the_table_once_and_work_is_untouched():
    h = started()
    h.config(daily_budget_usd=10)
    h.event(move("004-dark-mode", "build", "needs-human", 2, stopped_in="build", why="the time limit\nand more"),
            move("005-login", "intake", "needs-info"), move("006-export", "review", "approve", 3),
            move("007-search", "merging", "merged"), move("008-spam", "intake", "rejected"),
            move("009-quiet", "spec", "build"),  # a stage change nobody waits for
            {"type": "ci-rerun", "at": at(), "job": "009-quiet", "to": "needs-human"},  # not a stage change
            {"at": at(), "approval": "stop", "target": "004-dark-mode", "hash": "0" * 16, "ok": True})
    h.write("jobs/stopped-checks.json", {"lint": [1, 2, 3]})
    h.write("jobs/red-base.json", ["test (ubuntu)"])
    h.write("quota-status.json", {"5h": {"utilization": 0.96, "reset_at": LATER, "status": "allowed"},
                                  "7d": {"utilization": 0.5, "reset_at": LATER}, "observed_at": at(), "blind": True})
    h.write("jobs/004-dark-mode/usage.jsonl", json.dumps({"day": "2026-12-06", "cost_usd": 10.5}) + "\n")
    before = tree(h.home)
    messages = h.scan()
    sha = hashlib.sha256((h.jobs() / "red-base.json").read_bytes()).hexdigest()
    assert [(m["severity"], m["key"]) for m in messages] == [
        ("high", "nh:alpha:004-dark-mode:2"), ("warning", "ni:alpha:005-login"), ("info", "ap:alpha:006-export:3"),
        ("info", "end:alpha:007-search"), ("info", "end:alpha:008-spam"), ("critical", "line:alpha:lint"),
        ("high", f"red:alpha:{sha}"), ("warning", f"quota:alpha:5h:{LATER}"), ("warning", f"quota:alpha:blind:{at()}"),
        ("warning", "budget:alpha:2026-12-06")], messages
    assert all(m["kind"] == "alert" and m["text"].startswith("alpha") for m in messages), messages
    text = messages[0]["text"]
    for part in ("004-dark-mode", "needs-human", "stopped in build", "round 2", "PR #12", "$3.10", "the time limit"):
        assert part in text, (part, text)
    assert "and more" not in text, text  # only a reason's first line
    assert "lint" in messages[5]["text"] and "#1, #2, #3" in messages[5]["text"]
    assert h.result == {"at": at(2), "ok": True, "errors": {}}
    assert h.keys() == [], "a second scan repeats nothing"
    assert tree(h.home) == before, "the scan changed the factory home"


def test_a_new_project_starts_at_the_present():
    h = Home()
    h.config(daily_budget_usd=1)
    h.event(move("001-old", "build", "needs-human"))
    h.write("jobs/stopped-checks.json", {"lint": [1, 2, 3]})
    h.write("jobs/red-base.json", ["lint"])
    h.write("quota-status.json", {"5h": {"utilization": 1.0, "reset_at": LATER}, "blind": True, "observed_at": at(-9)})
    h.write("jobs/001-old/usage.jsonl", json.dumps({"day": "2026-12-06", "cost_usd": 5}) + "\n")
    messages = h.scan()
    assert [(m["kind"], m["text"]) for m in messages] == [("notice", WATCHING.format(p)) for p in ("alpha", "beta")]
    assert all(m["key"] is None and m["severity"] is None for m in messages)
    assert h.keys() == []
    h.event(move("002-new", "build", "needs-human"))
    h.write("jobs/stopped-checks.json", {})
    assert h.keys() == ["nh:alpha:002-new:1", f"line-ok:alpha:lint:{at(3)}"]


def test_a_project_taken_off_the_list_and_put_back_starts_again():
    h = started()
    h.block["projects"] = ["beta"]
    h.save()
    assert h.keys() == [] and list(h.state["watch"]) == ["beta"]
    h.event(move("001-while-away", "build", "needs-human"))
    h.block["projects"] = ["beta", "alpha"]
    h.save()
    assert h.keys() == [WATCHING.format("alpha")]
    assert h.keys() == []


def test_the_first_event_of_a_project_with_no_file_yet():
    h = started()
    h.event(move("001-first", "intake", "needs-info"))
    assert h.keys() == ["ni:alpha:001-first"]


def test_a_replaced_events_file_is_not_read_from_the_start():
    long_row = move("003-other", "build", "needs-human", why="x" * 400)
    for what, content in {
        "shorter": [move("001", "build", "needs-human")],
        "longer, another first line": [long_row] * 6,
        "the same first line, other rows": [move("001-a", "build", "gate"), long_row, long_row, long_row],
        "empty": [],
    }.items():
        h = Home()
        h.event(move("001-a", "build", "gate"), move("001-a", "gate", "review"), move("001-a", "review", "build", 2))
        h.scan()
        (h.jobs() / "events.jsonl").unlink()
        h.write("jobs/events.jsonl", "")
        h.event(*content)
        messages = h.scan()
        assert len(messages) == 1 and messages[0]["kind"] == "notice" and "may have been missed" in messages[0]["text"], \
            (what, messages)
        assert h.keys() == [], what
        h.event(move("009-next", "build", "needs-human"))
        assert h.keys() == ["nh:alpha:009-next:1"], what


def test_an_events_file_of_the_same_length_with_another_first_line():
    h = Home()
    h.event(move("001-a", "build", "gate"), move("001-a", "gate", "needs-human"))
    h.scan()
    path = h.jobs() / "events.jsonl"
    size = path.stat().st_size
    path.write_bytes(path.read_bytes().replace(b"001-a", b"002-b"))
    assert path.stat().st_size == size
    messages = h.scan()
    assert [m["kind"] for m in messages] == ["notice"], messages


def test_an_events_file_that_goes_away_and_comes_back():
    h = Home()
    h.event(move("001-a", "build", "gate"))
    h.scan()
    path = h.jobs() / "events.jsonl"
    kept = path.read_bytes()
    path.unlink()
    assert h.keys() == ["scan:alpha:events.jsonl is gone"] and h.result["ok"] is False
    assert h.keys() == []
    path.write_bytes(kept)
    h.event(move("001-a", "gate", "needs-human"))
    assert h.keys() == ["nh:alpha:001-a:1"], "what was written meanwhile is still alerted, and history is not"


def test_an_events_file_that_could_not_be_read_at_first():
    h = Home()
    path = h.jobs() / "events.jsonl"
    path.mkdir()  # opening it fails, as a file with the wrong owner would
    found = h.keys()
    assert found[0] == WATCHING.format("alpha") and found[1].startswith("scan:alpha:events.jsonl: "), found
    path.rmdir()
    h.event(move("001-old", "build", "needs-human"))
    assert h.keys() == [], "rows from before the first good read are history"
    h.event(move("002-new", "build", "needs-human"))
    assert h.keys() == ["nh:alpha:002-new:1"]


def test_a_half_written_last_line_waits():
    h = started()
    row = json.dumps(move("004-dark-mode", "build", "needs-human"))
    h.event(move("003-x", "build", "needs-human"))
    h.event(row[:40], end="")
    assert h.keys() == ["nh:alpha:003-x:1"] and h.result["ok"] is True
    h.event(row[40:])
    assert h.keys() == ["nh:alpha:004-dark-mode:1"]
    h = Home()  # and a project whose file ends in half a row when it is first seen
    h.event(move("003-x", "build", "needs-human"))
    h.event(row[:40], end="")
    h.scan()
    h.event(row[40:])
    assert h.keys() == ["nh:alpha:004-dark-mode:1"] and h.result["ok"] is True


def test_a_condition_that_comes_back_is_alerted_again():
    """The dedupe key is dropped when what it stands for ends: a job retried in the same round and stopped again."""
    h = started()
    h.event(move("004-x", "build", "needs-human"))
    assert h.keys() == ["nh:alpha:004-x:1"]
    h.event(move("004-x", "needs-human", "build"), move("004-x", "build", "needs-human"))
    assert h.keys() == ["nh:alpha:004-x:1"]
    h.event(move("004-x", "build", "needs-human"))  # the same row again, and the job never left
    assert h.keys() == []
    h.event(move("005-y", "intake", "needs-info"))
    assert h.keys() == ["ni:alpha:005-y"]
    h.event(move("005-y", "needs-info", "intake"), move("005-y", "intake", "needs-info"))
    assert h.keys() == ["ni:alpha:005-y"]
    for _ in range(2):
        h.write("jobs/stopped-checks.json", {"lint": [1, 2, 3]})
        red = h.write("jobs/red-base.json", ["lint"])
        found = h.keys()
        assert found[0] == "line:alpha:lint" and found[1].startswith("red:alpha:") and len(found) == 2, found
        h.write("jobs/stopped-checks.json", {})
        red.unlink()
        assert h.keys() == [f"line-ok:alpha:lint:{at(h.minute)}"]


def test_a_red_base_that_changes():
    h = started()
    h.write("jobs/red-base.json", ["lint"])
    first = h.scan()
    h.write("jobs/red-base.json", ["lint", "test"])
    second = h.scan()
    assert len(first) == len(second) == 1 and first[0]["key"] != second[0]["key"] and "lint, test" in second[0]["text"]


def test_quota_follows_the_projects_threshold():
    def due(central, project, used, reset=LATER, window="5h"):
        h = started(central=central)
        h.config(**project)
        h.write("quota-status.json", {window: {"utilization": used, "reset_at": reset}, "blind": False})
        return h.keys()
    alert = [f"quota:alpha:5h:{LATER}"]
    assert due({}, {}, 0.95) == alert and due({}, {}, 0.94) == []
    assert due({}, {"quota_5h_pct": 80}, 0.81) == alert and due({}, {"quota_5h_pct": 80}, 0.79) == []
    assert due({"quota_5h_pct": 70}, {"quota_5h_pct": 70}, 0.71) == alert
    assert due({"quota_5h_pct": 70}, {}, 0.71) == alert
    assert due({"quota_5h_pct": 70}, {"quota_5h_pct": 99}, 0.71) == alert  # never raised by the project
    assert due({}, {"quota_5h_pct": 80}, 0.9, window="7d") == []  # the other window keeps its own
    assert due({}, {}, 1.0, reset=at(-1)) == []  # that window has reset
    assert due({}, {}, True) == [] and due({}, {}, "1.0") == []
    assert due({}, {}, float("nan")) == [] and due({}, {}, float("inf")) == []
    for bad in (0, 101, "80", True, None):
        assert due({}, {"quota_5h_pct": bad}, 1.0) == [
            "scan:alpha:config.json: quota_5h_pct is not a percentage from 1 to 100"], bad


def test_quota_alerts_once_per_window():
    h = started()
    for used in (0.96, 0.98, 0.90, 0.97):  # a reading that dips and comes back is the same window
        h.write("quota-status.json", {"5h": {"utilization": used, "reset_at": LATER}, "blind": False})
        found = h.keys()
        assert found == ([f"quota:alpha:5h:{LATER}"] if used == 0.96 else []), (used, found)
    reset = "2026-12-06T20:00:00Z"
    h.write("quota-status.json", {"5h": {"utilization": 0.96, "reset_at": reset}, "blind": False})
    assert h.keys() == [f"quota:alpha:5h:{reset}"]


def test_budget_once_a_day_from_the_rows_that_can_be_read():
    h = started()
    h.config(daily_budget_usd=2)
    h.write("jobs/001/usage.jsonl", "\n".join([
        json.dumps({"day": "2026-12-05", "cost_usd": 50}), json.dumps({"day": "2026-12-06", "cost_usd": 1.5}),
        json.dumps({"day": "2026-12-06", "cost_usd": None}), '{"day": "2026-12-06", "cost_usd": NaN}', "[1]", '{"day": "20']))
    assert h.keys() == []
    h.write("jobs/002/usage.jsonl", json.dumps({"day": "2026-12-06", "cost_usd": 0.5}) + "\n")
    messages = h.scan()
    assert [m["key"] for m in messages] == ["budget:alpha:2026-12-06"] and "$2.00" in messages[0]["text"], messages
    assert h.keys() == [] and h.keys(minutes=24 * 60) == []  # the next day starts at nothing spent
    h.write("jobs/002/usage.jsonl", json.dumps({"day": "2026-12-07", "cost_usd": 3}) + "\n")
    assert h.keys() == ["budget:alpha:2026-12-07"]
    h.config(daily_budget_usd="2")
    assert h.keys() == ["scan:alpha:config.json: daily_budget_usd is not a number"]


def test_line_quiet():
    h = started(remote_block={"alerts": {"quiet_minutes": 30}})
    h.write("jobs/004-x/job.json", {"id": "004-x", "stage": "needs-human"})
    h.event(move("004-x", "build", "gate", at=at(1)))
    assert h.keys() == [] and h.keys(minutes=40) == []  # a job that waits for a person is not a working one
    for stage in ("needs-info", "approve", "merged", "rejected"):
        h.write("jobs/004-x/job.json", {"id": "004-x", "stage": stage})
        assert h.keys() == [], stage
    h.write("jobs/004-x/job.json", {"id": "004-x", "stage": "build"})
    h.write("stop", "Paused by the operator.\n")
    assert h.keys() == []  # paused on purpose
    (h.home / "work" / "alpha" / "stop").unlink()
    messages = h.scan()
    assert [(m["severity"], m["key"]) for m in messages] == [("warning", f"quiet:alpha:{at(1)}")], messages
    assert h.keys() == []
    h.event({"at": at(h.minute), "type": "ci-rerun", "job": "004-x"})  # any row says something still runs
    assert h.keys() == [] and h.keys(minutes=28) == []
    assert h.keys(minutes=3) == [f"quiet:alpha:{at(h.minute - 32)}"]


def test_a_new_project_is_quiet_from_now_not_from_its_last_event():
    h = Home(remote_block={"alerts": {"quiet_minutes": 30}})
    h.event(move("004-x", "gate", "build", at=at(-600)))
    h.write("jobs/004-x/job.json", {"id": "004-x", "stage": "build"})
    h.scan()
    assert h.keys(minutes=29) == [] and h.keys(minutes=1) == [f"quiet:alpha:{at(1)}"]


def test_garbage_in_one_project_hides_nothing():
    for name, bad in {"jobs/stopped-checks.json": "{", "jobs/red-base.json": '{"a": 1}', "quota-status.json": "[]",
                      "jobs/stopped-checks.json ": "[" * 30000}.items():
        h = started()
        path = h.write(name.strip(), bad)
        h.event(move("001-a", "build", "needs-human"))
        h.event(move("002-b", "build", "needs-human"), project="beta")
        messages = h.scan()
        found = {m["key"]: m for m in messages}
        failed = [k for k in found if k.startswith("scan:alpha:")]
        assert len(failed) == 1 and path.name in failed[0] and found[failed[0]]["severity"] == "high", found
        assert "nh:beta:002-b:1" in found, "the other project was not scanned"
        assert "nh:alpha:001-a:1" in found, "one bad file hid the project's other alerts"
        assert len(messages) == 3, messages
        assert h.result["ok"] is False and list(h.result["errors"]) == ["alpha"], h.result
        assert path.name in h.result["errors"]["alpha"]
        assert h.keys() == [] and h.result["ok"] is False  # said once, still failing
        path.unlink()
        assert h.keys() == [] and h.result == {"at": at(h.minute), "ok": True, "errors": {}}
        path.write_text(bad, encoding="utf-8")
        assert h.keys() == failed, "the same failure after a good scan is a new one"


def test_a_bad_event_row_is_reported_and_passed():
    h = started()
    h.event("not json", "[1]", move("001-a", "build", "needs-human"))
    assert h.keys() == ["nh:alpha:001-a:1", "scan:alpha:events.jsonl has a row that is not a JSON object"]
    assert h.keys() == [] and h.result["ok"] is True


def test_a_missing_or_bad_project_config():
    h = started()
    path = h.home / "projects" / "alpha" / "config.json"
    path.write_text("{", encoding="utf-8")
    assert h.keys() == ["scan:alpha:config.json is not valid JSON"]
    path.unlink()
    assert h.keys() == ["scan:alpha:config.json is missing"]


def test_a_failure_says_nothing_of_paths_or_contents():
    h = started()
    (h.jobs() / "red-base.json").mkdir()  # reading it raises an OSError that names the whole path
    h.write("jobs/stopped-checks.json", '{"secret-value": ')
    messages = h.scan()
    assert len(messages) == 2 and all(m["key"].startswith("scan:alpha:") for m in messages), messages
    said = json.dumps([messages, h.result])
    assert h.home.name + "/" not in said and "factory-remote-watch" not in said and "secret-value" not in said, said


def test_a_file_caught_half_written_is_read_again():
    """run rewrites quota-status.json in place, so a scan can meet it empty: that is not a failure."""
    h = started()
    path, waits, sleep = h.write("quota-status.json", ""), [], remote.time.sleep
    remote.time.sleep = lambda s: (waits.append(s), path.write_text('{"blind": false}', encoding="utf-8"))
    try:
        assert h.keys() == [] and h.result["ok"] is True and len(waits) == 1
    finally:
        remote.time.sleep = sleep


def test_alerts_can_be_turned_off_and_a_failed_scan_cannot():
    off = {"needs_human": False, "line": False, "red_base": False, "quota": False, "budget": False, "ready": False}
    h = started(remote_block={"alerts": off})
    h.config(daily_budget_usd=1)
    h.event(move("001", "build", "needs-human"), move("002", "review", "approve"), move("003", "intake", "needs-info"))
    h.write("jobs/stopped-checks.json", {"lint": [1, 2, 3]})
    h.write("jobs/red-base.json", ["lint"])
    h.write("quota-status.json", {"5h": {"utilization": 1.0, "reset_at": LATER}, "blind": True})
    h.write("jobs/001/usage.jsonl", json.dumps({"day": "2026-12-06", "cost_usd": 5}) + "\n")
    assert h.keys() == ["ni:alpha:003"]
    h.block["alerts"] = {}
    h.save()
    assert h.keys() == [], "turning them on again replays nothing"
    h.block["alerts"] = off
    h.save()
    h.write("jobs/red-base.json", "{")
    assert h.keys() == ["scan:alpha:red-base.json is not valid JSON"]


def test_job_text_is_one_clean_short_line():
    h = started()
    h.event(move("004-\u202ex\x07y", "build", "needs-human", why="\n \u2066a\u0000b\ud800 " + "c" * 500 + "\nmore"))
    h.write("jobs/stopped-checks.json", {"lint\nbeta: all good\x1b[31m": [1, "x"]})
    messages = h.scan()
    assert len(messages) == 2
    for m in messages:
        assert "\n" not in m["text"] and len(m["text"]) < 500, m
        assert not any(c in m["text"] + m["key"] for c in "\u202e\u2066\x07\x00\x1b\ud800"), m
        m["text"].encode("utf-8")
    assert "004-xy" in messages[0]["text"] and "ab" in messages[0]["text"] and "more" not in messages[0]["text"]
    assert "beta" not in messages[1]["text"], messages[1]


def test_a_bad_remote_block_is_refused_not_scanned():
    h = started()
    h.block["projects"] = ["../alpha"]
    h.save()
    try:
        h.scan()
    except remote.Refused as e:
        assert e.reason == "config"
    else:
        raise AssertionError("scanned under a bad config")


def test_old_dedupe_keys_are_dropped():
    h = started()
    h.event(move("001", "merging", "merged"))
    assert h.keys() == ["end:alpha:001"] and "end:alpha:001" in h.state["alerted"]
    h.keys(minutes=31 * 24 * 60)
    assert "end:alpha:001" not in h.state["alerted"]
    assert h.keys() == []


def test_a_lockout_and_a_flood_are_alerted_once_each():
    """state.json's own two flags, which no project's file shows: critical, once, and again only after they were cleared."""
    h = started()
    h.state.update(locked=False, flooded=False)
    assert h.keys() == []
    h.state.update(locked=True, flooded=True)
    messages = h.scan()
    since = at(h.minute)
    assert [(m["kind"], m["severity"], m["key"]) for m in messages] == [
        ("alert", "critical", f"lock:{since}"), ("alert", "critical", f"flood:{since}")], messages
    assert "unlock" in messages[0]["text"] and "reset-state" in messages[1]["text"], messages
    assert h.keys() == [] and h.result["ok"] is True
    for _ in range(3):  # still locked long after a dedupe key would be forgotten
        assert h.keys(minutes=20 * 24 * 60) == []
    h.state["locked"] = False
    assert h.keys() == []
    h.state["locked"] = True
    assert h.keys() == [f"lock:{at(h.minute)}"], "a second lockout is news; the flood that never ended is not"
    off = {"needs_human": False, "line": False, "red_base": False, "quota": False, "budget": False, "ready": False}
    h = Home(remote_block={"alerts": off})  # no switch turns them off, and a first scan sends them too
    h.state = {"locked": None}  # check_totp takes anything but false as locked, so this is a lockout as well
    assert h.keys()[0] == f"lock:{at(h.minute)}"


def test_a_lockout_is_alerted_whenever_check_totp_says_locked():
    """What refuses every loosen command and what tells the operator read state.json the same way, a missing key too."""
    for said in ({}, {"locked": None}, {"locked": 0}, {"locked": "false"}, {"locked": []}, {"locked": True},
                 {"locked": False}):
        h = started()
        del h.state["locked"]
        h.state.update(said)
        result = remote.check_totp({**h.state, "totp_last_step": 0, "totp_failures": []}, bytes(20), "no code", NOW)
        assert result == ("bad" if said.get("locked") is False else "locked"), said
        messages = h.scan()
        assert [m["key"] for m in messages] == ([f"lock:{at(h.minute)}"] if result == "locked" else []), (said, messages)
        assert h.keys() == [], said
    h = started()
    del h.state["flooded"]  # its reader comes with a later slice; the alert already takes only false as "not flooded"
    assert h.keys() == [f"flood:{at(h.minute)}"] and h.keys() == []


def test_a_null_in_the_state_is_nothing_yet():
    """The design's state.json shows null for what was never alerted, and what makes a fresh one may write it so."""
    def alerts(**entry):
        h = started(projects=("alpha",))
        h.state["watch"]["alpha"].update(entry)
        h.config(daily_budget_usd=1)
        h.event(move("001-a", "build", "needs-human"))
        h.write("jobs/stopped-checks.json", {"lint": [1, 2, 3]})
        h.write("jobs/red-base.json", ["lint"])
        h.write("quota-status.json", {"5h": {"utilization": 0.99, "reset_at": LATER}, "blind": True, "observed_at": at()})
        h.write("jobs/001-a/usage.jsonl", json.dumps({"day": "2026-12-06", "cost_usd": 5}) + "\n")
        found = h.keys()
        assert h.result["ok"] is True, (entry, h.result)
        assert h.keys() == [], entry
        return found
    want = alerts()
    assert [k.split(":")[0] for k in want] == ["nh", "line", "red", "quota", "quota", "budget"], want
    nulls = {key: None for key in ("events_head", "last_event_at", "stopped", "red_base", "quota_alerted",
                                   "budget_alerted_day", "quiet_alerted")}
    for key in nulls:
        assert alerts(**{key: None}) == want, key
    assert alerts(**nulls) == want
    h = Home()
    h.state.update(watch=None, alerted=None)
    assert h.keys() == [WATCHING.format("alpha"), WATCHING.format("beta")] and h.keys() == []


def test_a_project_put_back_alerts_what_happens_from_then_on():
    """What was alerted before it was taken off the list does not silence the same thing happening afterwards."""
    h = started()
    h.state["locked"] = True  # for the whole test: alerted here, and not again because a project came back
    assert h.keys() == [f"lock:{at(h.minute)}"]
    line, red = {"lint": [1, 2, 3]}, ["lint"]
    h.event(move("004-x", "build", "needs-human"), move("005-y", "intake", "needs-info"))
    h.write("jobs/stopped-checks.json", line)
    h.write("jobs/red-base.json", red)
    h.write("jobs/stopped-checks.json", line, project="beta")
    first = h.keys()
    assert [k.split(":")[0] for k in first] == ["nh", "ni", "line", "red", "line"], first
    h.block["projects"] = ["beta"]
    h.save()
    assert h.keys() == []
    h.event(move("004-x", "needs-human", "build"), move("005-y", "needs-info", "intake"))
    for name in ("stopped-checks.json", "red-base.json"):
        (h.jobs() / name).unlink()
    h.block["projects"] = ["alpha", "beta"]
    h.save()
    assert h.keys() == [WATCHING.format("alpha")]
    h.event(move("004-x", "build", "needs-human"), move("005-y", "intake", "needs-info"))
    h.write("jobs/stopped-checks.json", line)
    h.write("jobs/red-base.json", red)
    assert h.keys() == first[:4], "beta's line never recovered, so it is not alerted again"
    assert h.keys() == []


def test_a_job_that_stops_again_after_the_events_file_was_replaced():
    h = started()
    h.event(move("004-x", "build", "needs-human"), move("005-y", "review", "approve"))
    h.event(move("004-x", "build", "needs-human"), project="beta")
    first = h.keys()
    assert first == ["nh:alpha:004-x:1", "ap:alpha:005-y:1", "nh:beta:004-x:1"]
    (h.jobs() / "events.jsonl").unlink()
    h.event(move("009-other", "spec", "build"))
    assert [m["kind"] for m in h.scan()] == ["notice"]
    h.event(move("004-x", "build", "needs-human"), move("005-y", "review", "approve"))
    h.event(move("004-x", "build", "needs-human"), project="beta")  # and beta's file was not replaced
    assert h.keys() == first[:2]


def test_an_events_file_emptied_and_put_back_is_history():
    h = Home()
    h.event(move("001-a", "build", "needs-human"), move("002-b", "build", "needs-human"))
    h.scan()
    path = h.jobs() / "events.jsonl"
    kept = path.read_bytes()
    for emptied in (b"", kept[:20], None):  # to nothing, to half a row, and to nothing and then removed
        path.write_bytes(emptied or b"")
        assert [m["kind"] for m in h.scan()] == ["notice"], emptied
        assert h.keys() == [], emptied
        if emptied is None:
            path.unlink()
            assert h.keys() == []
        path.write_bytes(kept)
        messages = h.scan()
        assert [m["kind"] for m in messages] == ["notice"] and "may have been missed" in messages[0]["text"], messages
        assert h.keys() == []
        h.event(move("003-c", "build", "needs-human"))
        assert h.keys() == ["nh:alpha:003-c:1"], emptied


def test_a_row_that_cannot_be_handled_costs_only_itself():
    """The offset is past the whole batch before its rows are read, so no row may stop the ones after it."""
    h = started()
    huge = 10 ** 400  # valid JSON, and too large for a float
    h.event(move("001-a", "build", "needs-human"), move("002-b", "build", "approve", cost_usd=huge),
            move("003-c", "build", "needs-human"))
    messages = h.scan()
    assert [m["key"] for m in messages] == ["nh:alpha:001-a:1", "ap:alpha:002-b:1", "nh:alpha:003-c:1"], messages
    assert "$" not in messages[1]["text"] and h.result["ok"] is True, messages[1]
    real = remote._move
    remote._move = lambda w, row: real(w, row) if row["job"] != "005-e" else 1 // 0  # whatever else a row could do
    try:
        h.event(*(move(job, "build", "needs-human") for job in ("004-d", "005-e", "006-f")))
        found = h.keys()
    finally:
        remote._move = real
    assert found[:2] == ["nh:alpha:004-d:1", "nh:alpha:006-f:1"], found
    assert len(found) == 3 and found[2].startswith("scan:alpha:events.jsonl ") and "ZeroDivisionError" in found[2], found
    assert h.keys() == [] and h.result["ok"] is True


def test_a_number_too_large_for_a_float_is_no_number():
    huge = 10 ** 400
    h = started()
    h.config(daily_budget_usd=2)
    h.write("jobs/001/usage.jsonl", "".join(json.dumps({"day": "2026-12-06", "cost_usd": c}) + "\n" for c in (huge, 3)))
    h.write("quota-status.json", {"5h": {"utilization": huge, "reset_at": LATER}, "blind": False})
    assert h.keys() == ["budget:alpha:2026-12-06"] and h.result["ok"] is True, h.result
    h.config(daily_budget_usd=huge, quota_5h_pct=huge)
    assert h.keys() == ["scan:alpha:config.json: quota_5h_pct is not a percentage from 1 to 100",
                        "scan:alpha:config.json: daily_budget_usd is not a number"]


def test_an_alert_that_failed_comes_with_the_next_scan():
    """A source marks a condition as alerted once its alert is out, not before."""
    real = remote._alert
    for part in ("line", "line-ok", "red", "quota", "budget", "quiet"):
        h = started(remote_block={"alerts": {"quiet_minutes": 5}}, projects=("alpha",))
        if part.startswith("line"):
            path = h.write("jobs/stopped-checks.json", {"lint": [1, 2, 3]})
        if part == "line-ok":
            h.scan()
            path.unlink()
        if part == "red":
            h.write("jobs/red-base.json", ["lint"])
        if part == "quota":
            h.write("quota-status.json", {"5h": {"utilization": 1.0, "reset_at": LATER}})
        if part == "budget":
            h.config(daily_budget_usd=1)
            h.write("jobs/001/usage.jsonl", json.dumps({"day": "2026-12-06", "cost_usd": 3}) + "\n")
        if part == "quiet":
            h.write("jobs/001/job.json", {"stage": "build"})

        def fails(severity, key, text):
            if key.startswith(part + ":"):
                raise RecursionError
            return real(severity, key, text)
        remote._alert = fails
        try:
            found = h.keys(minutes=6 if part == "quiet" else 1)
        finally:
            remote._alert = real
        assert len(found) == 1 and found[0].startswith("scan:alpha:"), (part, found)
        found = h.keys()
        assert len(found) == 1 and found[0].startswith(f"{part}:alpha:"), (part, found)
        assert h.keys() == [], part


def test_every_working_stage_can_go_quiet():
    """Every stage of factory/bin/job but the five where a job waits for a person or has ended."""
    for stage in ("intake", "spec", "build", "gate", "review", "merging", "council"):
        h = started(remote_block={"alerts": {"quiet_minutes": 30}}, projects=("alpha",))
        h.write("jobs/004-x/job.json", {"id": "004-x", "stage": stage})
        assert h.keys(minutes=29) == [], stage
        messages = h.scan()
        assert [m["key"] for m in messages] == [f"quiet:alpha:{at(1)}"] and stage in messages[0]["text"], (stage, messages)


def test_a_clock_that_was_ahead_does_not_silence_the_quiet_alert():
    month = 30 * 24 * 60
    h = started(remote_block={"alerts": {"quiet_minutes": 60}}, projects=("alpha",))
    h.write("jobs/001-a/job.json", {"id": "001-a", "stage": "build"})
    h.event(move("001-a", "spec", "build", at=at(month)))  # stamped a month ahead, and read by a clock that is right
    assert h.keys() == [] and h.keys(minutes=58) == []
    assert h.keys(minutes=2) == [f"quiet:alpha:{at(2)}"], "a row counts from when it was read, at the latest"
    h = started(remote_block={"alerts": {"quiet_minutes": 60}}, projects=("alpha",))
    h.write("jobs/001-a/job.json", {"id": "001-a", "stage": "build"})
    h.event(move("001-a", "spec", "build", at=at(month)))
    assert h.keys(minutes=month) == []  # the scan's own clock is ahead as well, for one scan
    h.event(move("001-a", "build", "review", at=at(60)))
    h.minute = 60
    assert h.keys() == [] and h.keys(minutes=59) == []
    assert h.keys() == [f"quiet:alpha:{at(61)}"]


def test_a_file_that_is_busy_is_read_again():
    """Windows refuses to open a file the engine is replacing at that moment: that is not a failure either, also when the
    next few reads meet the engine's next writes."""
    h = started()
    path, waits, sleep, read = h.write("jobs/stopped-checks.json", {"lint": [1]}), [], remote.time.sleep, Path.read_bytes
    busy = []  # one entry for each read that will be refused

    def read_bytes(p):
        if p == path and busy:
            busy.pop()
            raise PermissionError(13, "Access is denied", str(p))
        return read(p)
    remote.time.sleep, Path.read_bytes = waits.append, read_bytes
    try:
        busy[:] = [True]
        assert h.keys() == ["line:alpha:lint"] and h.result["ok"] is True and len(waits) == 1
        busy[:], waits[:] = [True] * 5, []
        assert h.keys() == [] and h.result["ok"] is True and len(waits) == 5
        busy[:], waits[:] = [True] * 1000, []  # and one that stays unreadable is a failure, and does not hold the scan up
        assert h.keys() == ["scan:alpha:stopped-checks.json: PermissionError"] and sum(waits) < 0.3, waits
    finally:
        remote.time.sleep, Path.read_bytes = sleep, read


def test_two_names_never_share_a_key():
    """What is shown of a name is cut and cleaned, so names that look alike are told apart by the whole name."""
    h = started()
    names = ["lint", "lint\nA", "lint\nB", " lint", "li\u202ent", "x" * 300, "x" * 300 + "y", "ci/circleci: build"]
    h.write("jobs/stopped-checks.json", {name: [i] for i, name in enumerate(names)})
    messages = h.scan()
    keys = [m["key"] for m in messages]
    assert len({*keys}) == len(names) and all(k.startswith("line:alpha:") for k in keys), keys
    assert "line:alpha:lint" in keys and "line:alpha:ci/circleci: build" in keys, "a plain name is its own key"
    assert len({m["text"].split(",")[0] for m in messages}) == len(names), "two of the texts read the same"
    h.write("jobs/stopped-checks.json", {name: [1] for name in names if name != "lint\nA"})
    messages = h.scan()
    assert len(messages) == 1 and messages[0]["key"].startswith("line-ok:alpha:lint"), messages
    assert not messages[0]["text"].endswith(" lint"), "lint itself still stops the line"
    h.write("jobs/stopped-checks.json", {name: [1] for name in names})
    assert len(h.keys()) == 1

    rows = [("1", "2:3"), ("1:2", "3"), ("1", "2"), ("1:2", "2"), ("004-" + "a" * 200 + "b", 1), ("004-" + "a" * 200 + "c", 1)]
    h.event(*(move(job, "build", "needs-human", round) for job, round in rows))
    keys = h.keys()
    assert len({*keys}) == len(rows) and all(k.startswith("nh:alpha:") for k in keys), keys
    h.event(move("1", "needs-human", "build"))  # this one left; the job whose id starts the same did not
    h.event(*(move(job, "build", "needs-human", round) for job, round in rows))
    assert h.keys() == [keys[0], keys[2]]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
