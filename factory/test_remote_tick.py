"""One tick of the remote service (RM-067, slice 2b): the outbox, the heartbeat and status.json, in factory/bin/remote.py.
A fixture home and the two drop folders in a temporary folder: no network, no Telegram, no model.

Run from anywhere: python factory/test_remote_tick.py
"""

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import remote  # noqa: E402

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
OPERATOR = 1001
COMMANDS = ["status", "jobs", "job", "pause", "stop", "resume", "retry"]


class Desk:
    """A factory home under the docker runner with projects alpha and beta, the two drop folders, a clock and a stand-in
    for Hermes. The other remote tests use it too."""

    def __init__(self, projects=("alpha", "beta"), **block):
        self.top = Path(tempfile.mkdtemp(prefix="factory-remote-desk-"))
        self.home, self.into, self.out = self.top / "home", self.top / "remote-in", self.top / "remote-out"
        self.now, self.service, self.said = NOW, None, 0
        self.actions = remote.Actions(self.no_action, self.no_action, self.no_action)
        self.central = {"runner": "docker", "remote": {
            "enabled": True, "telegram": {"user_id": OPERATOR, "chat_id": OPERATOR}, "projects": list(projects),
            "commands": COMMANDS, **block}}
        for project in projects:
            (self.home / "work" / project / "jobs").mkdir(parents=True)
            (self.home / "projects" / project).mkdir(parents=True)
            self.config({}, project)
        (self.into / "in").mkdir(parents=True)
        self.out.mkdir()
        self.config()
        self.begin()

    @staticmethod
    def no_action(*args):
        raise AssertionError(f"an engine action ran: {args}")

    def begin(self):
        """What `init` leaves: an audit key, a log with its first row and a state that watches both projects."""
        self.remote = self.home / "remote"
        self.remote.mkdir()
        (self.remote / "audit.key").write_bytes(b"k" * 32)
        state = remote.fresh_state()
        remote.audit_append(self.remote / "audit.jsonl", b"k" * 32, state, {"decision": "host"}, self.now)
        _, state, _ = remote.scan(self.home, state, self.now)
        remote.write_json(self.remote / "state.json", state)

    def config(self, value=None, project=None):
        path = self.home / "projects" / project / "config.json" if project else self.home / "config.json"
        path.write_text(json.dumps(self.central if value is None else value), encoding="utf-8")

    def jobs(self, project="alpha"):
        return self.home / "work" / project / "jobs"

    def event(self, project="alpha", **row):
        with (self.jobs(project) / "events.jsonl").open("a", encoding="utf-8", newline="") as f:
            f.write(json.dumps({"at": self.at(), "job": "004-dark-mode", "from": "build", "to": "needs-human", "round": 1,
                                **row}) + "\n")

    def at(self, seconds=0):
        return (self.now + timedelta(seconds=seconds)).strftime(remote.TIME)

    def hermes(self, sent_through=0, inbox_next=1, **more):
        value = {"v": 1, "at": self.at(), "inbox_next": inbox_next, "sent_through": sent_through, "last_update_id": 0,
                 "dropped": 0, **more}
        (self.into / "hermes.json").write_text(json.dumps(value), encoding="utf-8")

    def envelope(self, seq, text="/nope", **more):
        """Write one inbox file, as Hermes does."""
        value = {"v": 1, "seq": seq, "at": self.at(), "source": "telegram", "update_id": seq, "from": OPERATOR,
                 "chat": OPERATOR, "chat_type": "private", "message_id": seq, "text": text, **more}
        (self.into / "in" / f"{seq}.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def prune(self):
        """Delete the inbox files the heartbeat acks, as Hermes does."""
        for path in (self.into / "in").iterdir():
            if remote.INBOX_NAME.fullmatch(path.name) and int(path.stem) <= self.beat["acked_through"]:
                path.unlink()

    def say(self, text, **more):
        """Send one message and tick: the text of the reply to it, or None."""
        self.said += 1
        self.envelope(self.said, text, **more)
        replies = [m for m in self.tick() if m["kind"] == "reply"]
        assert len(replies) <= 1 and all(m["reply_to"] == self.said for m in replies), replies
        return replies[0]["text"] if replies else None

    def rows(self, after=0):
        """The audit log's rows from number `after` on, checked against its key and anchors first."""
        assert remote.audit_verify(self.remote / "audit.jsonl", (self.remote / "audit.key").read_bytes(),
                                   self.state["audit_head"], remote.heartbeat_head(self.out)) is None
        return [json.loads(line) for line in (self.remote / "audit.jsonl").read_bytes().splitlines()][after:]

    def serve(self):
        """A service as a new process would have it."""
        self.service = remote.Service(self.home, self.into, self.out, self.actions, clock=lambda: self.now)
        return self.service

    def tick(self, seconds=2):
        """The outbox messages one tick adds, `seconds` after the last one."""
        before = set(self.sent())
        self.now += timedelta(seconds=seconds)
        assert (self.service or self.serve()).tick()
        return [message for seq, message in self.sent().items() if seq not in before]

    def sent(self):
        folder = self.out / "out"
        names = sorted((p.name for p in folder.glob("[0-9]*.json")), key=lambda n: int(n[:-5])) if folder.is_dir() else []
        return {int(name[:-5]): self.read(folder / name) for name in names}

    @staticmethod
    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    @property
    def state(self):
        return self.read(self.remote / "state.json")

    @property
    def beat(self):
        return self.read(self.out / "heartbeat.json")

    @property
    def status(self):
        return self.read(self.remote / "status.json")


def test_a_tick_sends_an_alert_and_a_heartbeat():
    d = Desk()
    d.event(stopped_in="build")
    message, = d.tick()
    assert message == {"v": 1, "seq": 1, "at": d.at(), "kind": "alert", "reply_to": None, "severity": "high",
                       "key": "nh:alpha:004-dark-mode:1", "text": message["text"]}
    assert "004-dark-mode: needs-human" in message["text"]
    beat = d.beat
    assert set(beat) == {"v", "at", "hsf", "state", "acked_through", "locked", "scan", "audit_head"}
    assert (beat["v"], beat["at"], beat["state"], beat["acked_through"], beat["locked"]) == (1, d.at(), "ok", 0, False)
    assert beat["scan"] == {"at": d.at(), "ok": True, "errors": {}} and beat["audit_head"] == d.state["audit_head"]
    assert d.state["outbox_next"] == 2
    assert d.tick() == [], "an alert goes out once"


def test_the_scan_runs_every_30_seconds_and_the_heartbeat_every_tick():
    d = Desk()
    d.tick()
    first = d.beat["scan"]["at"]
    d.event()
    assert d.tick(20) == [] and d.beat["scan"]["at"] == first and d.beat["at"] == d.at()
    assert len(d.tick(10)) == 1 and d.beat["scan"]["at"] == d.at()
    d.now -= timedelta(hours=1)  # a clock set back must not hold the scan for an hour
    d.tick()
    assert d.beat["scan"]["at"] == d.at()


def test_a_failed_scan_shows_in_the_heartbeat():
    d = Desk()
    (d.jobs("beta") / "red-base.json").write_text("{", encoding="utf-8")
    d.event()
    keys = [m["key"] for m in d.tick()]
    assert keys == ["nh:alpha:004-dark-mode:1", "scan:beta:red-base.json is not valid JSON"]
    assert d.beat["scan"]["ok"] is False and list(d.beat["scan"]["errors"]) == ["beta"]


def test_every_file_is_renamed_into_place():
    d, renamed, real = Desk(), [], os.replace

    def replace(src, dst):
        src, dst = Path(src), Path(dst)
        assert src.name == f".{dst.name}.tmp" and src.parent == dst.parent, (src, dst)
        json.loads(src.read_text(encoding="utf-8"))  # whole before it gets its name
        renamed.append(dst)
        real(src, dst)

    d.event()
    os.replace = replace
    try:
        d.tick()
    finally:
        os.replace = real
    there = {p for folder in (d.out, d.remote) for p in folder.rglob("*.json")}
    assert there and there <= {*renamed}, there - {*renamed}
    assert not list(d.top.rglob("*.tmp"))


def test_the_outbox_is_pruned_to_what_hermes_has_not_sent():
    d = Desk()
    for n in range(4):
        d.event(job=f"00{n}-job")
    assert len(d.tick()) == 4
    d.hermes(sent_through=3)
    seen = d.at()
    d.tick()
    assert list(d.sent()) == [4]
    assert d.state["hermes_seen"] == {"at": seen, "sent_through": 3}


def test_a_stuck_outbox_is_capped_and_says_what_was_dropped():
    d = Desk()
    d.hermes(sent_through=0)
    (d.out / "out").mkdir()
    for n in range(1, 1008):  # by hand: the service syncs each one to the disk, which takes a minute
        (d.out / "out" / f"{n}.json").write_text("{}", encoding="utf-8")
    d.event()
    assert [m["kind"] for m in d.tick()] == ["alert"]
    seqs = list(d.sent())
    assert len(seqs) == 1000 and seqs[0] == 9 and seqs[-1] == 1008, (len(seqs), seqs[0], seqs[-1])
    assert d.tick() == [], "nothing is said while Hermes sends nothing"
    d.service = None  # the count is kept over a restart
    d.hermes(sent_through=9)
    d.event(job="005-login")
    first, second = d.tick(30)
    assert first["kind"] == "notice" and first["text"].startswith("8 message(s)"), first
    assert second["key"] == "nh:alpha:005-login:1"
    d.hermes(sent_through=1010)
    assert d.tick()[0]["text"].startswith("1 message(s)"), "the notice itself pushed one out"
    d.hermes(sent_through=1011)
    assert d.tick() == [] and d.sent() == {}, "and it is said once"


def test_a_message_is_numbered_above_what_hermes_sent_and_what_waits():
    # Hermes takes a message at or below its sent_through as sent, so such a one would never go out.
    d = Desk()
    d.hermes(sent_through=119)
    d.event()
    assert [m["seq"] for m in d.tick()] == [120]
    # A stop after a message was written and before state.json was: the number is not used twice, the alert comes again.
    d.event(job="005-login")
    before = (d.remote / "state.json").read_bytes()
    d.tick(30)
    (d.remote / "state.json").write_bytes(before)
    d.service = None
    d.tick(30)
    assert [(seq, m["key"]) for seq, m in d.sent().items()] == [
        (120, "nh:alpha:004-dark-mode:1"), (121, "nh:alpha:005-login:1"), (122, "nh:alpha:005-login:1")]


def test_a_hermes_json_that_is_not_right_changes_nothing():
    d = Desk()
    d.event()
    d.hermes(sent_through=0)
    d.tick()
    seen = d.state["hermes_seen"]
    for bad in ({"sent_through": 10 ** 15}, {"sent_through": -1}, {"sent_through": True}, {"sent_through": "9"}, {"v": 2},
                {"extra": 1}, {"at": "today"}, {"inbox_next": 1.0}):
        d.hermes(**{"sent_through": 9, **bad})
        d.tick()
        assert list(d.sent()) == [1] and d.state["hermes_seen"] == seen and d.state["outbox_next"] == 2, bad
    for raw in ("", "[]", "[" * 30000, '{"v": 1'):
        (d.into / "hermes.json").write_text(raw, encoding="utf-8")
        d.tick()
        assert list(d.sent()) == [1], raw[:9]


def test_what_goes_out_has_no_control_character_or_direction_mark():
    d = Desk()
    service = d.serve()
    service.post({"kind": "reply", "severity": None, "key": None, "text": "a\x00b\x1b[1mc\u202ed\u2066e\x7f\ud800\nsecond\r line"}, 41)
    service.post({"kind": "reply", "severity": None, "key": None, "text": "\u202e \x00"}, 42)
    service.post({"kind": "reply", "severity": None, "key": None, "text": "x" * 9000}, 43)
    first, empty, long = d.sent().values()
    assert first["text"] == "ab[1mcde\nsecond line" and first["reply_to"] == 41
    assert empty["text"].strip() and len(long["text"]) <= 3500  # Hermes takes an empty one as malformed
    d.event(job="004-\u202eevil\x07")
    alert, = d.tick()
    assert "\u202e" not in alert["text"] and "\x07" not in alert["text"], alert


def test_status_json_says_what_the_dashboard_shows():
    d = Desk()
    d.tick()
    assert d.status == {"v": 1, "at": d.at(), "enabled": True, "locked": False, "hermes_at": None, "hermes_age_s": None,
                        "last_audit": {"at": "2026-12-06T12:00:00Z", "command": None, "decision": "host"}, "state": "ok"}
    d.hermes()
    seen = d.at()
    d.tick(300)
    assert (d.status["hermes_at"], d.status["hermes_age_s"]) == (seen, 300)
    d.hermes(at=d.at(9000))  # a time far ahead must not make a dead Hermes look alive
    d.tick()
    assert (d.status["hermes_at"], d.status["hermes_age_s"]) == (seen, 302)
    assert b"k" * 8 not in (d.remote / "status.json").read_bytes()


def test_off_or_misconfigured_it_only_beats_and_says_why_once():
    d = Desk(enabled=False)
    d.event()
    d.tick()
    d.tick()
    assert d.beat["state"] == "disabled" and d.beat["scan"] is None and d.sent() == {} and not d.status["enabled"]
    d.central["remote"]["enabled"] = "yes"
    d.config()
    d.tick()
    d.tick()
    assert d.beat["state"] == "config-invalid" and d.beat["at"] == d.at() and d.sent() == {}
    (d.home / "config.json").write_text("{", encoding="utf-8")
    d.tick()
    assert d.beat["state"] == "config-invalid"
    rows = d.rows(1)
    assert [r["decision"] for r in rows] == ["refused"] * 3 and all(r["step"] == "config" for r in rows), rows
    for row, said in zip(rows, ("remote.enabled is false", "remote.enabled: use true or false", "config.json")):
        assert said in row["reason"], row
    d.central["remote"]["enabled"] = True
    d.config()
    d.tick()
    assert d.beat["state"] == "ok" and len(d.sent()) == 1, "it goes on when the setting is right"


def test_another_runner_ends_it():
    d = Desk()
    d.tick()
    d.event()
    d.central["runner"] = "local"
    d.config()
    d.now += timedelta(seconds=30)
    assert d.service.tick() is False
    assert d.beat["state"] == "runner-local" and d.sent() == {}


def test_a_message_that_could_not_be_deleted_is_not_counted_as_dropped():
    d, real, keep = Desk(), Path.unlink, remote.OUTBOX_KEEP
    d.hermes()
    (d.out / "out").mkdir()
    for n in range(1, 6):
        (d.out / "out" / f"{n}.json").write_text("{}", encoding="utf-8")

    def unlink(path, *args, **more):
        if path.name == "1.json":
            raise PermissionError(13, "a reader has it open")  # as Windows says
        return real(path, *args, **more)

    remote.OUTBOX_KEEP, Path.unlink = 3, unlink
    try:
        for _ in range(3):
            d.tick()
        assert (d.state["outbox_dropped"], list(d.sent())) == (1, [1, 3, 4, 5])
        Path.unlink = real
        d.tick()
        assert (d.state["outbox_dropped"], list(d.sent())) == (2, [3, 4, 5]), "once, when it is gone"
    finally:
        remote.OUTBOX_KEEP, Path.unlink = keep, real


def test_the_state_is_saved_before_hermes_hears_of_it():
    # Hermes deletes what the heartbeat acks, so a stop after the heartbeat must find that in state.json.
    d, real, beats = Desk(), remote.write_json, []

    def write(path, value, *args, **more):
        if path.name == "heartbeat.json":
            beats.append(value["acked_through"])
            assert d.state == json.loads(json.dumps(d.service.state)), beats
        return real(path, value, *args, **more)

    d.event()
    for seq in (1, 2, 3):
        d.envelope(seq, v=2 if seq == 3 else 1)
    remote.write_json = write
    try:
        d.tick()
        d.tick(3600)  # the hour's end may write a row too
    finally:
        remote.write_json = real
    assert beats == [1, 2, 3, 3, 3]


def test_a_lockout_shows_in_both_files():
    d = Desk()
    d.tick()
    assert (d.beat["locked"], d.status["locked"]) == (False, False)
    remote.write_json(d.remote / "state.json", {**d.state, "locked": True})
    d.service = None
    d.tick()
    assert (d.beat["locked"], d.status["locked"]) == (True, True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
