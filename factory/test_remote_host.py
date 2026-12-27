"""The host commands of remote operations (RM-096, slice 3c): init, enroll, unlock, reset-state and audit verify, in
factory/bin/remote.py. A stand-in terminal and made-up keys in a temporary folder: no network, no real key.

Run from anywhere: python factory/test_remote_host.py
"""

import base64
import io
import os
import re
import sys
from datetime import timedelta
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
import remote  # noqa: E402
from test_remote_tick import NOW, Desk  # noqa: E402

CHANGES = (["init"], ["enroll"], ["unlock"], ["reset-state"])
EVERY = (*CHANGES, ["audit", "verify"])


class Terminal(io.StringIO):
    def isatty(self):
        return True


class Host(Desk):
    """A desk where nothing was set up yet, and the commands run at a terminal, or not."""

    def begin(self):
        self.remote = self.home / "remote"

    def run(self, *argv, stdin=Terminal, stdout=Terminal):
        """(exit code, what it printed, its error)."""
        real = sys.stdin, sys.stdout, sys.stderr
        sys.stdin, sys.stdout, sys.stderr = stdin(), stdout(), io.StringIO()
        try:
            code = remote.main(list(argv), self.home, self.into, self.out, clock=lambda: self.now, actions=self.actions)
            return code, sys.stdout.getvalue(), sys.stderr.getvalue()
        finally:
            sys.stdin, sys.stdout, sys.stderr = real

    def ok(self, *argv):
        code, out, err = self.run(*argv)
        assert code == 0 and not err, (argv, out, err)
        return out

    def no(self, *argv, **streams):
        """Refused, with nothing changed: what it said."""
        before = self.tree()
        code, out, err = self.run(*argv, **streams)
        assert code == 1 and err and not out, (argv, code, out, err)
        assert self.tree() == before, (argv, "changed something", err)
        return err

    def tree(self):
        return {p.relative_to(self.top).as_posix(): p.read_bytes() for p in self.top.rglob("*")
                if p.is_file() and p.name != "serve.lock"}

    def change(self, **fields):
        remote.write_json(self.remote / "state.json", {**self.state, **fields})


def test_nothing_runs_without_a_terminal():
    d = Host()
    for argv in EVERY:
        assert "terminal" in d.no(*argv, stdin=io.StringIO), argv
    d.ok("init")
    for argv in EVERY:
        assert "terminal" in d.no(*argv, stdin=io.StringIO), argv
    assert "terminal" in d.no("enroll", stdout=io.StringIO), "the key must not go into a file or a pipe"


def test_nothing_runs_under_the_local_runner():
    for runner in ("local", None, "Docker"):
        d = Host()
        d.ok("init")
        d.central["runner"] = runner
        d.config()
        for argv in EVERY:
            assert "docker" in d.no(*argv), (runner, argv)
    d = Host()
    d.central.pop("runner")
    d.config()
    d.no("init")
    assert not d.remote.exists()
    (d.home / "config.json").write_text("{", encoding="utf-8")
    assert "config.json" in d.no("init")


def test_what_changes_state_waits_for_serve_to_stop():
    d = Host()
    d.ok("init")
    with (d.remote / "serve.lock").open("w") as held:
        assert proc.try_lock(held)
        for argv in CHANGES:
            assert "stop `remote serve` first" in d.no(*argv), argv
        assert "1 rows" in d.ok("audit", "verify"), "it only reads, so it may run beside serve"
    d.ok("enroll")


def test_init_makes_the_keys_the_log_and_the_state():
    d = Host()
    d.ok("init")
    assert {p.name for p in d.remote.iterdir()} == {"audit.key", "audit.jsonl", "state.json", "serve.lock"}
    row, = d.rows()
    assert (row["n"], row["step"], row["command"], row["decision"]) == (0, "host", "init", "host")
    assert len((d.remote / "audit.key").read_bytes()) == 32
    assert (d.state["inbox_through"], d.state["locked"], d.state["flooded"]) == (0, False, False)
    assert set(d.state["watch"]) == {"alpha", "beta"} and d.state["audit_head"]["count"] == 0
    assert ["watching" in m["text"] for m in d.sent().values()] == [True, True] and d.state["outbox_next"] == 3
    if os.name == "posix":
        assert (d.remote / "audit.key").stat().st_mode & 0o777 == 0o600
        assert d.remote.stat().st_mode & 0o777 == 0o700
    other = Host()
    other.ok("init")
    assert (d.remote / "audit.key").read_bytes() != (other.remote / "audit.key").read_bytes()


def test_init_counts_on_from_what_is_there():
    # Nothing that waits in the inbox is run, and Hermes takes a message at or below its sent_through as sent already.
    d = Host()
    d.envelope(7)
    d.envelope(9)
    d.hermes(sent_through=119, inbox_next=6)
    d.ok("init")
    assert (d.state["inbox_through"], list(d.sent())) == (9, [120, 121]) and d.state["outbox_next"] == 122
    d = Host()
    d.envelope(3)
    d.hermes(sent_through=4, inbox_next=42)
    (d.out / "out").mkdir()
    (d.out / "out" / "200.json").write_text("{}", encoding="utf-8")
    d.ok("init")
    assert d.state["inbox_through"] == 41 and d.state["outbox_next"] == 203


def test_init_refuses_when_a_file_is_there_or_it_cannot_tell_the_numbers():
    for name in ("audit.key", "audit.jsonl", "state.json"):
        d = Host()
        d.remote.mkdir()
        (d.remote / name).write_bytes(b"")
        assert name in d.no("init"), name
        assert [p.name for p in d.remote.iterdir() if p.name != "serve.lock"] == [name]
    d = Host()
    d.hermes(sent_through="many")
    assert "hermes.json" in d.no("init")
    d = Host()
    d.central["remote"]["enabled"] = "yes"
    d.config()
    assert "remote.enabled" in d.no("init")
    for missing in ("into", "out"):
        d = Host()
        if missing == "into":
            (d.into / "in").rmdir()
        getattr(d, missing).rmdir()
        assert "volume" in d.no("init"), missing


def test_a_new_log_after_the_old_one_was_put_away_verifies():
    # heartbeat.json still anchors the old log, and only serve would write it again, but it refuses to start on that.
    d = Host()
    d.ok("init")
    remote.write_json(d.out / "heartbeat.json", {"v": 1, "audit_head": {"count": 812, "hash": "0" * 64}})
    for name in ("audit.key", "audit.jsonl", "state.json"):
        (d.remote / name).unlink()
    d.ok("init")
    d.ok("audit", "verify")


def test_enroll_prints_the_key_once_and_only_on_the_terminal():
    d = Host()
    assert "init" in d.no("enroll")
    d.ok("init")
    out = d.ok("enroll")
    key = (d.remote / "totp.key").read_bytes()
    uri, = re.findall(r"otpauth://totp/\S+", out)
    assert base64.b32decode(re.search(r"[?&]secret=([A-Z2-7]+)", uri)[1]) == key and len(key) == 20
    for part in ("digits=6", "period=30", "algorithm=SHA1", "issuer=HSF"):
        assert part in uri, part
    if os.name == "posix":
        assert (d.remote / "totp.key").stat().st_mode & 0o777 == 0o600
    row = d.rows()[-1]
    assert (row["step"], row["command"], row["decision"]) == ("host", "enroll", "host")
    secret = base64.b32encode(key)
    assert [name for name, data in d.tree().items() if key in data or secret in data] == ["home/remote/totp.key"]
    assert "totp.key" in d.no("enroll"), "a second one would cut off the operator's app without a word"
    d.ok("audit", "verify")


def test_unlock_opens_a_lockout_and_says_so_in_the_log():
    d = Host()
    d.ok("init")
    assert "not locked" in d.no("unlock")
    d.change(locked=True, totp_failures=[{"at": d.at()}] * 5, totp_last_step=77)
    d.ok("unlock")
    assert (d.state["locked"], d.state["totp_failures"], d.state["totp_last_step"]) == (False, [], 77)
    assert [r["command"] for r in d.rows()] == ["init", "unlock"]
    d.ok("audit", "verify")


def test_reset_state_starts_at_the_present_and_keeps_the_second_factor():
    d = Host()
    d.ok("init")
    failures = [{"at": d.at()}]
    d.change(inbox_through=3, flooded=True, locked=True, totp_last_step=77, totp_failures=failures,
             pending={"0" * 16: dict.fromkeys(remote.PENDING, d.at())}, watch={"alpha": {"events_offset": 1}})
    d.event()
    for seq in (4, 5, 60):
        d.envelope(seq)
    d.hermes(sent_through=500, inbox_next=61)
    head = d.state["audit_head"]
    d.ok("reset-state")
    s = d.state
    assert (s["inbox_through"], s["flooded"], s["locked"], s["totp_last_step"], s["pending"]) == (60, False, True, 77, {})
    assert s["totp_failures"] == failures
    assert s["watch"]["alpha"]["events_offset"] == (d.jobs() / "events.jsonl").stat().st_size
    said = [(seq, m["kind"], (m["key"] or "").split(":")[0]) for seq, m in d.sent().items() if seq > 500]
    assert said == [(501, "alert", "lock"), (502, "notice", ""), (503, "notice", "")], said
    assert d.rows()[-1]["prev"] == head["hash"] and d.rows()[-1]["command"] == "reset-state"
    d.ok("audit", "verify")
    d.ok("unlock")
    d.ok("reset-state")
    assert d.state["locked"] is False, "one that was open stays open"


def test_reset_state_without_a_state_it_can_read_is_locked():
    for ruin in ("{", '{"v": 1, "locked": false}', None):
        d = Host()
        d.ok("init")
        head = d.state["audit_head"]
        remote.write_json(d.out / "heartbeat.json", {"v": 1, "audit_head": head})
        path = d.remote / "state.json"
        path.unlink() if ruin is None else path.write_text(ruin, encoding="utf-8")
        d.ok("reset-state")
        assert d.state["locked"] is True, ruin
        step = int(NOW.timestamp()) // 30
        assert d.state["totp_last_step"] >= step + 1, "a code that may have been used must stay used"
        assert remote.audit_verify(d.remote / "audit.jsonl", (d.remote / "audit.key").read_bytes(),
                                   d.state["audit_head"], head) is None
        # Nothing anchors the log now, so rows cut off its end would not show.
        path.write_text("{", encoding="utf-8")
        (d.out / "heartbeat.json").unlink()
        assert "anchor" in d.no("reset-state")


def test_reset_state_takes_up_a_row_written_just_before_a_stop():
    d = Host()
    d.ok("init")
    before = (d.remote / "state.json").read_bytes()
    d.ok("enroll")
    (d.remote / "state.json").write_bytes(before)  # as if it stopped after the row and before state.json
    assert "goes on after row 0" in d.no("audit", "verify")
    d.ok("reset-state")
    assert [r["command"] for r in d.rows()] == ["init", "enroll", "reset-state"]
    d.ok("audit", "verify")


def test_reset_state_never_covers_up_a_changed_log():
    d = Host()
    d.ok("init")
    d.ok("enroll")
    log = d.remote / "audit.jsonl"
    whole = log.read_bytes()
    first, second = whole.splitlines(keepends=True)
    for bad in (first, whole.replace(b'"enroll"', b'"unlock"'), b"", whole + b"{}\n", whole[:-1]):
        log.write_bytes(bad)
        d.no("reset-state")
        d.no("audit", "verify")
    log.unlink()
    d.no("reset-state")
    log.write_bytes(whole)
    (d.remote / "audit.key").write_bytes(b"x" * 32)
    d.no("reset-state")
    (d.remote / "audit.key").unlink()
    assert "audit.key" in d.no("reset-state")


def test_audit_verify_says_what_is_wrong():
    d = Host()
    assert "init" in d.no("audit", "verify")
    d.ok("init")
    d.ok("enroll")
    assert "2 rows" in d.ok("audit", "verify")
    remote.write_json(d.out / "heartbeat.json", {"v": 1, "audit_head": d.state["audit_head"]})
    assert "2 rows" in d.ok("audit", "verify")
    remote.write_json(d.out / "heartbeat.json", {"v": 1, "audit_head": {"count": 9, "hash": "0" * 64}})
    assert "truncated after row 1" in d.no("audit", "verify")
    (d.out / "heartbeat.json").write_text("{", encoding="utf-8")
    d.ok("audit", "verify")  # one that cannot be read anchors nothing
    log = d.remote / "audit.jsonl"
    log.write_bytes(log.read_bytes().splitlines(keepends=True)[0])
    assert "truncated after row 0" in d.no("audit", "verify")


def test_from_init_to_a_confirmed_command():
    d = Host()
    d.actions = d.actions._replace(approve=proc.approved)
    stop = d.home / "work" / "alpha" / "stop"

    def send(seq, text):
        """One message to a `serve` that starts for it and ends after it: the reply."""
        d.envelope(seq, text)
        d.ok("serve", "--once")
        reply, = [m["text"] for m in d.sent().values() if m["reply_to"] == seq]
        return reply

    d.ok("init")
    d.ok("enroll")
    code = remote.totp((d.remote / "totp.key").read_bytes(), int(d.now.timestamp()) // 30)
    stop.touch()
    ok = re.search(r"/ok [0-9a-f]{16}", send(1, "/resume alpha"))[0]
    assert "alpha: resumed" in send(2, f"{ok} {code}") and not stop.exists()
    d.ok("reset-state")
    stop.touch()
    assert ok in send(3, "/resume alpha")
    assert "code used" in send(4, f"{ok} {code}") and stop.exists(), "a reset does not give a spent code back"
    d.ok("audit", "verify")
    assert [r["command"] for r in d.rows() if r["decision"] in ("host", "ran")] == ["init", "enroll", "resume", "reset-state"]


def test_an_unknown_command_only_shows_the_usage():
    d = Host()
    for argv in ([], ["audit"], ["init", "now"], ["reset"], ["--help"]):
        code, out, err = d.run(*argv)
        assert code == 2 and "reset-state" in err and not out, argv
    assert not d.remote.exists()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
