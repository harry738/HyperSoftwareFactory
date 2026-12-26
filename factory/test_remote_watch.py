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
        self.central, self.state, self.minute = central or {}, {}, 0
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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
