"""The host commands of remote operations (RM-096, slice 3c): init, enroll, unlock, reset-state and audit verify, in
factory/bin/remote.py. A stand-in terminal and made-up keys in a temporary folder: no network, no real key.

Run from anywhere: python factory/test_remote_host.py
"""

import base64
import contextlib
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


@contextlib.contextmanager
def patched(owner, name, value):
    real = getattr(owner, name)
    setattr(owner, name, value)
    try:
        yield real
    finally:
        setattr(owner, name, real)


def replies(messages):
    return [m["reply_to"] for m in messages if m["kind"] == "reply"]


def test_one_reset_state_ends_a_flood():
    with patched(remote, "INBOX_FULL", 5):
        d = Host()
        d.ok("init")
        for seq in range(1, 7):
            d.envelope(seq, "/status")
        d.tick()
        assert (d.beat["state"], d.beat["acked_through"]) == ("flooded", 0)
        d.service, before = None, d.beat
        d.ok("reset-state")
        # Hermes deletes only what the heartbeat acks. The rest still says when `serve` ticked last, and how that was.
        assert d.beat == {**before, "acked_through": 6, "audit_head": d.state["audit_head"]}
        d.envelope(7, "/status alpha")  # and it has deleted nothing yet
        assert replies(d.tick()) == [7] and d.beat["state"] == "ok", d.beat
        d.service = None
        for seq in range(8, 12):
            d.envelope(seq, "/status alpha")
        assert replies(d.tick()) == [8, 9, 10, 11], "a restart does not count them again"
        d.envelope(12, "/status")
        d.tick()
        assert d.beat["state"] == "flooded", "what came after the reset counts, handled or not"
        d.service = None
        (d.out / "heartbeat.json").unlink()
        d.ok("reset-state")
        assert not (d.out / "heartbeat.json").exists(), "there is no last tick to tell of"


def test_reset_state_says_when_the_inbox_is_too_full_even_so():
    with patched(remote, "INBOX_FULL", 5):
        for junk in (False, True):
            d = Host()
            d.ok("init")
            for seq in range(1, 52):
                d.envelope(seq, "/status")
            if junk:
                for n in range(6):
                    (d.into / "in" / f"00{n}.json").touch()
            d.tick()
            d.service = None
            assert "too many files" in d.ok("reset-state")
            d.prune()
            d.envelope(52, "/status alpha")
            assert replies(d.tick()) == ([] if junk else [52]), "Hermes deletes its own files, and no others"
        d = Host()
        d.ok("init")
        assert "too many" not in d.ok("reset-state")


def test_init_beside_a_full_inbox_is_no_flood():
    with patched(remote, "INBOX_FULL", 5):
        d = Host()
        for seq in range(1, 8):
            d.envelope(seq, "/status")
        d.ok("init")
        d.envelope(8, "/status alpha")
        assert replies(d.tick()) == [8] and d.beat["state"] == "ok"


def test_init_refuses_when_serve_would_find_the_inbox_flooded():
    # Hermes deletes only what a heartbeat acks, and init leaves none, so waiting would not help either.
    with patched(remote, "INBOX_FULL", 5):
        for names in ([f"{seq}.json" for seq in range(1, 52)], [f"00{n}.json" for n in range(6)]):
            d = Host()
            d.hermes(inbox_next=52)
            for name in names:
                (d.into / "in" / name).touch()
            said = d.no("init")
            assert "too many files" in said and "then run `factory remote init` again" in said, said
            for name in names:
                (d.into / "in" / name).unlink()
            d.ok("init")
            d.envelope(52, "/status alpha")
            assert replies(d.tick()) == [52] and d.beat["state"] == "ok"


def test_reset_state_says_when_hermes_was_not_told():
    def held(src, dst):
        if Path(dst).name == "heartbeat.json":
            raise PermissionError(13, "a reader has it open")  # as Windows says
        return real(src, dst)

    with patched(remote, "INBOX_FULL", 5):
        for files in (6, 51):
            for why in ("open", "gone", "broken"):
                d = Host()
                d.ok("init")
                for seq in range(1, files + 1):
                    d.envelope(seq, "/status")
                d.tick()
                d.service, beat = None, d.out / "heartbeat.json"
                if why == "gone":
                    beat.unlink()
                if why == "broken":
                    beat.write_text("{", encoding="utf-8")
                with patched(os, "replace", held if why == "open" else os.replace) as real:
                    said = d.ok("reset-state")
                assert "the state is new" in said and "heartbeat.json" in said, (why, said)
                assert d.state["inbox_through"] == files and d.state["flooded"] is False
                assert d.rows()[-1]["command"] == "reset-state"
                if files == 51:
                    assert "too many files" in said and "Delete them by hand" in said, (why, said)
                    assert "Hermes now deletes" not in said, "it was told nothing, so nobody need wait for it"
                    continue
                d.envelope(7, "/status alpha")
                assert replies(d.tick()) == [7] and d.beat["acked_through"] == 7, why


def test_a_host_command_that_cannot_send_says_what_it_did():
    # The state is new by then, so an error would look like a command that did nothing, and init cannot run again.
    def full(*args):
        raise OSError(28, "No space left on device")

    d = Host()
    with patched(remote, "outbox_put", full):
        said = d.ok("init")
    assert "remote is set up" in said and said.count("not sent to Telegram (OSError): watching ") == 2, said
    d.change(locked=True)
    with patched(remote, "outbox_put", full):
        said = d.ok("reset-state")
    assert "the state is new" in said and "not sent to Telegram (OSError): resume and retry are locked" in said, said
    assert [r["command"] for r in d.rows()] == ["init", "reset-state"] and d.sent() == {} and d.state["outbox_next"] == 1
    d.envelope(1, "/status alpha")
    assert replies(d.tick()) == [1]


def test_reset_state_keeps_what_it_knew_of_the_outbox_and_the_refusals():
    # hermes.json is away for a moment, and Hermes still holds its number: anything at or below that is never sent.
    d = Host()
    d.ok("init")
    d.hermes(sent_through=499)
    d.tick()
    d.service, refusals = None, {"hour": "2026-12-06T12", "counts": {"malformed": 35}}
    d.change(locked=True, outbox_dropped=7, refusals=refusals)
    seen = d.state["hermes_seen"]
    for path in (*(d.out / "out").iterdir(), d.into / "hermes.json"):
        path.unlink()
    d.ok("reset-state")
    assert list(d.sent()) == [500, 501, 502] and d.sent()[500]["key"].startswith("lock:")
    assert (d.state["outbox_next"], d.state["hermes_seen"], d.state["refusals"]) == (503, seen, refusals)
    d.hermes(sent_through=499)
    assert d.tick() == [] and list(d.sent()) == [500, 501, 502], "none was taken as sent"
    d.hermes(sent_through=502)
    assert ["7 message(s)" in m["text"] for m in d.tick()] == [True], "what was dropped is still told"


def test_a_state_with_a_wrong_field_is_refused_by_name():
    at = "2026-12-06T12:00:00Z"
    for field, bads in (
            ("refusals", ({"hour": "2026-12-06T11"}, {"hour": "x", "counts": []}, {"hour": 5, "counts": {}},
                          {"hour": "2026-12-06T11", "counts": {"malformed": "many"}})),
            ("hermes_seen", ({"at": 5, "sent_through": 0}, {"at": at}, {"at": at, "sent_through": None}, {"at": "today", "sent_through": 0})),
            ("alerted", ({"lock:x": None}, {"lock:x": 5}, {"nocolon": at}, {"lock:x": "today"})),
            ("watch", ({"alpha": {"last_event_at": 7}}, {"alpha": {"last_event_at": "x"}}, {"alpha": None}, {"alpha": []},
                       {"alpha": {"stopped": [[]]}}, {"alpha": {"events_offset": "1"}}, {"alpha": {"events_offset": -1}},
                       {"alpha": {"else": 1}})),
            ("totp_failures", ([5], [{}], [{"at": "x"}])),
            ("pending", [{"a" * 16: {**dict.fromkeys(remote.PENDING, at), **wrong}}
                         for wrong in ({"project": 5}, *({"job": job} for job in ([], {}, 0.0, 0, False, 5)))]),
            ("inbox_missing", ({"seq": 1}, {"seq": "1", "since": at}, {"seq": 1, "since": "x"})),
            ("inbox_gaps", (None, [5], [[1]], [[1, "2"]], [[-1, 2]], [{"1": 2}])),
            ("inbox_skipped", (None, -1, True))):
        for bad in bads:
            d = Host()
            d.ok("init")
            d.change(**{field: bad})
            for argv in (["serve", "--once"], ["unlock"], ["enroll"]):
                said = d.no(*argv)
                assert "bad state" in said and field in said, (field, bad, argv, said)
        # Such a state says nothing for sure, so reset-state takes it as one it cannot read, and copies none of it.
        remote.write_json(d.out / "heartbeat.json", {"v": 1, "audit_head": d.state["audit_head"]})
        d.ok("reset-state")
        assert d.state["locked"] is True and d.state["refusals"] is None
        assert d.run("serve", "--once")[0] == 0, field


def test_init_beside_an_old_totp_key_gives_no_used_code_back():
    d = Host()
    d.actions = d.actions._replace(approve=proc.approved)
    stop = d.home / "work" / "alpha" / "stop"

    def resume():
        stop.touch()
        d.said = d.state["inbox_through"]
        ok = re.search(r"/ok [0-9a-f]{16}", d.say("/resume alpha"))[0]
        reply = d.say(f"{ok} {code}")
        d.service = None
        return reply

    d.ok("init")
    d.ok("enroll")
    code = remote.totp((d.remote / "totp.key").read_bytes(), int(d.now.timestamp()) // 30)
    assert "alpha: resumed" in resume()
    for name in ("state.json", "audit.key", "audit.jsonl"):
        (d.remote / name).unlink()
    assert "factory remote unlock" in d.ok("init"), "nothing says that it was not locked"
    assert d.state["locked"] is True and d.state["totp_last_step"] == int(d.now.timestamp()) // 30 + 1
    d.ok("unlock")
    assert "code used" in resume() and stop.exists()


def test_init_does_not_go_on_beside_the_old_heartbeat():
    d, real = Host(), Path.unlink
    remote.write_json(d.out / "heartbeat.json", {"v": 1, "audit_head": {"count": 812, "hash": "0" * 64}})

    def unlink(path, *args, **more):
        if path.name == "heartbeat.json":
            raise PermissionError(13, "a reader has it open")  # as Windows says
        return real(path, *args, **more)

    with patched(Path, "unlink", unlink):
        assert "heartbeat.json" in d.no("init")
    d.ok("init")
    d.ok("audit", "verify")


def test_enroll_says_it_made_a_key_only_when_it_did():
    d = Host()
    d.ok("init")

    def full(*args):
        raise OSError(28, "No space left on device")

    for name in ("_write_key", "audit_append"):  # the key, or its row
        with patched(remote, name, full):
            assert "No space left" in d.no("enroll"), name
    assert [r["command"] for r in d.rows()] == ["init"]
    (d.remote / ".totp.key.tmp").write_bytes(b"x" * 20)  # what a stop in the middle leaves: a key nobody was shown
    d.ok("enroll")
    assert (d.remote / "totp.key").read_bytes() != b"x" * 20 and not (d.remote / ".totp.key.tmp").exists()
    assert [r["command"] for r in d.rows()] == ["init", "enroll"]


def test_audit_verify_beside_a_busy_serve():
    d = Host()
    d.ok("init")
    d.tick()
    for seq in range(1, 9):
        d.envelope(seq)
    real, saw = remote._walk, []

    def busy(path, key, anchors):  # after verify read the anchors, and before it reads the log
        d.service.handle(d.service.state["inbox_through"] + 1)
        d.service.beat("ok")
        saw.append(anchors["state.json"]["count"])
        return real(path, key, anchors)

    with patched(remote, "_walk", busy):
        assert "2 rows, every one in order" in d.ok("audit", "verify")
    assert saw == [0, 1], "the anchor got to where the log was"

    def unanchored(path, key, anchors):  # rows that no state.json ever anchors are not a busy serve's
        remote.audit_append(path, key, ahead, {"decision": "ran"}, d.now)
        return real(path, key, anchors)

    ahead = d.state
    with patched(remote, "_walk", unanchored):
        code, _, said = d.run("audit", "verify")
    assert code == 1 and "goes on after row 2" in said, said


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
