"""Hermes, the Telegram relay (RM-067): the file side. Design: reference/design/rm017-remote-ops.md.

Usage, from the Telegram side (slice 7b, not built yet; until then running this file exits 1):

  h = Hermes("/run/remote-in", "/run/remote-out", send)
  h.receive(...)   write one operator message into remote-in/in/<seq>.json for control
  h.dropped += 1   count an update the Telegram side does not pass on
  h.tick()         every poll: rewrite remote-in/hermes.json, prune what control has read, then send what is new in
                   remote-out: control's messages in order, and whether control has gone silent or stopped scanning

send(text) returns once Telegram has the message and raises OSError when it should be tried again on the next tick. A
message that Telegram refuses for good must not raise, or it holds back every message after it.

A dumb pipe: it does not parse commands, and control checks everything it writes. Standard library only, one instance,
one thread. It writes only remote-in and reads only remote-out. Every file is written under a dot name and renamed into
place, and only <digits>.json and the two fixed names are read, so a half-written file is never seen.
"""

import calendar
import json
import os
import re
import sys
import time
from pathlib import Path

SILENT_MINUTES = 15  # the design's default for alerts.silent_minutes, which nothing passes to Hermes yet
TEXT_MAX = 4096  # Telegram's own limit; as UTF-8 it leaves room in the envelope's 32 KiB
OUT_TEXT_MAX = 3500
READ_MAX = 1 << 20  # bytes; far above any file control writes
SEQ = re.compile(r"[0-9]+\.json")
TIME = "%Y-%m-%dT%H:%M:%SZ"
KINDS = ("alert", "reply", "notice")
STATES = {"ok": None, "disabled": "remote disabled", "config-invalid": "remote config invalid",
          "runner-local": "remote refuses: local runner", "flooded": "remote inbox flooded"}
BAD = (KeyError, TypeError, ValueError, RecursionError)  # what reading a file of the wrong shape raises


def stamp(seconds):
    return time.strftime(TIME, time.gmtime(seconds))


def when(text):
    return calendar.timegm(time.strptime(text, TIME))


def whole(value):
    """Whether value is a whole number from 0. A bool is an int in Python, but not in these files."""
    return type(value) is int and value >= 0


def seqs(folder):
    """The sequence numbers of the files in folder, in order; none when control has not made the folder yet."""
    try:
        return sorted(int(name[:-5]) for name in os.listdir(folder) if SEQ.fullmatch(name))
    except FileNotFoundError:
        return []


def read_json(path):
    with open(path, "rb") as f:
        return json.loads(f.read(READ_MAX).decode("utf-8"))


def write_json(path, value):
    data = json.dumps(value, ensure_ascii=False).encode("utf-8")
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    for wait in (0.01, 0.1, 0.5, 1):
        try:
            return os.replace(tmp, path)
        except PermissionError:  # Windows: a reader or a virus scanner may hold the old file open for a moment
            time.sleep(wait)
    os.replace(tmp, path)


class Hermes:
    def __init__(self, remote_in, remote_out, send, clock=time.time, silent_minutes=SILENT_MINUTES):
        self.inbox, self.state_file = Path(remote_in) / "in", Path(remote_in) / "hermes.json"
        self.outbox, self.beat_file = Path(remote_out) / "out", Path(remote_out) / "heartbeat.json"
        self.send, self.clock, self.silent = send, clock, silent_minutes * 60
        self.inbox.mkdir(exist_ok=True)  # no parents: a remote-in that is not mounted stops Hermes here
        try:
            saved = dict(read_json(self.state_file))
        except (FileNotFoundError, *BAD):  # a first start or a damaged file: in/ and control still give inbox_next
            saved = {}
        self.inbox_next, self.sent_through, self.last_update_id, self.dropped = (
            saved[key] if whole(saved.get(key)) else 0
            for key in ("inbox_next", "sent_through", "last_update_id", "dropped"))
        self.inbox_next = max([self.inbox_next, 1, *(seq + 1 for seq in seqs(self.inbox))])
        # Until control's first heartbeat and scan, their age counts from this start.
        self.beat_at = self.scan_at = stamp(self.clock())
        self.control_state, self.acked = "ok", 0
        # ponytail: what the operator was told is in memory only, because hermes.json's fields are fixed. A restart
        # during an outage says it once more.
        self.told_trouble, self.told_state = None, "ok"
        self.observe()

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
                    "from": sender, "chat": chat, "chat_type": chat_type, "message_id": message_id, "text": text})
                self.inbox_next += 1
            except UnicodeEncodeError:  # a lone surrogate, which JSON can carry and UTF-8 cannot
                kept = False
        self.dropped += not kept
        if whole(update_id):
            self.last_update_id = update_id
        self.save()
        return kept

    def tick(self):
        """One poll. Raises OSError when remote-in cannot be written, before anything is sent: sent_through could not
        be kept, and each restart would send the same messages again."""
        self.observe()
        self.save()
        for seq in seqs(self.inbox):
            if seq <= self.acked:
                (self.inbox / f"{seq}.json").unlink(missing_ok=True)
        try:
            self.report()
            self.send_outbox()
        except OSError as e:
            # Only the kind of error: its text may quote the Telegram URL, which holds the bot token.
            print(f"hermes: {type(e).__name__} while sending; trying again on the next tick", file=sys.stderr,
                  flush=True)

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
            if beat["v"] != 1 or state not in STATES or not whole(acked):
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
        stale = [abs(now - when(at)) > self.silent for at in (self.beat_at, self.scan_at)]
        trouble = "silent" if stale[0] else "not scanning" if stale[1] else None
        if trouble != self.told_trouble:
            since = self.beat_at if stale[0] else self.scan_at
            self.send(f"factory {trouble} since {since}" if trouble else "factory back")
            self.told_trouble = trouble
        if self.control_state != self.told_state:
            if STATES[self.control_state]:
                self.send(STATES[self.control_state])
            self.told_state = self.control_state

    def send_outbox(self):
        # Listed twice: a listing made while control renames files in may show a message and miss an earlier one, but
        # every message up to the newest one seen was there before the second listing began.
        newest = max(seqs(self.outbox), default=0)
        for seq in seqs(self.outbox):
            if self.sent_through < seq <= newest:
                try:
                    text = self.outbox_text(seq)
                except FileNotFoundError:  # control pruned it over its cap, and says how many it dropped
                    continue
                self.send(text)
                # ponytail: a stop between these lines sends this one message twice, which beats losing an alert.
                self.sent_through = seq
                self.save()

    def outbox_text(self, seq):
        """A message's text, or a line saying it is malformed: an alert is never skipped unnoticed."""
        try:
            m = read_json(self.outbox / f"{seq}.json")
            text = m["text"]
            str.encode(text)  # refuses what is not text, and a lone surrogate, which send could not encode either
            if m["v"] == 1 and m["seq"] == seq and m["kind"] in KINDS and text.strip() and len(text) <= OUT_TEXT_MAX:
                return text
        except BAD:
            pass
        return f"outbox message {seq} is malformed and was not sent"


if __name__ == "__main__":
    sys.exit("hermes.py: only the file side is built; the Telegram side is slice 7b of RM-067")
