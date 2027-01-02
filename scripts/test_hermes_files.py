"""RM-067 slice 7a: deploy/hermes.py's file side, against drop folders made here and a stand-in send function.
No network, no Telegram, no factory home. The formats are those of reference/design/rm017-remote-ops.md.

Run from anywhere: python scripts/test_hermes_files.py
"""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import hermes  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="hermes-files-"))
START = 1_800_000_000  # any moment; every clock here is a stand-in
MINUTE = 60
SEQ = re.compile(r"[0-9]+\.json")


class Case:
    """Two drop folders, a clock and a Telegram stand-in that keeps what it was sent."""
    running, every = None, []

    def __init__(self):
        self.every.append(self)
        self.dir = Path(tempfile.mkdtemp(dir=TMP))
        self.remote_in, self.remote_out = self.dir / "remote-in", self.dir / "remote-out"
        self.remote_in.mkdir()
        (self.remote_out / "out").mkdir(parents=True)
        self.now, self.sent, self.fail_on = START, [], None

    def send(self, text):
        if self.fail_on is not None and self.fail_on in text:
            raise OSError("no route to Telegram")
        self.sent.append(text)

    def hermes(self, **kw):
        """A new Hermes. The one before it, if any, has ended, as in a restart."""
        self.stop()
        self.running = hermes.Hermes(self.remote_in, self.remote_out, self.send, clock=lambda: self.now, **kw)
        return self.running

    def stop(self):
        if self.running:
            self.running.lock.close()

    def beat(self, ago=0, scan_ago=0, state="ok", acked=0, **over):
        """control's heartbeat, `ago` seconds old, with every key the design gives it."""
        self.write(self.remote_out / "heartbeat.json", {
            "v": 1, "at": hermes.stamp(self.now - ago), "hsf": "0.0.0+test", "state": state, "acked_through": acked,
            "locked": False, "scan": {"at": hermes.stamp(self.now - scan_ago), "ok": True, "errors": {}},
            "audit_head": {"count": 1, "hash": "0" * 64}, **over})

    def outbox(self, seq, text, /, **over):
        self.write(self.remote_out / "out" / f"{seq}.json", {
            "v": 1, "seq": seq, "at": hermes.stamp(self.now), "kind": "reply", "reply_to": 41, "severity": None,
            "key": None, "text": text, **over})

    def write(self, path, value):
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")

    def inbox(self):
        return sorted((p.name for p in (self.remote_in / "in").iterdir()), key=lambda n: (len(n), n))

    def envelope(self, seq):
        return json.loads((self.remote_in / "in" / f"{seq}.json").read_text(encoding="utf-8"))

    def state(self):
        return json.loads((self.remote_in / "hermes.json").read_text(encoding="utf-8"))


def message(h, text="/status", update_id=None, date=START):
    """One operator message; without an update_id, Telegram's next one."""
    if update_id is None:
        update_id = h.last_update_id + 1
    return h.receive(update_id=update_id, sender=123456789, chat=987654321, chat_type="private", message_id=77,
                     text=text, date=date)


def raises(kind, call):
    try:
        call()
    except kind as e:
        return e
    raise AssertionError(f"no {kind.__name__}")


# --- the inbox: remote-in/in/<seq>.json ---

def test_an_envelope_has_the_designs_fields():
    case = Case()
    assert message(case.hermes(), "/stop alpha 004-dark-mode", update_id=918273645) is True
    assert case.envelope(1) == {
        "v": 1, "seq": 1, "at": hermes.stamp(START), "source": "telegram", "update_id": 918273645,
        "from": 123456789, "chat": 987654321, "chat_type": "private", "message_id": 77,
        "text": "/stop alpha 004-dark-mode"}


def test_envelopes_are_written_by_rename_with_increasing_seq_and_utf8_text():
    case, h, moves = Case(), None, []
    h, replace = case.hermes(), os.replace

    def watched(src, dest):
        # The reader's view just before each rename: only whole files under names it reads.
        assert not SEQ.fullmatch(Path(src).name) and Path(src).name.startswith("."), src
        assert Path(src).parent == Path(dest).parent
        if SEQ.fullmatch(Path(dest).name):
            assert not Path(dest).exists(), dest
        json.loads(Path(src).read_bytes())
        replace(src, dest)
        moves.append((Path(src).name, Path(dest).name))  # after it: Windows may refuse one, and then it is tried again

    hermes.os.replace = watched
    try:
        for n in range(1, 12):
            assert message(h, f"/job alpha \u00e9\U0001f600 {n}", update_id=n)
    finally:
        hermes.os.replace = replace
    assert case.inbox() == [f"{n}.json" for n in range(1, 12)]
    assert [case.envelope(n)["seq"] for n in range(1, 12)] == list(range(1, 12))
    assert [m for m in moves if SEQ.fullmatch(m[1])] == [(f".{n}.json.tmp", f"{n}.json") for n in range(1, 12)]
    assert "\u00e9\U0001f600".encode() in (case.remote_in / "in" / "1.json").read_bytes()  # ensure_ascii=False
    assert (".hermes.json.tmp", "hermes.json") in moves


def test_every_file_is_flushed_to_the_disk_before_its_rename():
    # A rename that reaches the disk before the data does leaves an empty file under a name the reader takes.
    case, log = Case(), []
    h, fsync, replace = case.hermes(), os.fsync, os.replace

    def watched_fsync(fd):
        log.append(("fsync", os.fstat(fd).st_size))
        fsync(fd)

    def watched_replace(src, dest):
        size = os.stat(src).st_size
        replace(src, dest)
        log.append(("rename", size))

    hermes.os.fsync, hermes.os.replace = watched_fsync, watched_replace
    try:
        message(h)
        h.tick()
    finally:
        hermes.os.fsync, hermes.os.replace = fsync, replace
    assert len(log) >= 6 and log[0][1] > 100, log
    for flushed, renamed in zip(log[::2], log[1::2], strict=True):
        assert (flushed[0], renamed[0]) == ("fsync", "rename") and flushed[1] == renamed[1], log


def test_the_longest_message_fits_the_envelope_cap_and_a_longer_one_is_dropped():
    case = Case()
    h = case.hermes()
    for text in ("\U0001f600" * 4096, "\x01" * 4096):
        assert message(h, text)
    assert case.envelope(1)["text"] == "\U0001f600" * 4096
    assert max(p.stat().st_size for p in (case.remote_in / "in").iterdir()) <= 32 * 1024
    assert message(h, "x" * 4097, update_id=918273700) is False
    assert case.inbox() == ["1.json", "2.json"]
    assert (h.dropped, h.last_update_id, h.inbox_next) == (1, 918273700, 3)
    assert case.state()["dropped"] == 1, "a drop is on disk before the next poll"


def test_text_that_is_not_utf8_and_wrong_types_are_dropped_not_raised():
    # Telegram's JSON may carry a lone surrogate. Raising on it would stop Hermes on the same update forever.
    case = Case()
    h = case.hermes()
    assert message(h, "/status \ud800") is False
    assert message(h, None) is False
    assert message(h, "/status", date="yesterday") is False
    assert message(h, "/status", date=True) is False
    assert h.receive(5, "123", 1, "private", 1, "/status", START) is False
    assert h.receive(6, 123, 1, None, 1, "/status", START) is False
    assert message(h, "/status", update_id="7") is False
    assert case.inbox() == [] and h.dropped == 7 and h.inbox_next == 1
    assert message(h) and case.inbox() == ["1.json"]


def test_an_envelope_control_would_refuse_for_its_size_is_dropped():
    case = Case()
    h = case.hermes()
    good = {"sender": 123, "chat": 456, "chat_type": "private", "message_id": 7, "text": "/status",
            "date": START}
    digits = 10 ** 3999
    for n, over in enumerate([
            {"chat_type": "x" * 40_000},
            {"text": "\x01" * 4096, "chat_type": "x" * 8_300},  # each of them alone fits
            {"text": "\x01" * 4096, "update_id": digits, "sender": digits, "chat": digits, "message_id": digits},
            {"update_id": 10 ** 5000}, {"sender": -10 ** 5000}, {"message_id": 10 ** 5000}], 1):  # json refuses these
        last = h.last_update_id if "update_id" in over else n  # one that no counter reaches is not kept
        assert h.receive(**{**good, "update_id": n, **over}) is False, n
        assert case.inbox() == [] and h.inbox_next == 1, n
        assert (case.state()["dropped"], case.state()["last_update_id"]) == (n, last), n
    assert h.receive(**{**good, "update_id": 7, "date": 10 ** 5000}) is True, "a date later than now counts as now"
    assert case.inbox() == ["1.json"]


def test_an_envelope_carries_the_messages_own_time():
    # control refuses an envelope older than confirm_minutes, so a backlog from while Hermes was down must look old.
    case = Case()
    h = case.hermes()
    message(h, date=START - 3600)
    message(h, date=START + 3600)  # a skewed clock never makes an envelope younger than now
    message(h, date=-1)
    assert [case.envelope(n)["at"] for n in (1, 2, 3)] == [
        hermes.stamp(START - 3600), hermes.stamp(START), "1970-01-01T00:00:00Z"]


def test_an_update_that_telegram_delivers_twice_is_one_envelope():
    case = Case()
    h = case.hermes()
    assert message(h, "/ok abc 123456", update_id=10) is True
    for update_id in (10, 10, 5):  # 5 came before 10, so it was here before
        assert message(h, "/ok abc 123456", update_id=update_id) is False
    h = case.hermes()
    assert message(h, "/ok abc 123456", update_id=10) is False, "also after a restart"
    assert message(h, "\ud800", update_id=11) is False and message(h, "\ud800", update_id=11) is False
    assert case.inbox() == ["1.json"] and h.inbox_next == 2
    assert (case.state()["last_update_id"], case.state()["dropped"]) == (11, 1), "a repeat is not counted as dropped"
    assert message(h, update_id=12) is True and case.inbox() == ["1.json", "2.json"]


def test_a_command_after_a_quiet_week_is_not_taken_for_a_repeat():
    # Telegram's Bot API: with no update for a week, the next update_id is random, so it may be far below the last one.
    case = Case()
    h = case.hermes()
    message(h, update_id=918273645)
    assert message(h, "/pause all", update_id=40_000) is True and message(h, "/pause all", update_id=40_000) is False
    assert [case.envelope(n)["update_id"] for n in (1, 2)] == [918273645, 40_000] and h.last_update_id == 40_000
    assert message(h, "/status", update_id=40_001) is True


def test_after_a_restart_no_seq_is_reused():
    def next_seq(state=None, files=(), acked=None):
        case = Case()
        (case.remote_in / "in").mkdir()
        if state is not None:
            case.write(case.remote_in / "hermes.json", state)
        for n in files:
            case.write(case.remote_in / "in" / n, "{}")
        if acked is not None:
            case.beat(acked=acked)
        h = case.hermes()
        message(h)
        return max(int(n[:-5]) for n in case.inbox() if SEQ.fullmatch(n))

    saved = {"v": 1, "at": hermes.stamp(START), "inbox_next": 42, "sent_through": 7, "last_update_id": 9, "dropped": 0}
    assert next_seq() == 1
    assert next_seq(saved) == 42  # in/ pruned
    assert next_seq(saved, acked=41) == 42
    assert next_seq(saved, acked=60) == 61  # above acked_through
    assert next_seq(saved, files=["50.json"], acked=41) == 51  # stopped between the envelope and hermes.json
    assert next_seq(saved, files=[".90.json.tmp", "x91.json", "92.json.bak"], acked=41) == 42
    for bad in ("{", "[]", "\u0000", {**saved, "inbox_next": "42"}, {**saved, "inbox_next": True}):
        assert next_seq(bad, files=["50.json"], acked=60) == 61, bad


def test_a_heartbeat_first_seen_later_still_lifts_the_next_seq():
    # remote-in was made anew and control started after Hermes: a seq at or below acked_through would be refused.
    case = Case()
    h = case.hermes()
    case.beat(acked=30)
    h.tick()
    message(h)
    assert case.inbox() == ["31.json"]


def test_an_acked_through_no_counter_reaches_is_refused():
    # Taken once, it would lift inbox_next, which hermes.json keeps: past 250 digits no envelope has a file name.
    # 15 nines have a file name, but the seq after them has none.
    for digits in (15, 16, 30, 300, 4300, 5000):
        case = Case()
        h = case.hermes()
        case.write(case.remote_out / "heartbeat.json", '{"v": 1, "at": "%s", "state": "flooded", "acked_through": %s}'
                   % (hermes.stamp(START), "9" * digits))
        h.tick()
        assert message(h) and case.inbox() == ["1.json"], digits
        h = case.hermes()
        assert message(h) and case.inbox() == ["1.json", "2.json"] and case.state()["inbox_next"] == 3, digits
        case.now += 16 * MINUTE
        h.tick()
        assert case.sent == [f"factory silent since {hermes.stamp(START)}"], (digits, "a bad heartbeat is not fresh")


def test_the_largest_acked_through_that_is_taken_leaves_room_for_more_seqs():
    case = Case()
    case.beat(acked=10 ** 14 - 1)
    for n in range(3):
        assert message(case.hermes(), f"/job alpha {n}")
    assert case.inbox() == [f"{10 ** 14 + n}.json" for n in range(3)]
    assert [case.envelope(10 ** 14 + n)["text"] for n in range(3)] == [f"/job alpha {n}" for n in range(3)]
    case.beat(acked=10 ** 14 + 2)  # control has taken all three: a true number, however high
    case.hermes().tick()
    assert case.inbox() == []
    case.beat(acked=10 ** 14 + 3)  # nobody wrote that one
    h = case.hermes()
    assert h.inbox_next == 10 ** 14 + 3, h.inbox_next


def test_a_second_hermes_on_the_same_folders_is_refused():
    # Both would write the same seq, and the later envelope would replace the operator's earlier command.
    case = Case()
    h = case.hermes()
    assert message(h, "/stop alpha 004-dark-mode")
    raises(OSError, lambda: hermes.Hermes(case.remote_in, case.remote_out, case.send))
    code = "import sys; sys.path.insert(0, sys.argv[1]); import hermes; hermes.Hermes(*sys.argv[2:4], print)"
    second = [sys.executable, "-c", code, str(ROOT / "deploy"), str(case.remote_in), str(case.remote_out)]
    r = subprocess.run(second, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "another Hermes" in r.stderr, (r.returncode, r.stderr)
    assert message(h, "/status")
    assert [case.envelope(n)["text"] for n in (1, 2)] == ["/stop alpha 004-dark-mode", "/status"]
    h.lock.close()
    r = subprocess.run(second, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_a_second_hermes_is_refused_also_after_the_lock_file_changed_size():
    # Windows locks one byte of it, and unless told otherwise that is the one where the file ends at that moment.
    for before, after in ((10, 0), (0, 10)):
        case = Case()
        lock = case.remote_in / ".hermes.lock"
        lock.write_bytes(b"x" * before)
        case.hermes()
        with contextlib.suppress(OSError):  # Windows may refuse this, which is as good
            os.truncate(lock, after)
        raises(BlockingIOError, lambda: hermes.Hermes(case.remote_in, case.remote_out, case.send))


def test_an_acked_envelope_that_is_held_open_does_not_stop_the_outbox():
    # Windows refuses the unlink while a reader or a scanner holds the file.
    case, unlink = Case(), hermes.Path.unlink
    h = case.hermes()
    for n in (1, 2, 3):
        message(h, update_id=n)
    case.beat(acked=3)
    case.outbox(1, "alert")

    def held(path, missing_ok=False):
        if path.name == "1.json":
            raise PermissionError(13, "The process cannot access the file")
        unlink(path, missing_ok=missing_ok)

    hermes.Path.unlink = held
    try:
        h.tick()
    finally:
        hermes.Path.unlink = unlink
    assert case.sent == ["alert"] and case.inbox() == ["1.json"], (case.sent, case.inbox())
    h.tick()
    assert case.inbox() == []


def test_acked_envelopes_are_pruned():
    case = Case()
    h = case.hermes()
    for n in range(1, 13):
        message(h, update_id=n)
    case.write(case.remote_in / "in" / "note.txt", "not ours")
    h.tick()
    assert len(case.inbox()) == 13, "nothing is pruned before control acks it"
    case.beat(acked=10)
    h.tick()
    assert case.inbox() == ["11.json", "12.json", "note.txt"]
    message(h)
    assert "13.json" in case.inbox()


# --- hermes.json ---

def test_hermes_json_has_the_designs_fields_and_is_rewritten_every_tick():
    case = Case()
    h = case.hermes()
    h.tick()
    assert case.state() == {"v": 1, "at": hermes.stamp(START), "inbox_next": 1, "sent_through": 0,
                            "last_update_id": 0, "dropped": 0}
    message(h, update_id=55)
    case.outbox(3, "hello")
    case.beat()
    case.now += 50
    h.dropped += 2  # the Telegram side counts what its filter drops
    h.tick()
    want = {"v": 1, "at": hermes.stamp(START + 50), "inbox_next": 2, "sent_through": 3, "last_update_id": 55,
            "dropped": 2}
    assert case.state() == want
    again = case.hermes()
    again.tick()
    assert case.state() == want, "a restart keeps the counts"


def test_a_missing_remote_in_stops_hermes():
    case = Case()
    shutil.rmtree(case.remote_in)
    raises(FileNotFoundError, case.hermes)
    assert not case.remote_in.exists()


def test_a_hermes_json_that_cannot_be_read_stops_hermes():
    # Taken as a first start, it would send every message still in out/ again.
    case = Case()
    (case.remote_in / "hermes.json").mkdir()
    raises(OSError, case.hermes)


def test_a_rename_refused_for_a_moment_is_tried_again():
    # Windows refuses it while a scanner or a reader holds the old file open.
    case, replace, calls = Case(), os.replace, []
    h = case.hermes()

    def held(src, dest):
        if Path(dest).name != "hermes.json":
            return replace(src, dest)
        if len(calls) < 2 or h.dropped:
            calls.append(1)
            raise PermissionError(13, "Access is denied")
        replace(src, dest)

    hermes.os.replace = held
    try:
        h.tick()
        assert len(calls) == 2 and case.state()["inbox_next"] == 1
        h.dropped = 1  # held for good: it raises, it does not hang or go on without the file
        raises(PermissionError, h.tick)
    finally:
        hermes.os.replace = replace


def test_nothing_is_sent_while_hermes_json_cannot_be_written():
    # sent_through could not be kept, so every restart would send the same messages again.
    case = Case()
    h, write = case.hermes(), hermes.write_json
    case.beat()
    case.outbox(1, "one")

    def full(path, value):
        raise OSError(28, "No space left on device")

    hermes.write_json = full
    try:
        raises(OSError, h.tick)
    finally:
        hermes.write_json = write
    assert case.sent == []
    h.tick()
    assert case.sent == ["one"]


# --- the outbox: remote-out/out/<seq>.json ---

def test_outbox_messages_are_sent_in_order_once_across_a_restart():
    case = Case()
    case.beat()
    for n in (10, 9, 11, 2):  # 10 sorts before 9 as text; a gap is control's own pruning
        case.outbox(n, f"m{n}")
    h = case.hermes()
    h.tick()
    assert case.sent == ["m2", "m9", "m10", "m11"]
    h.tick()
    h = case.hermes()
    h.tick()
    assert case.sent == ["m2", "m9", "m10", "m11"]
    case.outbox(12, "m12")
    h.tick()
    assert case.sent[4:] == ["m12"]


def test_a_failed_send_is_retried_in_order_and_nothing_before_it_repeats():
    case = Case()
    case.beat()
    for n in (1, 2, 3):
        case.outbox(n, f"m{n}")
    case.fail_on = "m2"
    h = case.hermes()
    h.tick()
    h.tick()
    assert case.sent == ["m1"] and case.state()["sent_through"] == 1
    case.fail_on = None
    case.hermes().tick()  # a restart in the middle
    assert case.sent == ["m1", "m2", "m3"] and case.state()["sent_through"] == 3


def test_a_half_written_outbox_file_is_never_sent():
    case = Case()
    case.beat()
    out = case.remote_out / "out"
    whole = json.dumps({"v": 1, "seq": 1, "at": hermes.stamp(START), "kind": "alert", "reply_to": None,
                        "severity": "high", "key": "k", "text": "whole"})
    case.write(out / ".1.json.tmp", whole[:40])
    case.write(out / "2.json.tmp", whole)
    case.write(out / "x3.json", whole)
    h = case.hermes()
    h.tick()
    assert case.sent == [] and case.state()["sent_through"] == 0
    case.write(out / ".1.json.tmp", whole)
    os.replace(out / ".1.json.tmp", out / "1.json")
    h.tick()
    assert case.sent == ["whole"]


def test_a_message_renamed_in_during_the_listing_is_not_skipped():
    # A folder listing is no snapshot: it may show 2 and miss 1, which was renamed in just before it.
    case = Case()
    case.beat()
    case.outbox(1, "m1")
    case.outbox(2, "m2")
    h, real, calls = case.hermes(), hermes.seqs, []

    def torn(folder):
        found = real(folder)
        if folder.name == "out":
            calls.append(1)
            if len(calls) == 1:
                found.remove(1)
        return found

    hermes.seqs = torn
    try:
        h.tick()
    finally:
        hermes.seqs = real
    assert case.sent == ["m1", "m2"]


def test_messages_renamed_in_between_the_listings_wait_when_one_of_them_is_missed():
    # The second listing may be the torn one: it shows 4 and misses 3. Sending 4 now would skip 3 for good.
    case = Case()
    case.beat()
    case.outbox(1, "m1")
    h, real, calls = case.hermes(), hermes.seqs, []

    def torn(folder):
        found = real(folder)
        if folder.name == "out":
            calls.append(1)
            if len(calls) == 1:
                for n in (2, 3, 4):
                    case.outbox(n, f"m{n}")
            elif len(calls) == 2:
                found.remove(3)
        return found

    hermes.seqs = torn
    try:
        h.tick()
        h.tick()
    finally:
        hermes.seqs = real
    assert case.sent == ["m1", "m2", "m3", "m4"]


def test_a_message_that_cannot_be_opened_is_named_and_does_not_block_the_next():
    case = Case()
    case.beat()
    for n in (1, 3, 4):
        case.outbox(n, f"m{n}")
    (case.remote_out / "out" / "2.json").mkdir()  # denied on Windows, "is a directory" on Linux; both are OSError
    h = case.hermes()
    h.tick()
    h.tick()
    assert case.sent == ["m1", "outbox message 2 is malformed and was not sent", "m3", "m4"]
    assert case.state()["sent_through"] == 4


def test_a_message_that_is_held_for_a_moment_is_still_sent():
    for error in (PermissionError(13, "Access is denied"), OSError(5, "Input/output error")):
        case, read, calls = Case(), hermes.read_json, []
        case.beat()
        for n in (1, 2):
            case.outbox(n, f"m{n}")
        h = case.hermes()

        def held(path):
            if path.name == "1.json" and len(calls) < 2:
                calls.append(1)
                raise error
            return read(path)

        hermes.read_json = held
        try:
            h.tick()
        finally:
            hermes.read_json = read
        assert case.sent == ["m1", "m2"] and len(calls) == 2, (error, case.sent)


def test_a_malformed_message_with_a_high_number_does_not_hide_the_ones_below_it():
    # sent_through passes what was sent. Moved to the number of a junk file, it would hide every later alert for good.
    top = "9" * 15
    named = f"outbox message {top} is malformed and was not sent"
    well_formed = {"v": 1, "seq": 2, "at": hermes.stamp(START), "kind": "alert", "reply_to": None, "severity": "high",
                   "key": "k", "text": "two"}
    for junk in ("junk", well_formed):  # the second is message 2 under a wrong name
        case = Case()
        case.beat()
        case.outbox(1, "one")
        h = case.hermes()
        h.tick()
        case.write(case.remote_out / "out" / f"{top}.json", junk)
        h.tick()
        assert case.state()["sent_through"] == 1, "control must not prune a message that was not sent"
        case.outbox(2, "two")
        case.outbox(3, "three")
        h.tick()
        h = case.hermes()
        h.tick()
        assert case.sent == ["one", named, "two", "three"] and case.state()["sent_through"] == 3, case.sent
        case.outbox(4, "four")
        h.tick()
        assert case.sent[4:] == ["four"], case.sent


def test_a_junk_file_with_a_high_number_does_not_hide_a_torn_listing():
    case = Case()
    case.beat()
    case.write(case.remote_out / "out" / f"{'9' * 15}.json", "junk")
    h, real, calls = case.hermes(), hermes.seqs, []
    h.tick()

    def torn(folder):
        found = real(folder)
        if folder.name == "out":
            calls.append(1)
            if len(calls) == 1:
                for n in (1, 2):
                    case.outbox(n, f"m{n}")
            elif len(calls) == 2:
                found.remove(1)
        return found

    hermes.seqs = torn
    try:
        h.tick()
        h.tick()
    finally:
        hermes.seqs = real
    assert case.sent[1:] == ["m1", "m2"], case.sent


def test_a_bad_outbox_file_is_named_once_also_across_a_restart_and_again_when_it_comes_back():
    for name, called in (("5.json", "message 5"), ("007.json", "file 007.json")):
        case, said = Case(), f"outbox {called} is malformed and was not sent"
        case.beat()
        case.write(case.remote_out / "out" / name, "{")
        for _ in range(3):
            h = case.hermes()
            h.tick()
        h.tick()
        assert case.sent == [said], case.sent
        (case.remote_out / "out" / name).unlink()
        h.tick()
        case.write(case.remote_out / "out" / name, "{")
        h.tick()
        h.tick()
        assert case.sent == [said] * 2, case.sent


def test_more_bad_files_than_are_kept_do_not_stop_hermes():
    # The file that keeps their names has a size limit, and one over it must not end every tick.
    case = Case()
    case.beat()
    h = case.hermes()
    h.told_bad = {f"{n:0250}.json" for n in range(6000)}
    h.remember()
    case.hermes().tick()
    assert case.sent == []


def test_a_link_in_the_outbox_is_not_followed():
    # It may lead out of the drop folder, so it is not a message from control.
    case = Case()
    case.beat()
    case.outbox(2, "from outside the drop folder")
    case.outbox(3, "three")
    message_2, outside, is_symlink = case.remote_out / "out" / "2.json", case.dir / "outside.json", Path.is_symlink
    os.replace(message_2, outside)
    try:
        os.symlink(outside, message_2)
    except OSError:  # Windows without the right to make links: a file that says it is one
        os.replace(outside, message_2)
        hermes.Path.is_symlink = lambda path: path == message_2
    try:
        case.hermes().tick()
    finally:
        hermes.Path.is_symlink = is_symlink
    assert case.sent == ["outbox message 2 is malformed and was not sent", "three"], case.sent


def test_a_pipe_does_not_hang_a_tick():
    # Opening one for reading waits until something opens it for writing.
    if not hasattr(os, "mkfifo"):  # Windows has none
        return

    def tick(h, pipe):
        done = threading.Event()
        threading.Thread(target=lambda: (h.tick(), done.set()), daemon=True).start()
        if not done.wait(20):
            os.close(os.open(pipe, os.O_RDWR))  # lets the thread go on
            raise AssertionError(f"{pipe.name}: the tick hangs")

    case = Case()
    case.beat()
    case.outbox(1, "one")
    case.outbox(3, "three")
    os.mkfifo(case.remote_out / "out" / "2.json")
    h = case.hermes()
    tick(h, case.remote_out / "out" / "2.json")
    assert case.sent == ["one", "outbox message 2 is malformed and was not sent", "three"], case.sent
    pipe = case.remote_out / "out" / "4.json"  # one with a writer, and a message in it
    os.mkfifo(pipe)
    writer = os.open(pipe, os.O_RDWR)
    os.write(writer, (case.remote_out / "out" / "3.json").read_bytes().replace(b'"seq": 3', b'"seq": 4'))
    tick(h, pipe)
    os.close(writer)
    assert case.sent[3:] == ["outbox message 4 is malformed and was not sent"], case.sent
    (case.remote_out / "heartbeat.json").unlink()
    os.mkfifo(case.remote_out / "heartbeat.json")
    case.now += 16 * MINUTE
    tick(h, case.remote_out / "heartbeat.json")
    assert case.sent[4:] == [f"factory silent since {hermes.stamp(START)}"], case.sent


def test_a_file_name_that_is_a_number_but_no_seq_is_named_once():
    # Each matches the design's ^[0-9]+\.json$. Taken as the number it stands for, 007.json would open 7.json, and one
    # name of many digits would lift sent_through past every later message.
    case = Case()
    case.beat()
    strays = ["0.json", "007.json", "9" * 16 + ".json", "9" * 90 + ".json"]
    for name in strays:
        case.outbox(name[:-5], f"text of {name}", seq=int(name[:-5]))
    case.outbox(8, "eight")
    h = case.hermes()
    h.tick()
    h.tick()
    assert case.sent[0] == "eight" and sorted(case.sent[1:]) == sorted(
        f"outbox file {name} is malformed and was not sent" for name in strays), case.sent
    case.outbox(9, "nine")
    h.tick()
    assert case.sent[5:] == ["nine"] and case.state()["sent_through"] == 9


def test_a_backlog_is_sent_in_parts_so_the_inbox_is_polled_in_between():
    case = Case()
    case.beat()
    for n in range(1, 46):
        case.outbox(n, f"m{n}")
    h = case.hermes()
    assert h.tick() is True and case.sent == [f"m{n}" for n in range(1, 21)], "more waits: poll again at once"
    assert h.tick() is True and len(case.sent) == 40
    case.fail_on = "m43"
    assert h.tick() is False, "after a failed send there is no hurry"
    case.fail_on = None
    assert h.tick() is False and case.sent == [f"m{n}" for n in range(1, 46)]
    assert h.tick() is False
    for n in range(46, 66):
        case.outbox(n, f"m{n}")
    assert h.tick() is False and len(case.sent) == 65, "20 waited and 20 were sent: nothing more waits"


def test_a_malformed_outbox_message_is_named_and_does_not_block_the_next():
    bad = [("{", {}), ("[]", {}), ("[" * 100_000, {}),
           (None, {"v": 2}), (None, {"seq": 7}), (None, {"kind": "command"}), (None, {"kind": []}),
           (None, {"v": True}), (None, {"v": 1.0}), (None, {"seq": True}), (None, {"seq": 1.0}),
           (None, {"text": None}), (None, {"text": " \n"}), (None, {"text": "x" * 3501}), (None, {"text": "\ud800"})]
    for raw, over in bad:
        case = Case()
        case.beat()
        case.outbox(1, "x", **over)
        if raw is not None:
            case.write(case.remote_out / "out" / "1.json", raw)
        case.outbox(2, "y" * 3500)
        case.hermes().tick()
        assert case.sent == ["outbox message 1 is malformed and was not sent", "y" * 3500], (str(raw)[:9], over)


def test_a_message_control_pruned_during_the_pass_is_skipped():
    case = Case()
    case.beat()
    for n in (1, 2, 3):
        case.outbox(n, f"m{n}")
    h, send = case.hermes(), case.send

    def prune_then_send(text):
        (case.remote_out / "out" / "2.json").unlink(missing_ok=True)
        send(text)

    h.send = prune_then_send
    h.tick()
    assert case.sent == ["m1", "m3"]


# --- liveness: remote-out/heartbeat.json ---

def test_a_stale_heartbeat_says_silent_once_and_back_once():
    case = Case()
    case.beat()
    h = case.hermes()
    h.tick()
    case.now += 15 * MINUTE
    h.tick()
    assert case.sent == [], "15 minutes is not yet older than silent_minutes"
    case.now += 1
    for _ in range(3):
        h.tick()
        case.now += MINUTE
    assert case.sent == [f"factory silent since {hermes.stamp(START)}"]
    case.beat()
    h.tick()
    h.tick()
    assert case.sent[1:] == ["factory back"]
    case.now += 16 * MINUTE  # a second outage is told again
    h.tick()
    assert len(case.sent) == 3 and case.sent[2].startswith("factory silent since ")


def test_a_restart_neither_loses_the_back_message_nor_repeats_the_others():
    case = Case()
    case.beat()
    case.hermes().tick()
    case.now += 16 * MINUTE
    for _ in range(3):
        case.hermes().tick()
    silent = f"factory silent since {hermes.stamp(START)}"
    assert case.sent == [silent]
    (case.remote_out / "heartbeat.json").unlink()  # nothing says that it is back
    case.hermes().tick()
    assert case.sent == [silent]
    case.beat()
    case.hermes()  # stopped before its first tick
    for _ in range(3):
        case.hermes().tick()
        case.now += MINUTE
        case.beat()
    assert case.sent == [silent, "factory back"]
    case.now += 30 * MINUTE
    case.beat(scan_ago=20 * MINUTE, state="flooded")
    for _ in range(3):
        case.hermes().tick()
    assert case.sent[2:] == [f"factory not scanning since {hermes.stamp(case.now - 20 * MINUTE)}",
                             "remote inbox flooded"], case.sent
    (case.remote_out / "heartbeat.json").unlink()  # nothing says that the state has changed
    case.hermes().tick()
    case.beat(scan_ago=20 * MINUTE, state="flooded")
    case.hermes().tick()
    assert len(case.sent) == 4, case.sent
    case.beat()
    for _ in range(3):
        case.hermes().tick()
    assert case.sent[4:] == ["factory back"]


def test_a_heartbeat_that_is_gone_after_a_restart_ages_from_the_last_one_seen():
    case = Case()
    case.beat()
    h = case.hermes()
    case.now += 14 * MINUTE
    case.beat()
    h.tick()
    (case.remote_out / "heartbeat.json").unlink()
    case.now += 10 * MINUTE
    case.hermes().tick()
    assert case.sent == [], "the last heartbeat is 10 minutes old"
    case.now += 6 * MINUTE
    case.hermes().tick()
    assert case.sent == [f"factory silent since {hermes.stamp(START + 14 * MINUTE)}"], case.sent


def test_what_was_told_is_kept_in_a_dot_file_and_a_damaged_one_counts_as_none():
    # hermes.json has the design's fields and no other. control ignores a dot file.
    case = Case()
    case.hermes().tick()
    own = [p.name for p in case.remote_in.iterdir() if p.name not in ("in", "hermes.json")]
    assert ".told.json" in own and all(n.startswith(".") and not n.endswith(".tmp") for n in own), own
    good = json.loads((case.remote_in / ".told.json").read_text(encoding="utf-8"))
    good["trouble"] = "silent"  # believed in part, a damaged copy would give a "factory back"
    for bad in ("", "{", "[]", {}, {**good, "bad": None}, {**good, "bad": [[]]}, {**good, "told_at": "now"},
                {**good, "bad": [1, "a"]}, {**good, "bad": [None, "1.json"]}, {**good, "bad": ["\ud800"]},
                {k: v for k, v in good.items() if k != "told_at"}, {**good, "beat_at": None},
                {**good, "scan_at": "now"}, {**good, "scan_from": 5},
                {**good, "trouble": "fine"}, {**good, "trouble": []}, {**good, "state": "fine"}, {**good, "state": []}):
        case = Case()
        case.write(case.remote_in / ".told.json", bad)
        case.beat(state="flooded")
        case.hermes().tick()
        assert case.sent == ["remote inbox flooded"], (bad, case.sent)


def test_a_hermes_that_restarts_often_still_reports_a_control_that_never_came_up():
    for beats, said in ((False, "silent"), (True, "not scanning")):  # no heartbeat at all; heartbeats without a scan
        case = Case()
        for minute in range(0, 60, 2):
            if beats:
                case.beat(scan=None)
            if minute % 10 == 0:
                h = case.hermes()
            h.tick()
            case.now += 2 * MINUTE
        assert case.sent == [f"factory {said} since {hermes.stamp(START)}"], case.sent
    case = Case()
    for _ in range(3):  # each of the first two stops before its first tick
        h = case.hermes()
        case.now += 10 * MINUTE
    h.tick()
    assert case.sent == [f"factory silent since {hermes.stamp(START)}"], case.sent


def test_a_control_that_stops_is_silent_and_not_also_not_scanning():
    # Its last scan is always older than its last heartbeat, and still is when it comes back, before its first scan.
    case = Case()
    case.beat(scan_ago=30)
    h = case.hermes()
    for _ in range(100):
        case.now += 10
        h.tick()
    assert case.sent == [f"factory silent since {hermes.stamp(START)}"], case.sent
    for scan in ({"at": hermes.stamp(START - 30), "ok": True, "errors": {}}, None):
        case.beat(scan=scan)
        h.tick()
    assert case.sent[1:] == ["factory back"], case.sent
    for _ in range(20):  # it beats and never scans again
        case.now += MINUTE
        case.beat(scan=None)
        h.tick()
    assert len(case.sent) == 3 and case.sent[2].startswith("factory not scanning since "), case.sent


def test_a_control_that_is_off_or_misconfigured_gets_one_message_and_no_scan_alert():
    # It acts on nothing in these states, so it does not scan, and the design gives each of them one message.
    for state, said in (("disabled", "remote disabled"), ("config-invalid", "remote config invalid")):
        for last_scan in (None, hermes.stamp(START - 10)):
            case = Case()
            h = case.hermes()
            scan = last_scan and {"at": last_scan, "ok": True, "errors": {}}
            for _ in range(20):
                case.beat(state=state, scan=scan)
                h.tick()
                case.now += MINUTE
            assert case.sent == [said], (state, scan, case.sent)
            last_off = hermes.stamp(case.now - MINUTE)
            for _ in range(15):  # on again: it gets silent_minutes for its first scan
                case.beat(scan=scan)
                h.tick()
                case.now += MINUTE
            assert case.sent == [said], (state, scan, case.sent)
            case.beat(scan=scan)
            h.tick()
            assert case.sent[1:] == [f"factory not scanning since {last_off}"], (state, scan, case.sent)


def test_a_control_that_is_on_again_gets_its_first_scan_time_also_across_a_restart():
    case = Case()
    scan = {"at": hermes.stamp(START - 10), "ok": True, "errors": {}}
    for minute in range(30):  # off for 20 minutes, then on
        case.beat(state="disabled" if minute < 20 else "ok", scan=scan)
        case.hermes().tick()
        case.now += MINUTE
    assert case.sent == ["remote disabled"], case.sent


def test_a_control_that_came_up_while_hermes_was_away_gets_silent_minutes_for_its_first_scan():
    old = {"at": hermes.stamp(START), "ok": True, "errors": {}}
    for restart in (True, False):  # Hermes was down; it was held up
        for scan in (None, old):
            case = Case()
            case.beat()
            h = case.hermes()
            h.tick()
            case.now += 20 * MINUTE
            up = case.now
            for _ in range(16):
                case.beat(scan=scan)
                h = case.hermes() if restart else h
                h.tick()
                case.now += MINUTE
            assert case.sent == [], (restart, scan, case.sent)
            case.beat(scan=scan)
            h.tick()
            assert case.sent == [f"factory not scanning since {hermes.stamp(up)}"], (restart, scan, case.sent)
            case.now += 20 * MINUTE  # away again: that is no scan, so nothing is back
            case.beat(scan=scan)
            h.tick()
            assert len(case.sent) == 1, (restart, scan, case.sent)
            case.beat()
            h.tick()
            assert case.sent[1:] == ["factory back"], (restart, scan, case.sent)


def test_the_first_scan_time_also_holds_when_hermes_had_seen_control_down_or_off():
    for state, said in (("ok", [f"factory silent since {hermes.stamp(START)}"]), ("disabled", ["remote disabled"])):
        for restart in (True, False):
            case = Case()
            case.beat()
            h = case.hermes()
            h.tick()
            case.now += 16 * MINUTE
            if state != "ok":
                case.beat(state=state, scan=None)
            h.tick()
            assert case.sent == said, (state, restart, case.sent)
            case.now += 20 * MINUTE  # Hermes is away, and control comes up or is switched on
            case.beat(scan=None)
            h = case.hermes() if restart else h
            h.tick()
            assert case.sent == said + ["factory back"] * (state == "ok"), (state, restart, case.sent)


def test_a_control_that_was_switched_on_and_then_went_down_gets_its_first_scan_time_again():
    # The time given when it was switched on is over by then, and no scan was seen since.
    case = Case()
    h = case.hermes()
    case.now += MINUTE
    case.beat(state="disabled", scan=None)
    h.tick()
    case.now += MINUTE
    case.beat(scan=None)
    h.tick()
    case.now += 16 * MINUTE
    h.tick()
    case.now += MINUTE
    case.beat(scan=None)
    h.tick()
    assert case.sent == ["remote disabled", f"factory silent since {hermes.stamp(START + 2 * MINUTE)}",
                         "factory back"], case.sent


def test_a_hermes_that_polls_later_than_silent_minutes_still_says_not_scanning():
    case = Case()
    h = case.hermes(silent_minutes=1)
    for _ in range(4):
        case.beat(scan=None)
        h.tick()
        case.now += 61
    assert len(case.sent) == 1 and case.sent[0].startswith("factory not scanning since "), case.sent


def test_a_clock_set_back_in_an_outage_is_not_a_recovery():
    for restart in (False, True):
        case = Case()
        case.beat()
        h = case.hermes()
        h.tick()
        silent = f"factory silent since {hermes.stamp(START)}"
        for step in (20, -10, 6, -30, 3, 60):  # control is down all the time: its heartbeat stays the same
            case.now += step * MINUTE
            h = case.hermes() if restart else h
            h.tick()
            assert case.sent == [silent], (restart, step, case.sent)
        case.now = START + 5 * MINUTE  # a new heartbeat is a recovery, also by a clock that was set back
        case.beat()
        h.tick()
        assert case.sent == [silent, "factory back"], (restart, case.sent)
        case.now += 16 * MINUTE
        h.tick()
        assert case.sent[2:] == [f"factory silent since {hermes.stamp(START + 5 * MINUTE)}"], (restart, case.sent)


def test_a_clock_set_back_is_not_a_scan():
    # The same for a control that beats and does not scan: only a scan ends that.
    for scan in ({"at": hermes.stamp(START), "ok": True, "errors": {}}, None):
        for restart in (False, True):
            case = Case()
            h = case.hermes()
            for step in (0, 5, 5, 6, -10, 6, -30, 3, 14, 14):
                case.now += step * MINUTE
                case.beat(scan=scan)
                h = case.hermes() if restart else h
                h.tick()
            assert case.sent == [f"factory not scanning since {hermes.stamp(START)}"], (scan, restart, case.sent)
            case.beat()
            h.tick()
            assert case.sent[1:] == ["factory back"], (scan, restart, case.sent)


def test_a_scan_time_far_in_the_future_does_not_count_as_fresh():
    case = Case()
    h = case.hermes()
    case.beat(scan_ago=-20 * MINUTE)
    h.tick()
    assert case.sent == [f"factory not scanning since {hermes.stamp(START + 20 * MINUTE)}"]
    case.beat()
    h.tick()
    assert case.sent[1:] == ["factory back"]


def test_a_clock_that_was_wrong_for_a_while_leaves_no_scan_alert_behind():
    case = Case()
    h = case.hermes()
    case.now += 86400
    case.beat(state="disabled")
    h.tick()
    case.now -= 86400
    for _ in range(3):
        case.beat()
        h.tick()
    assert case.sent == ["remote disabled"], case.sent


def test_a_fresh_heartbeat_with_a_stale_scan_says_not_scanning_once():
    case = Case()
    h = case.hermes()
    case.beat(scan_ago=16 * MINUTE)
    h.tick()
    case.now += MINUTE
    case.beat(scan_ago=17 * MINUTE)
    h.tick()
    assert case.sent == [f"factory not scanning since {hermes.stamp(START - 16 * MINUTE)}"]
    case.beat()
    h.tick()
    h.tick()
    assert case.sent[1:] == ["factory back"]


def test_each_change_of_state_away_from_ok_is_one_message():
    case = Case()
    h = case.hermes()
    for state in ("ok", "config-invalid", "config-invalid", "disabled", "runner-local", "flooded", "flooded", "ok",
                  "ok", "flooded"):
        case.beat(state=state)
        h.tick()
    assert case.sent == ["remote config invalid", "remote disabled", "remote refuses: local runner",
                         "remote inbox flooded", "remote inbox flooded"]


def test_a_heartbeat_that_is_missing_or_bad_goes_silent_rather_than_unnoticed():
    good = {"v": 1, "at": hermes.stamp(START + 16 * MINUTE), "state": "ok", "acked_through": 0,
            "scan": {"at": hermes.stamp(START + 16 * MINUTE), "ok": True, "errors": {}}}
    bad = [None, "", "{", "[]", {}, {**good, "v": 2}, {**good, "at": None}, {**good, "at": "now"},
           {**good, "at": "9999-12-31T23:59:59Z"}, {**good, "state": "fine"}, {**good, "state": []},
           {**good, "acked_through": -1}, {**good, "acked_through": True}, {**good, "acked_through": "0"},
           {**good, "v": True}, {**good, "v": 1.0}, {**good, "acked_through": 0.0},
           {**good, "at": good["at"].lower()}, {**good, "at": good["at"].replace("2027-01", "2027-1")},
           {**good, "at": good["at"].translate({ord("0") + n: 0xFF10 + n for n in range(10)})}]  # full-width digits
    for value in [good, *bad]:
        case = Case()
        h = case.hermes()
        if value is not None:
            case.write(case.remote_out / "heartbeat.json", value)
        if value is not good and "9999" not in str(value):
            h.tick()
            assert case.sent == [], (value, "control gets silent_minutes to start")
        case.now += 16 * MINUTE
        h.tick()
        said = [t for t in case.sent if t.startswith("factory silent since ")]
        assert len(said) == (value is not good) and case.sent == said, (value, case.sent)


def test_no_scan_yet_counts_from_the_start_of_hermes():
    for scan in (None, {}, {"at": None, "ok": False, "errors": {}}, {"at": 5}, "never"):
        case = Case()
        h = case.hermes()
        case.beat(state="flooded", scan=scan)
        h.tick()
        assert case.sent == ["remote inbox flooded"], (scan, case.sent)
        for minute in range(1, 17):
            assert case.sent[1:] == [], (scan, minute, case.sent)
            case.now += MINUTE
            case.beat(state="flooded", scan=scan)
            h.tick()
        assert case.sent[1:] == [f"factory not scanning since {hermes.stamp(START)}"], (scan, case.sent)


def test_a_liveness_message_that_was_not_sent_is_tried_again():
    case = Case()
    h = case.hermes()
    case.beat(ago=16 * MINUTE, scan_ago=16 * MINUTE, state="flooded")
    case.fail_on = "factory silent"
    h.tick()
    case.fail_on = "flooded"
    h.tick()
    case.fail_on = None
    h.tick()
    h.tick()
    assert case.sent == [f"factory silent since {hermes.stamp(START - 16 * MINUTE)}", "remote inbox flooded"]


def test_silent_minutes_can_be_set():
    case = Case()
    h = case.hermes(silent_minutes=2)
    case.beat(ago=3 * MINUTE)
    h.tick()
    assert case.sent == [f"factory silent since {hermes.stamp(START - 3 * MINUTE)}"]
    # nan and inf would switch the liveness messages off without a word, and so would a very large number.
    for bad in (0, -1, 1441, 1.5, 15.0, float("nan"), float("inf"), True, "15", None):
        assert "silent_minutes" in str(raises(ValueError, lambda: Case().hermes(silent_minutes=bad))), bad
    for good in (1, 1440):
        Case().hermes(silent_minutes=good)


def test_a_failed_send_is_logged_without_its_text():
    # A Telegram URL holds the bot token, and an error from the send function may quote the URL.
    case = Case()
    case.beat()
    case.outbox(1, "m1")
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import hermes\n"
            "def send(text): raise OSError('https://api.telegram.example/botSECRET/sendMessage')\n"
            f"hermes.Hermes(sys.argv[2], sys.argv[3], send, clock=lambda: {START}).tick()\n")
    r = subprocess.run([sys.executable, "-c", code, str(ROOT / "deploy"), str(case.remote_in), str(case.remote_out)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "OSError" in r.stderr and "SECRET" not in r.stdout + r.stderr, r.stderr


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
    finally:
        for case in Case.every:
            case.stop()  # Windows: a folder with an open file in it stays
        shutil.rmtree(TMP, ignore_errors=True)
    print("all passed")
