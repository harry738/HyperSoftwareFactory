"""Hermes, the Telegram relay (RM-067). Design: reference/design/rm017-remote-ops.md.

Usage, as the only process of its container (slice 6b of the design; until that exists nothing starts it):

  python hermes.py   relay between Telegram and the drop folders /run/remote-in and /run/remote-out until it is killed

  TELEGRAM_BOT_TOKEN   the bot's token, the only secret here. It is in no file and no log line that Hermes writes, so a
                       message that holds its secret part is dropped, however that is broken up
  HERMES_USER_ID       the operator's numeric Telegram id
  HERMES_CHAT_ID       the id of the operator's private chat with the bot, which Telegram makes the same number
  HTTPS_PROXY          the way out, the egress proxy

Each round is one getUpdates and one tick. A text message of that user in that chat goes to control as it is; every
other update is dropped and counted. control's messages go out as plain text, in order. A call that failed is tried
again after 2 seconds, then after ever longer up to a minute, or after the time that Telegram asks for. The two calls
wait each on its own, so an operator's /pause does not wait for a chat that is over its limit. The time in hermes.json
is that of the last poll that Telegram answered, so a Hermes that Telegram refuses looks as absent there as it is. A log
that cannot be written stops nothing.

The class Hermes is the file side, over a function send(text) that returns once Telegram has the message. It raises
Refused when Telegram will not take the message. That one is then named to the operator and passed over, unless Telegram
refuses those words too: then it is the chat that is refused, and the messages wait for it. After any other OSError the
message is tried again on a later tick.

A dumb pipe: it does not parse commands, and control checks everything it writes. Standard library only, one instance
(a second one on the same remote-in is refused), one thread. It writes only remote-in and reads only remote-out. Every
file is written under a dot name and renamed into place, and only <seq>.json and the two fixed names are read, so a
half-written file is never seen. remote-in also holds two dot files of its own, which control ignores: the lock, and
what the operator was last told.

control must number its messages from above hermes.json's sent_through and above those still in out/, also after `init`
and `reset-state`, as Hermes numbers from above acked_through: a message at or below sent_through counts as sent, here
and when control prunes. Hermes cannot see that this rule is broken: such a message is never sent, and nothing says so.
"""

import calendar
import http.client
import io
import json
import math
import os
import re
import stat
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.telegram.org"  # the one place the token goes to, so it is no setting
SETTINGS = {"TELEGRAM_BOT_TOKEN": r"[0-9]+:[A-Za-z0-9_-]+", "HERMES_USER_ID": r"[1-9][0-9]{0,15}",
            "HERMES_CHAT_ID": r"[1-9][0-9]{0,15}"}  # a group's id is negative
POLL = 50  # seconds that Telegram holds a getUpdates while it has nothing to tell
REPLY_POLL, REPLY_WAIT = 2, 90  # the same for so long after a command: its reply would wait behind a long poll
MARGIN = 10  # seconds on top of that until a call is given up, however much of its answer has come in
BATCH = 20  # updates an answer; fewer after a failure, as strangers can make a batch that is too much for that time
SMALLER = 600  # seconds until a size that failed is tried again: each such try can cost a minute without commands
ANSWER_MAX = 16 << 20  # bytes; far above BATCH of the largest messages, or a stranger could stop the polls with them
HOLD_MAX, RETRY_AFTER_MAX = 60, 3600  # seconds: after failures in a row, and when Telegram itself asks for a time
REFUSED = (400, 403, 413)  # HTTP statuses that say no to this text or this chat, not to every call
HINTS = {400: "it refuses the text or the chat", 401: "it refuses the bot token",
         403: "the operator has blocked the bot or never started it", 404: "it refuses the bot token",
         409: "the bot has a webhook, or another program polls it", 429: "too many calls"}

SILENT_MINUTES = 15  # the design's default for alerts.silent_minutes, which nothing passes to Hermes yet
SEND_MAX = 20  # messages a tick: the operator's next command is not read until the tick ends
TEXT_MAX = 4096  # Telegram's own limit; as UTF-8 it leaves room in the envelope's 32 KiB
INBOX_MAX = 32 * 1024  # bytes; control refuses a larger envelope
OUT_TEXT_MAX = 3500
READ_MAX = 1 << 20  # bytes; far above any file control writes
ACKED_MAX = 10 ** 14  # below the 15 digits of a file name, so that inbox_next can always count on from there
REPEAT = 10_000  # how far below the last update_id one is a repeat; Telegram keeps an update for at most a day
BAD_MAX = 1000  # names of bad outbox files kept for after a restart; control keeps no more messages than that
SEQ = re.compile(r"[1-9][0-9]{0,14}\.json")
STRAY = re.compile(rf"(?!{SEQ.pattern}$)[0-9]+\.json")  # 0.json, 007.json or too many digits: control writes none
TIME = "%Y-%m-%dT%H:%M:%SZ"
KINDS = ("alert", "reply", "notice")
STATES = {"ok": None, "disabled": "remote disabled", "config-invalid": "remote config invalid",
          "runner-local": "remote refuses: local runner", "flooded": "remote inbox flooded"}
OFF = ("disabled", "config-invalid")  # control acts on nothing, so no scan is due
TROUBLES = (None, "silent", "not scanning")
BAD = (KeyError, TypeError, ValueError, RecursionError)  # what reading a file of the wrong shape raises


class TelegramError(OSError):
    """A call that failed. Its text is Hermes's own and safe to log: never the URL, which holds the bot token, and
    nothing that was received."""


class Refused(TelegramError):
    """Telegram has the message and will not take it."""


def log(text):
    try:
        print(f"hermes: {text}", file=sys.stderr, flush=True)
    except OSError:  # a full disk, or the log's reader is gone. The operator's /pause and the alerts still have to pass
        pass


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
    """OSError when path is no regular file: to open a pipe waits for a writer, for ever if none comes, and a link may
    lead out of the drop folder. What is checked is what was opened, as in the engine's own reader."""
    flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if not flags and path.is_symlink():  # Windows has neither; the container is Linux
        raise OSError(f"{path.name}: a link")
    with open(path, "rb", opener=lambda name, mode: os.open(name, mode | flags)) as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(f"{path.name}: not a regular file")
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
            os.lseek(f.fileno(), 0, os.SEEK_SET)  # it locks the byte at the position, which was the end of the file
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
        try:
            when(saved["at"])
            self.at = saved["at"]
        except BAD:  # Telegram has never answered yet
            self.at = stamp(0)
        self.acked = 0
        self.recall()
        self.observe()
        self.remember()

    def recall(self):
        """Take back what a Hermes before this one had seen and said. Without it a restart in an outage would repeat
        "silent" and never say "back", and one that comes too often would never see control as late."""
        # Until control's first heartbeat and scan, their age counts from the first start.
        self.beat_at = self.scan_at = stamp(self.clock())
        self.scan_from = stamp(0)
        # told_at: control's beat_at or scan_at when the trouble was told. bad: the outbox files named as malformed.
        self.told_trouble, self.told_at, self.told_state, self.told_bad = None, stamp(0), "ok", set()
        try:
            told = read_json(self.told_file)
            times, bad = [told[key] for key in ("beat_at", "scan_at", "scan_from", "told_at")], set(told["bad"])
            if all(type(name) is str and re.fullmatch(r"[0-9]+\.json", name) for name in bad) and all(
                    when(at) is not None for at in times) and told["trouble"] in TROUBLES and told["state"] in STATES:
                self.beat_at, self.scan_at, self.scan_from, self.told_at = times
                self.told_trouble, self.told_state, self.told_bad = told["trouble"], told["state"], bad
        except (FileNotFoundError, *BAD):
            pass
        self.control_state = self.told_state

    def remember(self):
        # Not in hermes.json: the design fixes its fields, and control reads it.
        write_json(self.told_file, {"v": 1, "beat_at": self.beat_at, "scan_at": self.scan_at,
                                    "scan_from": self.scan_from, "trouble": self.told_trouble,
                                    "told_at": self.told_at, "state": self.told_state,
                                    "bad": sorted(self.told_bad)[:BAD_MAX]})

    def receive(self, update_id, sender, chat, chat_type, message_id, text, date):
        """Write one message as an inbox envelope. False when none was written: control could not take it, and it is
        counted as dropped, or it is an update that Telegram delivers again.

        date is the message's own time from Telegram: control refuses an old envelope as expired, so a backlog from
        while Hermes was down cannot run as if it were sent now."""
        # Not every lower number: after a week without updates Telegram goes on from a random one, and the operator's
        # commands would be skipped from then on.
        if whole(update_id) and 0 <= self.last_update_id - update_id < REPEAT:
            return False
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

    def drop(self, update_id):
        """Count an update that is not passed on, once also when Telegram delivers it again."""
        self.receive(update_id, None, None, None, None, None, None)

    def tick(self, polled=True, sending=True):
        """After every poll: rewrite hermes.json, prune what control has read, then send what is new. polled is whether
        Telegram answered that poll, sending whether messages may go out now. True when more of them wait than one tick
        sends: then the next poll must not wait for Telegram. Raises OSError when remote-in cannot be written, before
        anything is sent: sent_through could not be kept, and each restart would send the same messages again."""
        if polled:
            self.at = stamp(self.clock())
        self.observe()
        self.save()
        self.remember()
        for seq in seqs(self.inbox):
            if seq <= self.acked:
                try:
                    (self.inbox / f"{seq}.json").unlink(missing_ok=True)
                except OSError:  # Windows: a reader still has it open. Only housekeeping, so the next tick does it
                    pass
        if not sending:
            return False
        try:
            self.report()
            return self.send_outbox()
        except OSError as e:
            # Only the kind of any other error: its text may quote the Telegram URL, which holds the bot token.
            log(f"{e if isinstance(e, TelegramError) else type(e).__name__}, while sending; trying again later")
            return False

    def save(self):
        write_json(self.state_file, {"v": 1, "at": self.at, "inbox_next": self.inbox_next,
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
            if acked >= max(ACKED_MAX, self.inbox_next):  # what Hermes wrote itself may be acked, however high
                return
        except (OSError, *BAD):
            return
        gap, last_scan = when(at) - when(self.beat_at) > self.silent, self.scan_at
        was_idle = self.told_trouble == "silent" or self.control_state in OFF
        self.beat_at, self.control_state, self.acked = at, state, acked
        self.inbox_next = max(self.inbox_next, acked + 1)  # control refuses a seq it has already passed
        try:
            when(scan["at"])
            self.scan_at = scan["at"]
        except BAD:  # no scan yet
            pass
        # A control that is up and on again gets silent_minutes for its first scan. After a gap in the heartbeats it may
        # have just come up, also when it was Hermes that was away. That counts only once per scan or outage, or a
        # Hermes that always polls this late would never tell. scan_from > at: the clock was set back.
        if (state in OFF or self.scan_from > at
                or gap and self.scan_at <= last_scan and (was_idle or self.scan_from <= last_scan)):
            self.scan_from = at

    def report(self):
        """Tell the operator once when control goes silent, stops scanning or is back, and once per bad state."""
        # abs: a time far in the future must not count as fresh until then. Once told, only a new heartbeat ends it: a
        # clock that is set back makes the old one look fresh again.
        silent = (abs(self.clock() - when(self.beat_at)) > self.silent
                  or (self.told_trouble, self.told_at) == ("silent", self.beat_at))
        scanned = max(self.scan_at, self.scan_from)
        # Against the heartbeat, not the clock: a control that stops is silent, and its last scan is always the older.
        # Once told, only a new scan ends it, or that control is switched off.
        late = (abs(when(self.beat_at) - when(scanned)) > self.silent or self.control_state not in OFF
                and (self.told_trouble, self.told_at) == ("not scanning", self.scan_at))
        trouble = "silent" if silent else "not scanning" if late else None
        if trouble != self.told_trouble:
            self.send(f"factory {trouble} since {self.beat_at if silent else scanned}" if trouble else "factory back")
            # ponytail: a stop between these lines says it once more after the restart, which beats not saying it.
            self.told_trouble, self.told_at = trouble, self.beat_at if silent else self.scan_at
            self.remember()
        if self.control_state != self.told_state:
            if STATES[self.control_state]:
                self.send(STATES[self.control_state])
            self.told_state = self.control_state
            self.remember()

    def send_outbox(self):
        """Send what waits in remote-out/out, at most SEND_MAX messages. True when that leaves some."""
        # Listed twice: a listing made while control renames files in may show a message and miss an earlier one, but
        # every message up to the newest one seen was there before the second listing began. A bad file is not that
        # newest one: its number may be far above every message.
        newest = max((seq for seq in seqs(self.outbox) if f"{seq}.json" not in self.told_bad), default=0)
        there = {f"{seq}.json": seq for seq in seqs(self.outbox) if seq > self.sent_through}
        there.update(dict.fromkeys(sorted(listing(self.outbox, STRAY))))
        self.told_bad &= there.keys()
        waiting = [(name, seq) for name, seq in there.items()
                   if name not in self.told_bad and (seq is None or seq <= newest)]
        for name, seq in waiting[:SEND_MAX]:
            try:
                text = seq and self.outbox_text(seq)
            except FileNotFoundError:  # control pruned it over its cap, and says how many it dropped
                continue
            # ponytail: a stop between a send and what follows it sends that message twice, which beats losing an alert.
            if text:
                try:
                    self.send(text)
                except Refused as e:
                    log(e)
                    self.send(f"outbox message {seq} was refused by Telegram and was not sent")
                self.sent_through = seq
                self.save()
            else:
                # sent_through stays: moved to a number that is no message's, it would hide every later one below it.
                self.send(f"outbox {f'message {seq}' if seq else f'file {name}'} is malformed and was not sent")
                self.told_bad.add(name)
                self.remember()
        return len(waiting) > SEND_MAX

    def outbox_text(self, seq):
        """A message's text, or None when it is malformed, which send_outbox says: an alert is never skipped unnoticed,
        and one that cannot be read does not hold back the ones after it."""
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
        return None


class AsItCame(urllib.request.HTTPErrorProcessor):
    """Every answer as it is. Without this urllib follows a redirect, and the token would go along."""

    def http_response(self, request, response):
        return response

    https_response = http_response


class Until(io.RawIOBase):
    """What a socket receives until the moment `end`. A socket's own timeout starts again with every byte."""

    def __init__(self, raw, sock, end):
        self.raw, self.sock, self.end = raw, sock, end

    def readable(self):
        return True

    def readinto(self, buffer):
        left = self.end - time.monotonic()
        if left <= 0:
            raise TimeoutError
        self.sock.settimeout(left)
        return self.raw.readinto(buffer)

    def close(self):
        self.raw.close()
        super().close()


class InTime(urllib.request.HTTPSHandler, urllib.request.HTTPHandler):
    """Calls whose timeout is for the whole of it: the proxy's answer, the headers and the body."""

    def do_open(self, connection, request, **kw):
        end = time.monotonic() + request.timeout

        def answer(sock, *args, **kw):
            response = http.client.HTTPResponse(sock, *args, **kw)
            response.fp = io.BufferedReader(Until(response.fp.detach(), sock, end))
            return response

        def connect(*args, **kw):
            made = connection(*args, **kw)
            made.response_class = answer
            return made

        return super().do_open(connect, request, **kw)


class Telegram:
    def __init__(self, token, user, chat, clock=time.monotonic, sleep=time.sleep):
        self.user, self.chat, self.clock, self.sleep = user, chat, clock, sleep
        self.secret = token.split(":")[1]  # before it is the bot's id, which is public
        self.url = f"{API}/bot{token}"
        self.opener = urllib.request.build_opener(AsItCame, InTime)  # with the proxy of HTTPS_PROXY
        # The methods that do not work now: failures in a row, and when to try again. getUpdates has yet to answer.
        self.failed = {"getUpdates": (0, -math.inf)}
        self.confirm, self.more, self.reply_until = {}, True, -math.inf
        # What the next getUpdates asks for, the most that it may, and until when that most holds.
        self.limit, self.most, self.most_until = BATCH, BATCH, -math.inf

    def held(self, method):
        """Seconds until the method may be called again."""
        return max(0, self.failed[method][1] - self.clock()) if method in self.failed else 0

    def call(self, method, params, timeout=0, fits=lambda result: True):
        """The method's result, if it fits. TelegramError when there is none, and held() then says for how long."""
        status = answer = trouble = None
        try:
            request = urllib.request.Request(f"{self.url}/{method}", json.dumps(params).encode(),
                                             {"Content-Type": "application/json"})
            with self.opener.open(request, timeout=timeout + MARGIN) as response:
                status = response.status
                answer = json.loads(response.read(ANSWER_MAX))
        except (OSError, http.client.HTTPException, ValueError, RecursionError) as e:
            trouble = type(e.reason if isinstance(e, urllib.error.URLError) else e).__name__
        answer = answer if type(answer) is dict else {}
        if status == 200 and answer.get("ok") is True and fits(answer.get("result")):
            if self.failed.pop(method, None):
                log(f"{method} works")
            return answer.get("result")
        failures = self.failed.get(method, (0,))[0] + 1
        hold = min(2 ** min(failures, 10), HOLD_MAX)
        if type(answer.get("parameters")) is dict and whole(answer["parameters"].get("retry_after")):
            hold = max(hold, min(answer["parameters"]["retry_after"], RETRY_AFTER_MAX))
        self.failed[method] = failures, self.clock() + hold
        if status in (None, 200):
            raise TelegramError(f"{method}: {trouble or 'an answer that Hermes does not understand'}")
        raise (Refused if status in REFUSED else TelegramError)(
            f"{method}: HTTP {status}{f', {HINTS[status]}' if status in HINTS else ''}")

    def send(self, text):
        # No parse_mode, so nothing in the text is markup. No preview: for one, Telegram fetches the links in the text.
        self.call("sendMessage", {"chat_id": self.chat, "text": text, "link_preview_options": {"is_disabled": True}})

    def updates(self, wait):
        """What Telegram has, held by it for up to `wait` seconds while that is nothing."""
        # An offset confirms what is below it, and Telegram forgets that. So only right after a batch: after a week
        # without updates the next one has a random update_id, and an old offset above it would confirm it unread.
        # A call that failed uses it up too. Then the batch comes in again, and receive() knows it for a repeat.
        confirm, self.confirm = self.confirm, {}
        limit = self.limit
        try:
            got = self.call(
                "getUpdates",
                {"timeout": wait, "limit": limit, "allowed_updates": ["message", "edited_message"], **confirm}, wait,
                lambda got: type(got) is list and all(type(u) is dict and whole(u.get("update_id")) for u in got))
        except TelegramError:
            # Perhaps for the size of the batch. So on from one update, twice as many after each answer, but not as many
            # as failed. When it was one already, its size is not why.
            self.limit = 1
            self.most, self.most_until = limit // 2 or BATCH, self.clock() + SMALLER
            raise
        if self.clock() >= self.most_until:
            self.most = BATCH
        self.limit = min(2 * limit, self.most)
        if got:
            self.confirm = {"offset": max(u["update_id"] for u in got) + 1}
        return got

    def operators(self, update):
        """The message in an update when it is the operator's own text in the private chat, else None."""
        try:
            m = update["message"]
            if ((m["chat"]["type"], m["chat"]["id"], m["from"]["id"]) == ("private", self.chat, self.user)
                    and type(m["text"]) is str and self.secret not in re.sub(r"[^A-Za-z0-9_-]", "", m["text"])):
                return m
        except (KeyError, TypeError):
            pass
        return None

    def round(self, h):
        """One poll and one tick."""
        wait = 0 if self.more else REPLY_POLL if self.clock() < self.reply_until else POLL
        if self.held("sendMessage"):
            wait = min(wait, math.ceil(self.held("sendMessage")))
        if self.held("getUpdates"):
            self.sleep(min(wait, self.held("getUpdates")))
        else:
            try:
                updates = self.updates(wait)
            except TelegramError as e:
                log(e)
                updates = []
            for update in updates:
                if m := self.operators(update):
                    if h.receive(update["update_id"], m["from"]["id"], m["chat"]["id"], m["chat"]["type"],
                                 m.get("message_id"), m["text"], m.get("date")):
                        self.reply_until = self.clock() + REPLY_WAIT
                else:
                    h.drop(update["update_id"])
        self.more = h.tick("getUpdates" not in self.failed, not self.held("sendMessage"))


def main(remote_in="/run/remote-in", remote_out="/run/remote-out"):
    given = {name: os.environ.get(name, "") for name in SETTINGS}
    bad = [name for name, form in SETTINGS.items() if not re.fullmatch(form, given[name])]
    if bad:  # their names only: what is in one of them may be the token
        sys.exit(f"hermes.py: missing or malformed: {', '.join(bad)}")
    telegram = Telegram(given["TELEGRAM_BOT_TOKEN"], int(given["HERMES_USER_ID"]), int(given["HERMES_CHAT_ID"]))
    h = Hermes(remote_in, remote_out, telegram.send)
    while True:
        telegram.round(h)


if __name__ == "__main__":
    main()
