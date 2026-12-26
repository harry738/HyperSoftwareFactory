"""Hermes, the Telegram relay (RM-067): the file side. Design: reference/design/rm017-remote-ops.md.

Usage, from the Telegram side (slice 7b, not built yet; until then running this file exits 1):

  h = Hermes("/run/remote-in", "/run/remote-out", send)
  h.receive(...)   write one operator message into remote-in/in/<seq>.json for control
  h.dropped += 1   count an update the Telegram side does not pass on
  h.tick()         every poll: rewrite remote-in/hermes.json, prune what control has read, then send what is new in
                   remote-out: control's messages in order, and whether control has gone silent or stopped scanning.
                   True when more messages wait: then the next poll must not wait for Telegram

send(text) returns once Telegram has the message and raises OSError when it should be tried again on the next tick. A
message that Telegram refuses for good must not raise, or it holds back every message after it.

A dumb pipe: it does not parse commands, and control checks everything it writes. Standard library only, one instance
(a second one on the same remote-in is refused), one thread. It writes only remote-in and reads only remote-out. Every
file is written under a dot name and renamed into place, and only <seq>.json and the two fixed names are read, so a
half-written file is never seen. remote-in also holds two dot files of its own, which control ignores: the lock, and
what the operator was last told.

control must number its messages from above hermes.json's sent_through, also after `init` and `reset-state`, as Hermes
numbers from above acked_through: a message at or below sent_through counts as sent, here and when control prunes.
"""

import calendar
import json
import os
import re
import sys
import time
from pathlib import Path

SILENT_MINUTES = 15  # the design's default for alerts.silent_minutes, which nothing passes to Hermes yet
SEND_MAX = 20  # messages a tick: the operator's next command is not read until the tick ends
TEXT_MAX = 4096  # Telegram's own limit; as UTF-8 it leaves room in the envelope's 32 KiB
INBOX_MAX = 32 * 1024  # bytes; control refuses a larger envelope
OUT_TEXT_MAX = 3500
READ_MAX = 1 << 20  # bytes; far above any file control writes
SEQ = re.compile(r"[1-9][0-9]{0,14}\.json")
STRAY = re.compile(rf"(?!{SEQ.pattern}$)[0-9]+\.json")  # 0.json, 007.json or too many digits: control writes none
TIME = "%Y-%m-%dT%H:%M:%SZ"
KINDS = ("alert", "reply", "notice")
STATES = {"ok": None, "disabled": "remote disabled", "config-invalid": "remote config invalid",
          "runner-local": "remote refuses: local runner", "flooded": "remote inbox flooded"}
OFF = ("disabled", "config-invalid")  # control acts on nothing, so no scan is due
TROUBLES = (None, "silent", "not scanning")
BAD = (KeyError, TypeError, ValueError, RecursionError)  # what reading a file of the wrong shape raises


def stamp(seconds):
    return time.strftime(TIME, time.gmtime(seconds))


def when(text):
    """The time in text. ValueError unless it is written exactly as stamp() writes it, so two of them sort as text."""
    parsed = time.strptime(text, TIME)  # also takes other digits, short fields and lower case
    if time.strftime(TIME, parsed) != text:
        raise ValueError("not a time such as 2026-12-06T02:10:00Z")
    return calendar.timegm(parsed)


def whole(value):
    """Whether value is a whole number from 0 as these files have it: true and 1.0 equal 1 in Python, but not here.
    At most 15 digits, as in a file name: no counter gets there, and one lifted that far could not come back."""
    return type(value) is int and 0 <= value < 10 ** 15


def listing(folder, pattern):
    """The names in folder that match pattern; none when control has not made the folder yet."""
    try:
        return [name for name in os.listdir(folder) if pattern.fullmatch(name)]
    except FileNotFoundError:
        return []


def seqs(folder):
    """The sequence numbers of the files in folder, in order."""
    return sorted(int(name[:-5]) for name in listing(folder, SEQ))


def patiently(act):
    """What act() returns, tried again for under two seconds while it fails: on Windows a reader or a virus scanner may
    hold a file for a moment."""
    for wait in (0.01, 0.1, 0.5, 1):
        try:
            return act()
        except FileNotFoundError:
            raise
        except OSError:
            time.sleep(wait)
    return act()


def read_json(path):
    with open(path, "rb") as f:
        return json.loads(f.read(READ_MAX).decode("utf-8"))


def write_json(path, value, most=READ_MAX):
    """ValueError, and nothing is written, when value is no UTF-8 JSON or is over `most` bytes."""
    data = json.dumps(value, ensure_ascii=False).encode("utf-8")
    if len(data) > most:
        raise ValueError(f"{path.name}: over {most} bytes")
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    patiently(lambda: os.replace(tmp, path))


def hold(path):
    """Lock the file at path until this process ends, or raise when another process has it."""
    f = open(path, "a")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        f.close()
        raise BlockingIOError(f"no lock on {path}: another Hermes is running ({type(e).__name__})") from None
    return f


class Hermes:
    def __init__(self, remote_in, remote_out, send, clock=time.time, silent_minutes=SILENT_MINUTES):
        if type(silent_minutes) is not int or not 1 <= silent_minutes <= 1440:  # nan or inf would never be silent
            raise ValueError("silent_minutes: give it as a whole number of minutes from 1 to 1440")
        self.inbox, self.state_file = Path(remote_in) / "in", Path(remote_in) / "hermes.json"
        self.outbox, self.beat_file = Path(remote_out) / "out", Path(remote_out) / "heartbeat.json"
        self.told_file = Path(remote_in) / ".told.json"
        self.send, self.clock, self.silent = send, clock, silent_minutes * 60
        self.inbox.mkdir(exist_ok=True)  # no parents: a remote-in that is not mounted stops Hermes here
        self.lock = hold(Path(remote_in) / ".hermes.lock")
        try:
            saved = dict(read_json(self.state_file))
        except (FileNotFoundError, *BAD):  # a first start or a damaged file: in/ and control still give inbox_next
            saved = {}
        self.inbox_next, self.sent_through, self.last_update_id, self.dropped = (
            saved[key] if whole(saved.get(key)) else 0
            for key in ("inbox_next", "sent_through", "last_update_id", "dropped"))
        self.inbox_next = max([self.inbox_next, 1, *(seq + 1 for seq in seqs(self.inbox))])
        self.acked = 0
        # ponytail: in memory only, so a restart names a stray file that is still there once more.
        self.told_strays = set()
        self.recall()
        self.observe()
        self.remember()

    def recall(self):
        """Take back what a Hermes before this one had seen and said. Without it a restart in an outage would repeat
        "silent" and never say "back", and one that comes too often would never see control as late."""
        # Until control's first heartbeat and scan, their age counts from the first start.
        self.beat_at = self.scan_at = stamp(self.clock())
        self.scan_from = stamp(0)
        self.told_trouble, self.told_state = None, "ok"
        try:
            told = read_json(self.told_file)
            times = [told[key] for key in ("beat_at", "scan_at", "scan_from")]
            if all(when(at) is not None for at in times) and told["trouble"] in TROUBLES and told["state"] in STATES:
                self.beat_at, self.scan_at, self.scan_from = times
                self.told_trouble, self.told_state = told["trouble"], told["state"]
        except (FileNotFoundError, *BAD):
            pass
        self.control_state = self.told_state

    def remember(self):
        # Not in hermes.json: the design fixes its fields, and control reads it.
        write_json(self.told_file, {"v": 1, "beat_at": self.beat_at, "scan_at": self.scan_at,
                                    "scan_from": self.scan_from, "trouble": self.told_trouble,
                                    "state": self.told_state})

    def receive(self, update_id, sender, chat, chat_type, message_id, text, date):
        """Write one message as an inbox envelope. False, and counted as dropped, when control could not take it.

        date is the message's own time from Telegram: control refuses an old envelope as expired, so a backlog from
        while Hermes was down cannot run as if it were sent now."""
        kept = (all(type(n) is int for n in (update_id, sender, chat, message_id, date))
                and type(chat_type) is type(text) is str and len(text) <= TEXT_MAX)
        if kept:
            at = stamp(max(0, min(date, self.clock())))
            try:
                write_json(self.inbox / f"{self.inbox_next}.json", {
                    "v": 1, "seq": self.inbox_next, "at": at, "source": "telegram", "update_id": update_id,
                    "from": sender, "chat": chat, "chat_type": chat_type, "message_id": message_id, "text": text},
                    INBOX_MAX)
                self.inbox_next += 1
            except ValueError:  # too large, or a lone surrogate, which JSON can carry and UTF-8 cannot
                kept = False
        self.dropped += not kept
        if whole(update_id):
            self.last_update_id = update_id
        self.save()
        return kept

    def tick(self):
        """One poll. True when more messages wait than one tick sends. Raises OSError when remote-in cannot be written,
        before anything is sent: sent_through could not be kept, and each restart would send the same messages again."""
        self.observe()
        self.save()
        self.remember()
        for seq in seqs(self.inbox):
            if seq <= self.acked:
                try:
                    (self.inbox / f"{seq}.json").unlink(missing_ok=True)
                except OSError:  # Windows: a reader still has it open. Only housekeeping, so the next tick does it
                    pass
        try:
            self.report()
            return self.send_outbox()
        except OSError as e:
            # Only the kind of error: its text may quote the Telegram URL, which holds the bot token.
            print(f"hermes: {type(e).__name__} while sending; trying again on the next tick", file=sys.stderr,
                  flush=True)
            return False

    def save(self):
        write_json(self.state_file, {"v": 1, "at": stamp(self.clock()), "inbox_next": self.inbox_next,
                                     "sent_through": self.sent_through, "last_update_id": self.last_update_id,
                                     "dropped": self.dropped})

    def observe(self):
        """Take control's heartbeat. A missing or bad one changes nothing, so the last good one ages into "silent"."""
        try:
            beat = read_json(self.beat_file)
            at, state, acked, scan = beat["at"], beat["state"], beat["acked_through"], beat.get("scan")
            when(at)
            if not whole(beat["v"]) or beat["v"] != 1 or state not in STATES or not whole(acked):
                return
        except (OSError, *BAD):
            return
        self.beat_at, self.control_state, self.acked = at, state, acked
        self.inbox_next = max(self.inbox_next, acked + 1)  # control refuses a seq it has already passed
        try:
            when(scan["at"])
            self.scan_at = scan["at"]
        except BAD:  # no scan yet
            pass

    def report(self):
        """Tell the operator once when control goes silent, stops scanning or is back, and once per bad state."""
        now = self.clock()
        # abs: a time far in the future must not count as fresh until then
        silent = abs(now - when(self.beat_at)) > self.silent
        if silent or self.control_state in OFF or self.scan_from > stamp(now):  # the last: the clock was set back
            self.scan_from = stamp(now)  # a control that is up and on again gets silent_minutes for its first scan
        scanned = max(self.scan_at, self.scan_from)
        # Against the heartbeat, not the clock: a control that stops is silent, and its last scan is always the older.
        late = abs(when(self.beat_at) - when(scanned)) > self.silent
        trouble = "silent" if silent else "not scanning" if late else None
        if trouble != self.told_trouble:
            self.send(f"factory {trouble} since {self.beat_at if silent else scanned}" if trouble else "factory back")
            # ponytail: a stop between these lines says it once more after the restart, which beats not saying it.
            self.told_trouble = trouble
            self.remember()
        if self.control_state != self.told_state:
            if STATES[self.control_state]:
                self.send(STATES[self.control_state])
            self.told_state = self.control_state
            self.remember()

    def send_outbox(self):
        """Send what waits in remote-out/out, at most SEND_MAX messages. True when that leaves some."""
        # Listed twice: a listing made while control renames files in may show a message and miss an earlier one, but
        # every message up to the newest one seen was there before the second listing began.
        newest = max(seqs(self.outbox), default=0)
        waiting = [(f"{seq}.json", seq) for seq in seqs(self.outbox) if self.sent_through < seq <= newest]
        strays = set(listing(self.outbox, STRAY))
        self.told_strays &= strays
        waiting += [(name, None) for name in sorted(strays - self.told_strays)]
        for name, seq in waiting[:SEND_MAX]:
            if seq is None:
                self.send(f"outbox file {name} is malformed and was not sent")
                self.told_strays.add(name)
                continue
            try:
                text = self.outbox_text(seq)
            except FileNotFoundError:  # control pruned it over its cap, and says how many it dropped
                continue
            self.send(text)
            # ponytail: a stop between these lines sends this one message twice, which beats losing an alert.
            self.sent_through = seq
            self.save()
        return len(waiting) > SEND_MAX

    def outbox_text(self, seq):
        """A message's text, or a line saying it is malformed: an alert is never skipped unnoticed, and one that cannot
        be read does not hold back the ones after it."""
        try:
            m = patiently(lambda: read_json(self.outbox / f"{seq}.json"))
            text = m["text"]
            str.encode(text)  # refuses what is not text, and a lone surrogate, which send could not encode either
            if (whole(m["v"]) and m["v"] == 1 and whole(m["seq"]) and m["seq"] == seq and m["kind"] in KINDS
                    and text.strip() and len(text) <= OUT_TEXT_MAX):
                return text
        except FileNotFoundError:
            raise
        except (OSError, *BAD):
            pass
        return f"outbox message {seq} is malformed and was not sent"


if __name__ == "__main__":
    sys.exit("hermes.py: only the file side is built; the Telegram side is slice 7b of RM-067")
