"""The read commands of remote operations (RM-096, slice 4b): status, jobs, job, an unknown command and cancel, in
factory/bin/remote.py. A fixture home in a temporary folder: no network, no Telegram, no model.

Run from anywhere: python factory/test_remote_read.py
"""

import hashlib
import json
import sys
from datetime import timedelta
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import remote  # noqa: E402
from test_remote_tick import Desk  # noqa: E402

LATER = "2026-12-06T15:00:00Z"


def job(d, name, project="alpha", **fields):
    folder = d.jobs(project) / name
    folder.mkdir(exist_ok=True)
    (folder / "job.json").write_text(json.dumps({
        "id": name, "issue": int(name[:3]), "stage": "build", "round": 1, "pr": None, "cost_usd": 0.0,
        "title": "a title from the issue", "worktree": "/home/somebody/clone", **fields}), encoding="utf-8")
    return folder


def busy():
    """A desk with a few jobs, a quota reading and a day's spend."""
    d = Desk()
    d.config({"daily_budget_usd": 25}, "alpha")
    folder = job(d, "004-dark-mode", round=2, pr=12, cost_usd=3.1)
    (folder / "usage.jsonl").write_text(json.dumps({"day": "2026-12-06", "cost_usd": 3.1}) + "\n"
                                        + json.dumps({"day": "2026-12-05", "cost_usd": 50}) + "\n", encoding="utf-8")
    (folder / "spec.md").write_text("the spec's own words", encoding="utf-8")
    job(d, "005-login", stage="needs-human", stopped_in="review", pr=13, cost_usd=8)
    job(d, "006-old", stage="merged", pr=9, cost_usd=1)
    (d.home / "work" / "alpha" / "quota-status.json").write_text(json.dumps(
        {"5h": {"utilization": 0.42, "reset_at": LATER}, "7d": {"utilization": 0.1, "reset_at": LATER}, "blind": False}),
        encoding="utf-8")
    for old, new in (("intake", "spec"), ("spec", "build"), ("build", "review"), ("review", "build")):
        d.event(**{"from": old, "to": new, "why": "a reviewer's own words"})
    d.event(job="005-login")
    d.tick(30)
    return d


def tree(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


def has(text, *parts):
    for part in parts:
        assert part in text, (part, text)


def test_status_of_one_project_and_of_all():
    d = busy()
    text = d.say("/status alpha")
    has(text, "alpha", "not paused", "build 1", "needs-human 1", "merged 1", "$3.10", "$25.00", "5h 42%", "7d 10%", LATER)
    assert "beta" not in text
    (d.home / "work" / "beta" / "stop").touch()
    text = d.say("/status")
    has(text, "alpha: not paused", "beta: paused", "no jobs")
    d.config({"remote": {"enabled": False}}, "beta")
    text = d.say("/status")
    has(text, "alpha: not paused", "beta: takes no commands")
    assert "beta: paused" not in text


def test_status_names_what_it_cannot_read():
    d = busy()
    d.now += timedelta(days=1)
    has(d.say("/status alpha"), f"5h 42% used, was reset at {LATER}", "$0.00")
    (d.home / "work" / "alpha" / "quota-status.json").write_text("{", encoding="utf-8")
    (d.jobs() / "004-dark-mode" / "job.json").write_text("[]", encoding="utf-8")
    text = d.say("/status alpha")
    has(text, "needs-human 1", "1 that cannot be read", "quota-status.json is not valid JSON")
    (d.home / "work" / "alpha" / "quota-status.json").write_text(json.dumps({"blind": True, "5h": 7}), encoding="utf-8")
    has(d.say("/status alpha"), "quota gate is blind")


def test_jobs_lists_the_open_ones():
    d = busy()
    text = d.say("/jobs alpha")
    has(text, "004-dark-mode: build, round 2, PR #12, $3.10", "005-login: needs-human, stopped in review", "1 ended")
    assert "006-old" not in text
    has(d.say("/jobs beta"), "beta: no open jobs")
    for n in range(100, 200):
        job(d, f"{n}-" + "long-name-" * 10)
    text = d.say("/jobs alpha")
    assert len(text) <= 3500 and "more" in text, text[-80:]


def test_job_shows_the_job_and_its_last_moves():
    d = busy()
    for given in ("004-dark-mode", "4"):
        text = d.say(f"/job alpha {given}")
        has(text, "004-dark-mode: build, round 2, PR #12, $3.10", "issue #4", "review to build", "spec to build")
        assert "intake to spec" not in text and "005" not in text, "the last three, and its own"
        assert d.rows()[-1]["job"] == "004-dark-mode"
    has(d.say("/job alpha 999-nothing"), "refused", "no such job")
    has(d.say("/job alpha 999"), "refused", "no such job")
    job(d, "044-again", issue=4)
    has(d.say("/job alpha 4"), "refused", "several jobs")
    ids = [f"0{n}-internationalization-authentication-synchronization-documentation" for n in range(50, 54)]
    for name in ids:
        job(d, name, issue=4)
    has(d.say("/job alpha 4"), "044-again", *ids)  # each whole: a part of an id is no id
    (d.jobs() / "004-dark-mode" / "job.json").write_text("{", encoding="utf-8")
    has(d.say("/job alpha 004-dark-mode"), "refused", "job.json is not valid JSON")
    (d.jobs() / "events.jsonl").unlink()
    has(d.say("/job alpha 005-login"), "005-login: needs-human")


def test_no_reply_holds_file_contents_and_nothing_is_changed():
    d = busy()
    d.tick(30)
    before = tree(d.home / "work"), tree(d.home / "projects")
    said = [d.say(text) for text in ("/status", "/jobs alpha", "/job alpha 4", "/job alpha 005-login")]
    for text in said:
        for word in ("own words", "a title", "somebody", str(d.top), "/home", "telegram", "enabled"):
            assert word not in text, (word, text)
    assert (tree(d.home / "work"), tree(d.home / "projects")) == before


def test_names_from_files_are_made_fit_to_send():
    d = busy()
    job(d, "007-x", stage="build\u202e\x1b[2J\nand a second line", pr="12\nevil")
    text = d.say("/job alpha 007-x")
    assert "\u202e" not in text and "\x1b" not in text and "second line" not in text and "evil" not in text, text


def test_an_unknown_command_gets_one_reply_and_a_row():
    d = Desk()
    has(d.say("/feedback alpha 4 do it"), "unknown command")
    has(d.say("hello"), "not a command")
    has(d.say("/status\n/pause all"), "one line")
    assert [(r["decision"], r["command"]) for r in d.rows(1)] == [("refused", None)] * 3
    assert "do it" not in json.dumps(d.rows()) and len(d.sent()) == 3


def test_every_read_is_a_row():
    d = busy()
    after = len(d.rows())
    for text in ("/status", "/STATUS@SomeBot  alpha", "/jobs alpha", "/job alpha 4"):
        d.say(text)
    assert [(r["command"], r["class"], r["step"], r["decision"], r["project"], r["job"], r["totp"]) for r in d.rows(after)] == [
        ("status", "read", "read", "ran", None, None, "n/a"), ("status", "read", "read", "ran", "alpha", None, "n/a"),
        ("jobs", "read", "read", "ran", "alpha", None, "n/a"),
        ("job", "read", "read", "ran", "alpha", "004-dark-mode", "n/a")]


def test_cancel_drops_a_request():
    d = Desk()
    waiting = {"command": "stop", "project": "alpha", "job": "004-dark-mode", "shown": {}, "class": "tighten",
               "expires": d.at(300), "inbox_seq": 0}
    remote.write_json(d.remote / "state.json", {**d.state, "pending": {"a" * 16: waiting, "b" * 16: waiting}})
    has(d.say("/cancel " + "a" * 16), "cancelled", "/stop alpha 004-dark-mode")
    assert list(d.state["pending"]) == ["b" * 16]
    row = d.rows()[-1]
    assert (row["command"], row["decision"], row["approval"], row["job"]) == ("cancel", "ran", "a" * 16, "004-dark-mode")
    has(d.say("/cancel " + "a" * 16), "refused", "nothing waits")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
