"""Remote operations, control's side: reference/design/rm017-remote-ops.md (RM-096, RM-067). It never talks to Telegram:
Hermes does, in a container of its own, and only small JSON files cross, through two one-way drop folders. A library: it
starts no process.

  inbox_seq(name)                     the number of an inbox file, or None for a name that is not one
  read_envelope(folder, name, through)  one inbox envelope, checked field by field, from a file that is not a link
  check_sender(envelope, config)      refuses an envelope that is not from the operator's private chat
  remote_config(central)              the central config.json's `remote` block, checked, with its defaults
  opted_out(project_config)           whether a project's config.json turns remote commands off for it
  parse(text, config, opted_out)      a message's text as a Command
  scan(home, state, now)              the watchdog: alerts from the files the engine writes, each once
  check_totp(state, key, code, now)   the one-time code of a loosen command: its window, replay and the lockout
  audit_append(path, key, state, row, now)  one row on the hash-chained, signed audit log, anchored in the state
  audit_refused(path, key, state, refusal, row, now)  a refusal's row, or only a count past 30 an hour if it is in SILENT
  audit_hour(path, key, state, now)   the summary rows of an hour that went past that limit, once it is over
  audit_verify(path, key, state_head, heartbeat_head)  what is wrong with the log, or None
  Service(home, remote_in, remote_out, actions)  one tick() after another: commands in, replies and alerts out
  main(argv, home, ..., actions)      `factory remote serve`, init, enroll, unlock, reset-state and audit verify

Everything in the inbox is untrusted: the process that writes it talks to Telegram. What is not exactly right raises
Refused, whose `reason` is a fixed name. A detail never repeats an argument, which could be a one-time code.
"""

import base64
import contextlib
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import signal
import struct
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, NamedTuple

import evidence  # the canonical hash and HMAC of a chained entry, factory/bin/evidence.py
import proc  # helpers shared by the factory scripts, factory/bin/proc.py

TIME = "%Y-%m-%dT%H:%M:%SZ"  # UTC, as every row the factory writes has it; as text, two of them sort by time


def _cut(text, limit):
    """`text`, or its start and a mark that it goes on: at most `limit` characters."""
    return text if len(text) <= limit else text[:limit - 4] + " ..."


class Refused(ValueError):
    """Something this module will not act on: a fixed `reason`, and a `detail` for the operator and the audit log, of
    200 characters at most, or `limit` for one that lists names."""

    def __init__(self, reason, detail, limit=200):
        self.reason, self.detail = reason, _cut(detail, limit)
        super().__init__(f"{reason}: {self.detail}")


# ---- The inbox -------------------------------------------------------------

INBOX_LIMIT = 32 * 1024  # bytes: 4096 characters are at most 16 KiB of UTF-8, and escapes and the other fields fit too
TEXT_LIMIT = 4096  # characters: Telegram's own limit for one message
ENVELOPE = {"v": int, "seq": int, "at": str, "source": str, "update_id": int, "from": int, "chat": int,
            "chat_type": str, "message_id": int, "text": str}


def inbox_seq(name):
    """The seq in an inbox file's name, or None for any other name: a temporary file (.41.json.tmp) is not one yet."""
    return int(name[:-5]) if re.fullmatch(r"[0-9]+\.json", name) else None


def _no_repeats(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("a key is given twice")
    return out


def _is_time(text):
    """Whether text is a UTC time as the factory writes them: 2026-12-06T02:10:00Z."""
    try:
        return datetime.strptime(text, TIME).strftime(TIME) == text
    except ValueError:
        return False


def read_envelope(folder, name, through):
    """The envelope in folder/name. `through` is the last seq already handled."""
    def bad(what):
        return Refused("malformed", f"inbox file {name[:40]!r}: {what}")
    seq = inbox_seq(name)
    if seq is None or name != f"{seq}.json":
        raise bad("not an inbox file name")
    if seq <= through:
        raise bad(f"its seq is not after {through}, the last one handled")
    data = proc.read_output(folder, name, INBOX_LIMIT)
    if data is None:
        raise bad(f"missing, over {INBOX_LIMIT} bytes, a link, or not a regular file")
    try:
        env = json.loads(data.decode("utf-8"), object_pairs_hook=_no_repeats)
    except (ValueError, RecursionError) as e:  # RecursionError: thousands of nested brackets fit in the limit
        raise bad(f"not one JSON object in UTF-8 ({type(e).__name__})") from None
    if not isinstance(env, dict) or set(env) != set(ENVELOPE):
        raise bad(f"its keys are not exactly {', '.join(ENVELOPE)}")
    for key, kind in ENVELOPE.items():
        if type(env[key]) is not kind:  # not isinstance: true is an int to Python
            raise bad(f"{key} is not {'a whole number' if kind is int else 'a string'}")
    if (env["v"], env["seq"], env["source"]) != (1, seq, "telegram"):
        raise bad("v is not 1, seq is not the file's number, or source is not telegram")
    if not _is_time(env["at"]):
        raise bad("at is not a UTC time such as 2026-12-06T02:10:00Z")
    if len(env["text"]) > TEXT_LIMIT:
        raise bad(f"text is over {TEXT_LIMIT} characters")
    try:
        env["text"].encode("utf-8")
    except UnicodeEncodeError:  # half of a surrogate pair, from a \ud800 escape: it could not be hashed or answered
        raise bad("text is not valid Unicode") from None
    return env


def check_sender(envelope, config):
    """Refuse an envelope that is not from the operator, in their private chat with the bot. The process that writes the
    envelope also writes these fields, so this catches a stranger and a wrong setting, not a compromised writer."""
    want = config["telegram"]
    if envelope["chat_type"] != "private":
        raise Refused("identity", "not a private chat")
    if want is None or (envelope["from"], envelope["chat"]) != (want["user_id"], want["chat_id"]):
        raise Refused("identity", "not from remote.telegram's user_id and chat_id")


# ---- Configuration ---------------------------------------------------------

# Each command: its class, its arguments in order, and how many of them it needs. "read" answers at once. "tighten"
# stops or slows work, so it needs a preview and /ok. "loosen" lets work go on, so its /ok also needs a one-time code.
COMMANDS = {
    "status": ("read", ("project",), 0),
    "jobs": ("read", ("project",), 1),
    "job": ("read", ("project", "job"), 2),
    "pause": ("tighten", ("project",), 1),
    "stop": ("tighten", ("project", "job"), 2),
    "resume": ("loosen", ("project",), 1),
    "retry": ("loosen", ("project", "job"), 2),
    "ok": (None, ("approval", "totp"), 1),  # these two only settle a command that is listed, so they are never listed
    "cancel": (None, ("approval",), 1),
}
LISTABLE = [name for name, (cls, _, _) in COMMANDS.items() if cls]
EVERY = "all"  # /pause all: every listed project, so no project may have this name
ALERTS = {"needs_human": True, "line": True, "red_base": True, "quota": True, "budget": True, "ready": True,
          "silent_minutes": 15, "quiet_minutes": 120}
KEYS = {"enabled", "telegram", "projects", "commands", "confirm_minutes", "alerts"}


def _object(block, keys, where):
    if not isinstance(block, dict):
        raise Refused("config", f"{where}: give it as an object")
    for key in block:
        if key not in keys:
            raise Refused("config", f"{where}.{key}: not a setting this engine knows")


def _names(value, where, ok, rule):
    if not (isinstance(value, list) and all(isinstance(v, str) and ok(v) for v in value) and len({*value}) == len(value)):
        raise Refused("config", f"{where}: give it as a list, each name once; {rule}")
    return list(value)


def _minutes(value, where, most):
    if type(value) is not int or not 1 <= value <= most:
        raise Refused("config", f"{where}: give it as a whole number of minutes from 1 to {most}")
    return value


def remote_config(central):
    """The `remote` block of the central config.json (a dict), with the defaults filled in. No block means off. A block
    that is wrong in any field is refused, on or off, and the refusal starts with the field's name."""
    block = central.get("remote", {})
    _object(block, KEYS, "remote")
    enabled = block.get("enabled", False)
    if type(enabled) is not bool:
        raise Refused("config", "remote.enabled: use true or false")
    for key in ("telegram", "projects", "commands"):
        if enabled and key not in block:  # no default: who may command what is the operator's to write down
            raise Refused("config", f"remote.{key}: not set; remote is on, so set it")
    telegram = block.get("telegram")
    if "telegram" in block:
        _object(telegram, {"user_id", "chat_id"}, "remote.telegram")
        for key in ("user_id", "chat_id"):  # a private chat's id is its user's; a group's is negative
            if type(telegram.get(key)) is not int or telegram[key] <= 0:
                raise Refused("config", f"remote.telegram.{key}: give it as a positive whole number")
    alerts = block.get("alerts", {})
    _object(alerts, ALERTS, "remote.alerts")
    for key, value in alerts.items():
        if type(ALERTS[key]) is int:
            _minutes(value, f"remote.alerts.{key}", 1440)
        elif type(value) is not bool:
            raise Refused("config", f"remote.alerts.{key}: use true or false")
    return {"enabled": enabled, "telegram": telegram,
            "projects": _names(block.get("projects", []), "remote.projects",
                               lambda v: v != EVERY and re.fullmatch(proc.PROJECT_NAME, v),
                               f'{proc.PROJECT_NAME_RULE}, and "{EVERY}" is taken by /pause {EVERY}'),
            "commands": _names(block.get("commands", []), "remote.commands", lambda v: v in LISTABLE,
                               f"use {', '.join(LISTABLE)}"),
            "confirm_minutes": _minutes(block.get("confirm_minutes", 5), "remote.confirm_minutes", 60),
            "alerts": {**ALERTS, **alerts}}


def opted_out(project_config):
    """Whether a project's own config.json has `"remote": {"enabled": false}`, the one thing it may say about remote."""
    if "remote" not in project_config:
        return False
    block = project_config["remote"]
    if not (isinstance(block, dict) and list(block) == ["enabled"] and block["enabled"] is False):
        raise Refused("config", 'remote: a project may only set {"enabled": false}; the rest is in the central config.json')
    return True


# ---- Commands --------------------------------------------------------------


class Command(NamedTuple):
    name: str
    cls: str | None  # "read", "tighten", "loosen", or None for /ok and /cancel
    project: str | None = None
    job: str | None = None  # a job id, or an issue number
    approval: str | None = None
    totp: str | None = None


# As the factory makes them: a job id is its number, a dash and words of the title. re.fullmatch, ASCII digits only.
JOB_LIMIT = 255  # characters: a job's id is its folder's name, and no folder's name is longer
ARGUMENTS = {"job": ("bad job id", rf"(?=.{{1,{JOB_LIMIT}}}\Z)[0-9]{{1,20}}(-[a-z0-9-]+)?",
                     "a job id such as 004-dark-mode, or an issue number"),
             "approval": ("bad approval", r"[0-9a-f]{16}", "the 16 characters the preview gave"),
             "totp": ("bad code", r"[0-9]{6}", "6 digits")}


def parse(text, config, opted_out):
    """A message's text as a Command. `config` is remote_config()'s and `opted_out` the set of projects that are."""
    if not config["enabled"]:
        raise Refused("disabled", "remote.enabled is false")
    text = text.strip()
    if len(text.splitlines()) > 1:
        raise Refused("extra lines", "a command is one line")
    first, *args = re.split(r"[ \t]+", text)
    word, at, bot = first.partition("@")  # Telegram's clients may add the bot's name: /status@SomeBot
    if not re.fullmatch(r"/[A-Za-z]+", word):
        raise Refused("not a command", "a command starts with / and a word, such as /status")
    if at and not re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot):
        raise Refused("bad bot name", "what follows @ is not a bot's name")
    name = word[1:].lower()
    cls, names, least = COMMANDS.get(name, (None, (), 0))
    if name not in COMMANDS or cls and name not in config["commands"]:
        raise Refused("unknown command", f"/{name} is not a command, or not one remote.commands lists")
    if not least <= len(args) <= len(names):
        raise Refused("wrong arguments", f"/{name} takes {' '.join(f'<{n}>' for n in names)}"
                      + (f", the last {len(names) - least} optional" if least < len(names) else ""))
    given = dict(zip(names, args))
    project = given.get("project")
    if project is not None and not (name == "pause" and project == EVERY):
        if project not in config["projects"]:  # which are all plain folder names
            raise Refused("unlisted project", "not a project in remote.projects")
        if project in opted_out:
            raise Refused("opted out", "this project's own config.json turns remote commands off")
    for key, (reason, pattern, what) in ARGUMENTS.items():
        if key in given and not re.fullmatch(pattern, given[key]):
            raise Refused(reason, f"/{name} needs {what}")
    return Command(name, cls, **given)


# ---- Watchdog --------------------------------------------------------------

# Where a job's move to a stage is an alert: its key's first part, the severity, and whether the key names the round.
MOVES = {"needs-human": ("nh", "high", True), "needs-info": ("ni", "warning", False), "approve": ("ap", "info", True),
         "merged": ("end", "info", False), "rejected": ("end", "info", False)}  # and in no other stage is a job at rest
# The remote.alerts switch of a key's first part. The parts it leaves out have no switch: those alerts always go.
SWITCH = {"nh": "needs_human", "ap": "ready", "line": "line", "line-ok": "line", "red": "red_base", "quota": "quota",
          "budget": "budget"}
# state.json's own two flags that are an alert when they turn true: the key's first part and the text. Only false is not
# set, so a missing one is: check_totp reads `locked` so, and what comes to read `flooded` must too.
FLAGS = {"locked": ("lock", "resume and retry are locked: too many wrong or reused codes, or a state.json that does not say "
                            "they are not. Only `factory remote unlock` on the host opens them"),
         "flooded": ("flood", "the remote inbox is flooded, or state.json does not say that it is not, so no command is "
                              "read. Only `factory remote reset-state` on the host clears it")}
START = {"events_offset": None, "events_head": None, "stopped": [], "red_base": None, "quota_alerted": [],
         "budget_alerted_day": None, "quiet_alerted": None}  # a watch entry before its first scan; a null in one means this
FORGET_DAYS = 30  # a dedupe key older than this is dropped, so state.json does not grow for ever
BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")  # they can make text read as something else


def clean(value, limit=200):
    """The first line of a value from a job's files, safe to send: no control character, half surrogate or direction
    mark, and at most `limit` characters."""
    line = (str(value).strip().splitlines() or [""])[0]
    return "".join(c for c in BIDI.sub("", line) if unicodedata.category(c) not in ("Cc", "Cs"))[:limit]


def _part(value, limit=200, colons=False):
    """A name from a job's files, for a dedupe key and the text that goes with it: clean() of it, and a digest of the
    whole name when that is not all of it, so two names never share a key. A colon ends a key's part, so only the last
    name in a key may have `colons`."""
    value = str(value)
    shown = clean(value, limit)
    if shown == value and "~" not in shown and (colons or ":" not in shown):
        return shown
    digest = hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return f"{shown if colons else shown.replace(':', ' ')}~{digest}"


def _drop(alerted, ended):
    """Drop the dedupe keys of what ended: ended(first part, project, key)."""
    for key in [k for k in alerted if ended(*k.split(":")[:2], k)]:
        del alerted[key]


def _alert(severity, key, text):
    return {"kind": "alert", "severity": severity, "key": key, "text": text}


def _notice(text):
    return {"kind": "notice", "severity": None, "key": None, "text": text}


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:  # a whole number too large for a float
        return False


READS, READ_WAIT = 11, 0.02  # how often a file that is busy or half-written is read, and the seconds in between


def _read(path, kind):
    """(the JSON value in path, the sha256 of the file), or (None, None) when there is no file. A value that is not a
    `kind` (dict or list) is refused. No message names the folder or quotes the file: it leaves this machine."""
    for left in reversed(range(READS)):
        try:
            data = path.read_bytes()
            value = json.loads(data)
            break
        except FileNotFoundError:
            return None, None
        except (ValueError, RecursionError, PermissionError) as e:
            # run rewrites quota-status.json in place, so this may be half of it.
            # Windows: a file that job is replacing cannot be opened, and job cannot replace one that is open, however
            # it was opened. So a scan there can still fail job's write. `serve` runs only in control, on Linux.
            # Many short waits, not one long one: the next read may meet the next write.
            if left:
                time.sleep(READ_WAIT)
            elif isinstance(e, PermissionError):
                raise
            else:
                raise Refused("scan", f"{path.name} is not valid JSON") from None
    if not isinstance(value, kind):
        raise Refused("scan", f"{path.name} is not a JSON {'object' if kind is dict else 'list'}")
    return value, hashlib.sha256(data).hexdigest()


def _project_config(w):
    config, _ = _read(w.config, dict)
    if config is None:
        raise Refused("scan", "config.json is missing")
    return config


# Each source below reads one of the engine's files for one project and yields messages. `w` holds the project's name,
# folders and settings, `at` (the scan's time), `alerted` (the dedupe keys already sent) and `entry`, the project's
# watch entry. A source marks a condition in `entry` after its alert is out, so an alert that fails comes with the next
# scan. Only _moves goes on past what it read, and there each row is on its own.


def _moves(w):
    """events.jsonl from the last scan's offset on, one alert for each stage change MOVES names."""
    path, start, known = w.jobs / "events.jsonl", w.entry["events_offset"], w.entry["events_head"]
    try:
        with path.open("rb") as f:
            first = f.readline()
            head = hashlib.sha256(first).hexdigest() if first.endswith(b"\n") else None
            if start:  # the offset is always the start of a line, so in the same file a line ends before it
                f.seek(start - 1)
                same = f.read(1) == b"\n" and head == known  # nothing to read when the file is now shorter
            else:  # nothing is read yet, so every row is news, but for a file that was emptied and is now put back
                same = start == 0 and (known is None or head != known)
            f.seek(start if same else 0)
            data = f.read()
    except FileNotFoundError:
        if start:  # the offset stays, so nothing is replayed or lost when the file comes back
            raise Refused("scan", "events.jsonl is gone") from None
        w.entry["events_offset"] = 0
        return
    whole = data[:data.rfind(b"\n") + 1]  # a half-written last line waits for the next scan
    # A file with no whole row keeps the head of the one before it: that is how it is known when it is put back.
    w.entry.update(events_offset=(start if same else 0) + len(whole), events_head=head or known)
    if not same:  # a project seen for the first time, or another file: its rows are history
        w.entry["last_event_at"] = w.at
        moves = {part for part, _, _ in MOVES.values()}  # a job may have left its stage unseen: its next stop is news
        _drop(w.alerted, lambda part, project, key: part in moves and project == w.project)
        if start is not None:
            yield _notice(f"{w.project}: events.jsonl was replaced; watching it from now, earlier events may have been missed")
        return
    bad = None
    for line in filter(None, whole.split(b"\n")):
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            row = None
        if not isinstance(row, dict):
            bad = "a row that is not a JSON object"
            continue
        try:
            at = row.get("at")
            w.entry["last_event_at"] = max(w.entry["last_event_at"], at if isinstance(at, str) and _is_time(at)
                                           and at <= w.at else w.at)
            if "type" not in row and isinstance(row.get("job"), str):  # only log_event's rows, a job's stage changes
                yield from _move(w, row)
        except Exception as e:  # whatever is in one row, the rows after it are still read
            bad = f"a row that could not be handled ({type(e).__name__})"
    if bad:  # after the good rows: they are sent, and the offset is past the bad one
        raise Refused("scan", f"events.jsonl has {bad}")


def _about(stage, job):
    """A job in a few words, from its job.json or a row of events.jsonl."""
    said = [clean(stage, 40)]
    if job.get("stopped_in"):
        said.append(f"stopped in {clean(job['stopped_in'], 40)}")
    said.append(f"round {clean(job.get('round'), 10)}")
    if job.get("pr"):
        said.append(f"PR #{clean(job['pr'], 20)}")
    if _number(job.get("cost_usd")):
        said.append(f"${job['cost_usd']:.2f}")
    return ", ".join(said)


def _move(w, row):
    old, new, job = str(row.get("from")), str(row.get("to")), _part(row["job"], JOB_LIMIT)
    if old in MOVES and old != new:  # it left: the next time it comes back is news again, even in the same round
        left = f"{MOVES[old][0]}:{w.project}:{job}"
        _drop(w.alerted, lambda part, project, key: key == left or key.startswith(left + ":"))
    if new not in MOVES:
        return
    part, severity, by_round = MOVES[new]
    why = clean(row.get("why") or "")
    yield _alert(severity, f"{part}:{w.project}:{job}" + (f":{_part(row.get('round'), 10)}" if by_round else ""),
                 f"{w.project} {job}: {_about(new, row)}" + (f". {why}" if why else ""))


def _line(w):
    """stopped-checks.json: a check that stopped the line, and one that no longer does."""
    stopped, was = _read(w.jobs / "stopped-checks.json", dict)[0] or {}, w.entry["stopped"]
    for name in sorted({*stopped} - {*was}):
        prs = ", ".join(f"#{n}" for n in stopped[name] if type(n) is int) if isinstance(stopped[name], list) else ""
        check = _part(name, colons=True)
        yield _alert("critical", f"line:{w.project}:{check}",
                     f"{w.project}: line stopped by {check}" + (f", failing on {clean(prs)}" if prs else ""))
    for name in sorted({*was} - {*stopped}):
        check = _part(name, colons=True)
        w.alerted.pop(f"line:{w.project}:{check}", None)
        yield _alert("info", f"line-ok:{w.project}:{check}:{w.at}", f"{w.project}: line no longer stopped by {check}")
    w.entry["stopped"] = sorted(stopped)


def _red_base(w):
    """red-base.json: the checks failing on the base branch, while its own CI is red."""
    (names, sha), was = _read(w.jobs / "red-base.json", list), w.entry["red_base"]
    if sha == was:
        return
    w.alerted.pop(f"red:{w.project}:{was}", None)
    if sha:
        yield _alert("high", f"red:{w.project}:{sha}", f"{w.project}: the base branch is red: "
                     + clean(", ".join(clean(n) for n in names)))
    w.entry["red_base"] = sha


def _quota(w):
    """quota-status.json: a subscription window at the project's threshold, resolved as run does, or a blind gate."""
    config, due = _project_config(w), {}
    status = _read(w.work / "quota-status.json", dict)[0] or {}
    for window in ("5h", "7d"):
        setting = f"quota_{window}_pct"
        most = w.central.get(setting, 95)
        limits = [most, config.get(setting, most)]
        if not all(_number(v) and 1 <= v <= 100 for v in limits):
            raise Refused("scan", f"config.json: {setting} is not a percentage from 1 to 100")
        reading = status.get(window) or {}
        if not isinstance(reading, dict):
            raise Refused("scan", f"quota-status.json: {window} is not a JSON object")
        used, reset = reading.get("utilization"), clean(reading.get("reset_at") or "", 40)
        if _number(used) and used * 100 >= min(limits) and reset > w.at:
            due[f"quota:{w.project}:{window}:{reset}"] = f"the {window} quota window is {used:.0%} used and resets at {reset}"
    if status.get("blind"):
        due[f"quota:{w.project}:blind:{clean(status.get('observed_at') or 'never', 40)}"] = (
            "the quota gate is blind: a stage made model calls and no new reading arrived")
    for key in due:
        if key not in w.entry["quota_alerted"]:
            yield _alert("warning", key, f"{w.project}: {due[key]}")
    w.entry["quota_alerted"] = sorted(due)


def _spent(jobs, today):
    """What a project's jobs cost on the day `today` (UTC), in dollars, as run counts it: usage.jsonl of every job."""
    spent = 0.0
    for path in jobs.glob("*/usage.jsonl"):  # ponytail: every job's rows on each scan, as the dashboard reads them
        try:
            lines = path.read_bytes().split(b"\n")
        except FileNotFoundError:  # archived since the glob
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue  # a row half-written by a running stage
            if isinstance(row, dict) and row.get("day") == today and _number(row.get("cost_usd")):
                spent += row["cost_usd"]
    return round(spent, 2)


def _budget(w):
    """Today's spend against the project's daily_budget_usd."""
    budget, today = _project_config(w).get("daily_budget_usd"), w.at[:10]
    if budget is None:
        return
    if not _number(budget):
        raise Refused("scan", "config.json: daily_budget_usd is not a number")
    spent = _spent(w.jobs, today)
    if spent >= budget and w.entry["budget_alerted_day"] != today:
        yield _alert("warning", f"budget:{w.project}:{today}", f"{w.project}: daily budget reached, ${spent:.2f} spent today (UTC)")
        w.entry["budget_alerted_day"] = today


def _quiet(w):
    """No new event for alerts.quiet_minutes while a job is in a working stage and the project is not paused: the one
    sign here of a loop that died. After _moves, which keeps last_event_at."""
    since = w.entry["last_event_at"]
    waited = datetime.strptime(w.at, TIME) - datetime.strptime(since, TIME)
    if waited < timedelta(minutes=w.quiet_minutes) or w.entry["quiet_alerted"] == since or (w.work / "stop").exists():
        return
    for path in sorted(w.jobs.glob("*/job.json")):
        job, _ = _read(path, dict)
        if job is not None and job.get("stage") not in MOVES:
            yield _alert("warning", f"quiet:{w.project}:{since}", f"{w.project}: no event since {since}, and "
                         f"{clean(path.parent.name, JOB_LIMIT)} is in {clean(job.get('stage'), 40)}. Is the loop running?")
            w.entry["quiet_alerted"] = since
            return


SOURCES = {"events.jsonl": _moves, "stopped-checks.json": _line, "red-base.json": _red_base,
           "quota-status.json": _quota, "usage.jsonl": _budget, "job.json": _quiet}


def scan(home, state, now=None):
    """One look at the projects in remote.projects: (messages, the new state, the heartbeat's `scan` field). `state` is
    remote/state.json's content and is not changed; only its `watch` and `alerted` are new in the one returned. Reads
    only. `state`'s own flags in FLAGS are alerts too. A project with no watch entry starts at the present, with one
    notice and no alert. A source that cannot be read is a `scan failed` alert and does not stop the others. Raises
    ValueError (Refused is one) when the central config.json is bad, and OSError when it cannot be read. Whether remote
    is enabled is the caller's to check."""
    at, home = (now or datetime.now(timezone.utc)).strftime(TIME), Path(home)
    central = proc.central_config(home)
    config = remote_config(central)
    oldest = (datetime.strptime(at, TIME) - timedelta(days=FORGET_DAYS)).strftime(TIME)
    alerted = {key: sent for key, sent in (state.get("alerted") or {}).items() if sent > oldest}
    messages, watch, errors = [], {}, {}

    def send(message):
        key = message["key"]
        if key in alerted:
            alerted[key] = at  # it goes on, so its key does not grow old
            return
        if not config["alerts"].get(SWITCH.get((key or "").split(":")[0]), True):
            return
        if key:
            alerted[key] = at
        messages.append(message)

    for flag, (part, text) in FLAGS.items():
        sent = [key for key in alerted if key.startswith(part + ":")]
        if state.get(flag) is not False:
            send(_alert("critical", sent[0] if sent else f"{part}:{at}", text))
        else:
            _drop(alerted, lambda first, _, key: first == part)

    for project in config["projects"]:
        known, work = (state.get("watch") or {}).get(project), home / "work" / project
        entry = watch[project] = {**START, "last_event_at": at, **{k: v for k, v in (known or {}).items() if v is not None}}
        entry["last_event_at"] = min(entry["last_event_at"], at)  # later than now when the clock was ahead for a while
        w = SimpleNamespace(project=project, work=work, jobs=work / "jobs", central=central, entry=entry, at=at,
                            config=home / "projects" / project / "config.json", alerted=alerted,
                            quiet_minutes=config["alerts"]["quiet_minutes"])
        if known is None:
            messages.append(_notice(f"watching {project} from now; earlier events are not alerted"))
            _drop(alerted, lambda _, its, key: its == project)  # from an earlier watch, whose end nobody saw
        failed = {}  # reason -> its key, in order and once each
        for name, source in SOURCES.items():
            try:
                for message in source(w):
                    if known is not None:
                        send(message)
            except Exception as e:  # whatever is in one file, the other files and projects are still scanned
                why = e.detail if isinstance(e, Refused) else f"{name}: {type(e).__name__}"
                failed[why] = f"scan:{project}:{why}"
        # What reads again is dropped, so the next failure is news.
        _drop(alerted, lambda part, its, key: (part, its) == ("scan", project) and key not in failed.values())
        for why, key in failed.items():
            send(_alert("high", key, f"{project}: scan failed: {why}"))
        if failed:
            errors[project] = "; ".join(failed)
    return messages, {**state, "watch": watch, "alerted": alerted}, {"at": at, "ok": not errors, "errors": errors}


# ---- Second factor ---------------------------------------------------------

TOTP_KEY = 20  # bytes in remote/totp.key
TOTP_SECONDS = 30  # one step
LOCK_AFTER, LOCK_WITHIN = 5, timedelta(minutes=15)  # this many failed codes in this long lock every loosen command


def totp(key, step):
    """The 6-digit RFC 6238 code of a step. HMAC-SHA1 is the RFC's default and what authenticator apps use; SHA-1's
    collisions do not weaken HMAC."""
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    return f"{(struct.unpack_from('>I', mac, mac[-1] & 15)[0] & 0x7fffffff) % 1_000_000:06}"


def check_totp(state, key, code, now=None):
    """Check a code for one loosen command: "ok", "bad", "replay" (its step or a later one was used) or "locked".
    Brings `totp_last_step`, `totp_failures` and `locked` in `state`, remote/state.json's content, up to date: save it
    before acting on an "ok", so that no crash lets a code be used twice. A state that does not say it is unlocked is
    locked. Nothing here unlocks it. Refuses a state that cannot show a replay or count failures."""
    if not isinstance(key, bytes) or len(key) != TOTP_KEY:
        raise Refused("no key", f"remote/totp.key is not {TOTP_KEY} bytes, so no code can be checked")
    if state.get("locked") is not False:
        return "locked"
    last, failures = state.get("totp_last_step"), state.get("totp_failures")
    if type(last) is not int:
        raise Refused("bad state", "remote/state.json: totp_last_step is not a whole number, so no code can be checked")
    if not (isinstance(failures, list) and all(isinstance(f, dict) and isinstance(f.get("at"), str) for f in failures)):
        raise Refused("bad state", "remote/state.json: totp_failures is not a list of times, so no code can be checked")
    now = now or datetime.now(timezone.utc)
    step, found = int(now.timestamp()) // TOTP_SECONDS, None
    if isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code):
        for near in (step - 1, step, step + 1):
            if hmac.compare_digest(totp(key, near), code):
                found = near
    if found is not None and found > last:
        state["totp_last_step"] = found
        return "ok"
    since = (now - LOCK_WITHIN).strftime(TIME)
    state["totp_failures"] = [f for f in failures if f["at"] >= since] + [{"at": now.strftime(TIME)}]
    state["locked"] = len(state["totp_failures"]) >= LOCK_AFTER
    return "bad" if found is None else "replay"


# ---- Audit log -------------------------------------------------------------

AUDIT_KEY = 32  # bytes in remote/audit.key
NO_AUDIT_KEY = f"remote/audit.key is not {AUDIT_KEY} bytes, so no row can be signed or checked"
ROW = {"inbox_seq": None, "from": None, "chat": None, "command": None, "project": None, "job": None, "text_sha256": None,
       "class": None, "step": None, "approval": None, "totp": "n/a", "decision": None, "reason": None, "exit": None}
LONG = {"job": JOB_LIMIT, "reason": 2000}  # characters of these; 200 of any other text. /pause all names every project
LISTED = 1900  # characters of a Refused that lists names: with its reason before it, it fits a row's `reason`
TOTP_SAID = ("ok", "bad", "replay", "n/a")
DECISIONS = ("ran", "refused", "previewed", "confirmed", "expired", "malformed", "locked", "gap", "flooded", "host")
SILENT = ("malformed", "identity")  # refusals of what the operator did not send: no reply, so whoever tries learns nothing
REFUSALS_AN_HOUR = 30  # rows for one reason in SILENT; the rest of that hour is one summary row


def _audit_key(key):
    return isinstance(key, bytes) and len(key) == AUDIT_KEY


def _mac(key, row):
    """The HMAC-SHA256 of a row without its mac, as evidence.py signed its version 2 bundles."""
    return evidence.hmac_sign(key, evidence.entry_hash({k: v for k, v in row.items() if k != "mac"}))


def _line_of(row):
    return json.dumps(row).encode("ascii") + b"\n"


def _is_anchor(head):
    return isinstance(head, dict) and type(head.get("count")) is int and isinstance(head.get("hash"), str)


def _last_row(path):
    """The last row of the log at `path`, or None when it does not end in a whole row."""
    try:
        with path.open("rb") as f:
            # Longer than any row: audit_append takes only text, which it cuts, and numbers, 4300 digits at most in Python.
            f.seek(max(0, f.seek(0, 2) - 65536))
            tail = f.read()
        row = json.loads(tail[:-1].rsplit(b"\n", 1)[-1])
        return row if tail.endswith(b"\n") and isinstance(row, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _anchor(row):
    return {"count": row.get("n"), "hash": evidence.entry_hash(row)}


def _is_last(path, head):
    """Whether `head` is an anchor and the log's last row the one it is of."""
    row = _last_row(path)
    try:
        return _is_anchor(head) and row is not None and _anchor(row) == head
    except ValueError:  # half a surrogate pair in the row, which cannot be hashed
        return False


def audit_append(path, key, state, row, now=None):
    """Append one row to the audit log at `path` and anchor it in state["audit_head"], which the caller saves at once.
    `row` holds ROW's fields, those that apply, each as text, a whole number or None (a list of projects is one text);
    n, at, hsf, prev and mac are added. With no anchor it starts a chain with its genesis row, in a new file only.
    Raises, with nothing written, when the log does not end in the anchored row or a field is not as ROW has it: then
    the command must not run. Returns the row."""
    if not _audit_key(key):
        raise Refused("no key", NO_AUDIT_KEY)
    row = {**ROW, **row}
    if set(row) != set(ROW) or row["totp"] not in TOTP_SAID or row["decision"] not in DECISIONS:
        raise ValueError("an audit row takes ROW's fields only, with a decision and a totp result from the fixed lists")
    if not all(value is None or isinstance(value, (str, int)) for value in row.values()):
        raise ValueError("an audit row's field is text, a whole number or None")
    head = state.get("audit_head")
    if head is not None and not _is_last(path, head):
        raise Refused("audit", "audit.jsonl does not end in the row state.json anchors")
    row = {"n": 0 if head is None else head["count"] + 1, "at": (now or datetime.now(timezone.utc)).strftime(TIME),
           **{k: clean(v, LONG.get(k, 200)) if isinstance(v, str) else v for k, v in row.items()},
           "hsf": proc.hsf(),
           "prev": evidence.START if head is None else head["hash"]}
    row["mac"] = _mac(key, row)
    try:
        with path.open("xb" if head is None else "ab") as f:
            f.write(_line_of(row))
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        raise Refused("audit", "audit.jsonl is there, and state.json anchors no row of it") from None
    state["audit_head"] = _anchor(row)
    return row


def audit_hour(path, key, state, now=None):
    """Once the hour a refusal was counted in is over, write one row for each reason that went past REFUSALS_AN_HOUR.
    Every tick calls it, so the row comes even when the refusals stop."""
    hour, seen = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H"), state.get("refusals")
    if not seen or seen["hour"] == hour:
        return
    for reason, count in seen["counts"].items():
        if count > REFUSALS_AN_HOUR:
            audit_append(path, key, state, {
                "decision": reason if reason in DECISIONS else "refused",
                "reason": f"{reason}: {count - REFUSALS_AN_HOUR} more in the hour from {seen['hour']}:00Z"}, now)
    state["refusals"] = None


def audit_refused(path, key, state, refusal, row, now=None):
    """The audit row of a Refused, with `row`'s fields. One in SILENT is only counted past REFUSALS_AN_HOUR for its
    reason, in state["refusals"], so a flood of bad messages cannot fill the log. Any other always has its row: it is of
    something the operator sent, as far as control can tell."""
    audit_hour(path, key, state, now)
    count = 0
    if refusal.reason in SILENT:
        hour = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H")
        seen = state["refusals"] = state.get("refusals") or {"hour": hour, "counts": {}}
        seen["counts"][refusal.reason] = count = seen["counts"].get(refusal.reason, 0) + 1
    if count <= REFUSALS_AN_HOUR:
        audit_append(path, key, state, {**row, "reason": str(refusal),
                                        "decision": refusal.reason if refusal.reason in DECISIONS else "refused"}, now)


def audit_verify(path, key, state_head, heartbeat_head=None):
    """What is wrong with the audit log, or None. It names the first row that was altered, removed or moved. The chain
    cannot show rows cut off its end, so the last row must be the one state.json's audit_head anchors. heartbeat.json,
    in another volume, may be a tick behind, so the row it anchors must be there; None when it cannot be read. For a log
    that `serve` does not write to now: see _verify."""
    last, problem = _walk(path, key, _anchors(state_head, heartbeat_head))
    return problem or (_goes_on(state_head) if last > state_head["count"] else None)


def _anchors(state_head, heartbeat_head):
    return {"state.json": state_head, **({} if heartbeat_head is None else {"heartbeat.json": heartbeat_head})}


def _goes_on(state_head):
    return f"the log goes on after row {state_head['count']}, the last one state.json anchors"


def _walk(path, key, anchors):
    """(the number of the log's last row, what is wrong with it or None): every row in order and signed, and each of
    `anchors` (the file it is in: the head) in the log."""
    if not _audit_key(key):
        return -1, NO_AUDIT_KEY
    for where, head in anchors.items():
        if not _is_anchor(head):
            return -1, f"{where} has no valid audit_head, so rows cut off the log's end would not show"
    last, prev, anchored = -1, evidence.START, {}
    try:
        with path.open("rb") as f:
            for n, line in enumerate(f):
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict) or _line_of(row) != line:
                        raise ValueError
                    mac, its_hash = _mac(key, row), evidence.entry_hash(row)
                except (ValueError, RecursionError):
                    return last, f"row {n} is not a row as it was written"
                if row.get("n") != n or row.get("prev") != prev:
                    return last, (f"row {n} is missing, out of order or altered: the row in its place does not follow the "
                                  "one before")
                if not hmac.compare_digest(json.dumps(row.get("mac")), json.dumps(mac)):
                    return last, f"row {n} was altered, or signed with another key"
                last, prev = n, its_hash
                for where, head in anchors.items():
                    if head["count"] == n:
                        anchored[where] = its_hash == head["hash"]
    except FileNotFoundError:
        return last, "audit.jsonl is missing"
    except OSError as e:  # a folder, or another owner's file
        return last, f"audit.jsonl cannot be read ({type(e).__name__})"
    for where, head in anchors.items():
        if last < head["count"]:
            return last, f"log truncated after row {last}, the anchor records {head['count']} ({where})"
        if not anchored.get(where):
            return last, f"the log's row {head['count']} is not the one {where} anchors"
    return last, None


# ---- The drop folders ------------------------------------------------------

OUTBOX_KEEP = 1000  # messages kept for a Hermes that does not send
OUT_TEXT = 3500  # characters of one message
SEQ_LIMIT = 10 ** 14  # Hermes takes numbers of 15 digits at most, so one below this always leaves room to count on
INBOX_NAME = re.compile(r"[1-9][0-9]{0,13}\.json")  # below SEQ_LIMIT
OUTBOX_NAME = re.compile(r"[1-9][0-9]{0,14}\.json")
HERMES = {"v": int, "at": str, "inbox_next": int, "sent_through": int, "last_update_id": int, "dropped": int}


def write_json(path, value, sync=True):
    """Put `value` in the file at `path` by renaming it into place, so that no reader sees half of it. Without `sync` a
    power cut may lose it: only for what the next tick writes again."""
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("wb") as f:
        f.write(json.dumps(value).encode("ascii"))
        f.flush()
        if sync:
            os.fsync(f.fileno())
    for left in reversed(range(READS)):
        try:
            return os.replace(tmp, path)
        except PermissionError:  # Windows: a reader has it open for a moment
            if not left:
                raise
            time.sleep(READ_WAIT)


def read_hermes(remote_in):
    """What Hermes says of itself in remote-in/hermes.json, or None when there is no such file. Hermes is not trusted, so
    a file that is not exactly right is refused."""
    data = proc.read_output(remote_in, "hermes.json", INBOX_LIMIT)
    if data is None and not os.path.lexists(Path(remote_in) / "hermes.json"):
        return None
    try:
        value = json.loads(data, object_pairs_hook=_no_repeats)
        if (set(value) == set(HERMES) and all(type(value[key]) is kind for key, kind in HERMES.items())
                and value["v"] == 1 and _is_time(value["at"])
                and all(0 <= value[key] < SEQ_LIMIT for key, kind in HERMES.items() if kind is int)):
            return value
    except (TypeError, ValueError, RecursionError):  # TypeError: a link, a pipe or too large, so None; or not an object
        pass
    raise Refused("hermes", "remote-in/hermes.json is not a regular file with Hermes's fields, each as it should be")


def _listing(folder):
    try:
        return os.listdir(folder)
    except FileNotFoundError:  # nobody has written to it yet
        return []


def inbox_seqs(folder):
    """The numbers of the envelopes in the inbox, in order. A name that Hermes would not write (007.json, or a number it
    could not count on from) has none."""
    return sorted(int(name[:-5]) for name in _listing(folder) if INBOX_NAME.fullmatch(name))


def inbox_names(folder, skipped):
    """(the names of the files in the inbox, whether they are too many to read any). An envelope that init or reset-state
    passed over, so numbered `skipped` or below, is not among them: it is never read, and Hermes may still have to
    delete it. A listing that goes on and on is too many, whatever the names are."""
    names, entries = [], 0
    with os.scandir(folder) as found:
        for entry in found:
            entries += 1
            if inbox_seq(entry.name) is not None and not (INBOX_NAME.fullmatch(entry.name)
                                                          and inbox_seq(entry.name) <= skipped):
                names.append(entry.name)
            if len(names) > INBOX_FULL or entries > 10 * INBOX_FULL:
                return names, True
    return names, False


def outbox_seqs(folder):
    """The numbers of the messages in the outbox, in order."""
    return sorted(int(name[:-5]) for name in _listing(folder) if OUTBOX_NAME.fullmatch(name))


def outbox_next(folder, hermes, known=1):
    """The number of the next message: above every one that waits and above what Hermes has sent, since it takes any
    other as sent already. `known` is what the state says."""
    return max(known, hermes["sent_through"] + 1 if hermes else 1, *(seq + 1 for seq in outbox_seqs(folder)[-1:]), 1)


def outbox_put(folder, state, message, at, reply_to=None):
    """Write one message (what _alert or _notice makes, or a reply) and count on. Its text is made fit to send."""
    text = "".join(c for c in BIDI.sub("", message["text"]) if c == "\n" or unicodedata.category(c) not in ("Cc", "Cs"))
    if len(text) > OUT_TEXT:
        text = text[:OUT_TEXT - 4] + "\n..."
    folder.mkdir(exist_ok=True)
    write_json(folder / f"{state['outbox_next']}.json", {
        "v": 1, "seq": state["outbox_next"], "at": at, "reply_to": reply_to, **message, "text": text if text.strip() else "-"})
    state["outbox_next"] += 1


def _delete(path):
    """Whether the file at `path` is gone now."""
    try:
        path.unlink(missing_ok=True)
        return True
    except PermissionError:  # Windows: a reader has it open. The next tick deletes it
        return False


# ---- The state -------------------------------------------------------------

STATE = {"v": int, "inbox_through": int, "inbox_skipped": int, "inbox_missing": (dict, type(None)), "inbox_gaps": list,
         "outbox_next": int, "outbox_dropped": int, "totp_last_step": int, "totp_failures": list, "locked": bool,
         "flooded": bool, "audit_head": (dict, type(None)), "hermes_seen": (dict, type(None)), "pending": dict,
         "watch": dict, "alerted": dict, "refusals": (dict, type(None))}
PENDING = {"command", "project", "job", "shown", "class", "expires", "inbox_seq"}  # a request that waits for its /ok


def _whole(value):
    return type(value) is int and value >= 0


def _text(value):
    return isinstance(value, str)


def _texts(value):
    return isinstance(value, list) and all(map(_text, value))


def _at(value):
    return _text(value) and _is_time(value)


def _has(value, **checks):
    """Whether `value` is an object with these keys only, each as its check wants it."""
    return isinstance(value, dict) and set(value) == set(checks) and all(ok(value[key]) for key, ok in checks.items())


WATCH = {"events_offset": _whole, "events_head": _text, "stopped": _texts, "red_base": _text, "quota_alerted": _texts,
         "budget_alerted_day": _text, "quiet_alerted": _text, "last_event_at": _at}  # a watch entry; null is nothing yet
INNER = {  # what must hold inside a field of STATE, None aside: `serve` uses these as they are
    "inbox_missing": lambda v: _has(v, seq=_whole, since=_at),
    "inbox_gaps": lambda v: all(isinstance(gap, list) and len(gap) == 2 and all(map(_whole, gap)) for gap in v),
    "totp_failures": lambda v: all(_has(failure, at=_at) for failure in v),
    "hermes_seen": lambda v: _has(v, at=lambda at: at is None or _at(at), sent_through=_whole),
    "pending": lambda v: all(isinstance(entry, dict) and set(entry) == PENDING and _at(entry["expires"])
                             and _texts([entry["command"], entry["project"], entry["class"]])
                             and (entry["job"] is None or _text(entry["job"]))
                             for entry in v.values()),
    "watch": lambda v: all(isinstance(entry, dict) and set(entry) <= set(WATCH)
                           and all(value is None or WATCH[key](value) for key, value in entry.items())
                           for entry in v.values()),
    "alerted": lambda v: all(":" in key and _at(sent) for key, sent in v.items()),
    "refusals": lambda v: _has(v, hour=_text, counts=lambda counts: isinstance(counts, dict)
                               and all(map(_whole, counts.values())))}


def fresh_state(inbox_through=0, outbox_next=1):
    """remote/state.json before anything happened. `inbox_skipped` is the last envelope passed over unread,
    `inbox_missing` the one that is waited for: its number and since when, and `inbox_gaps` the numbers that never came:
    the first and the last of each gap."""
    return {"v": 1, "inbox_through": inbox_through, "inbox_skipped": inbox_through, "inbox_missing": None,
            "inbox_gaps": [], "outbox_next": outbox_next, "outbox_dropped": 0, "totp_last_step": 0, "totp_failures": [],
            "locked": False, "flooded": False, "audit_head": None, "hermes_seen": None, "pending": {}, "watch": {},
            "alerted": {}, "refusals": None}


def load_state(folder):
    """remote/state.json, refused when it is missing or a field of it is, or what is in one is not as this engine writes
    it: nothing here guesses what it said."""
    try:
        state, _ = _read(folder / "state.json", dict)
    except (OSError, Refused) as e:
        raise Refused("bad state", f"remote/state.json cannot be read ({type(e).__name__})") from None
    if state is None:
        raise Refused("bad state", "remote/state.json is missing")
    for key, kind in STATE.items():
        value = state.get(key, ...)
        if (not isinstance(value, kind) or kind is int and not _whole(value)
                or value is not None and key in INNER and not INNER[key](value)):
            raise Refused("bad state", f"remote/state.json: {key} is missing or not as it was written")
    if state["v"] != 1 or set(state) != set(STATE):
        raise Refused("bad state", "remote/state.json is not of version 1, or has a field this engine does not know")
    return state


def _utc():
    return datetime.now(timezone.utc)


def read_key(folder, name, size):
    """The key in remote/<name>, refused when it is missing or not `size` bytes."""
    try:
        key = (folder / name).read_bytes()
    except FileNotFoundError:
        raise Refused("no key", f"remote/{name} is missing") from None
    if len(key) != size:
        raise Refused("no key", f"remote/{name} is not {size} bytes")
    return key


def read_audit_key(folder):
    if (folder / "audit.jsonl").exists() and not (folder / "audit.key").exists():
        raise Refused("no key", "remote/audit.key is missing, so audit.jsonl cannot be verified. To start a new log, put it "
                                "and state.json away by hand, then run `factory remote init`")
    if not (folder / "audit.key").exists():
        raise Refused("no key", "remote/audit.key is missing: run `factory remote init` first")
    return read_key(folder, "audit.key", AUDIT_KEY)


def heartbeat_head(remote_out):
    """The audit_head in remote-out/heartbeat.json; None when that cannot be read, and {}, which is no anchor, when it
    is there without one."""
    try:
        beat, _ = _read(Path(remote_out) / "heartbeat.json", dict)
    except (OSError, Refused):
        return None
    return None if beat is None else beat.get("audit_head") or {}


def _central(home):
    """The central config.json, refused when it cannot be read. No message quotes it or names its folder."""
    try:
        return proc.central_config(home)
    except (OSError, ValueError, RecursionError) as e:
        raise Refused("config", f"config.json cannot be read as a JSON object ({type(e).__name__})") from None


def _docker(central):
    """Whether agent stages run in job containers. Under the local runner they run beside this process, as the same
    user: such a stage could read the keys, make codes and sign the log again, so nothing here holds against it."""
    return central.get("runner", "local") == "docker"


@contextlib.contextmanager
def _alone(folder):
    """Hold remote/serve.lock: only one process at a time writes the state and the log."""
    try:
        held = (folder / "serve.lock").open("w")
    except FileNotFoundError:
        raise Refused("no state", "there is no remote folder: run `factory remote init` first") from None
    with held:
        if not proc.try_lock(held):
            raise Refused("serving", "stop `remote serve` first, or wait for the other command: remote/serve.lock is held")
        yield


# ---- Host commands ---------------------------------------------------------

REMOTE_IN, REMOTE_OUT = "/run/remote-in", "/run/remote-out"  # where control mounts the two drop folders
USAGE = "usage: factory remote init | enroll | unlock | reset-state | audit verify | serve [--once]"


def _unsure(h):
    """The second factor of a state that cannot say what was used or locked: every code up to now is used, and it is
    locked."""
    return {"totp_last_step": int(h.now.timestamp()) // TOTP_SECONDS + 1, "locked": True}


def _present(h, number=1, **kept):
    """(the state that starts at the present, what the scan has to say of it): nothing that waits in the inbox is run,
    the outbox counts on from `number` and above what Hermes has sent, and the watchdog watches from now. `kept` goes
    into the state."""
    for folder in (h.remote_in, h.remote_out):
        if not folder.is_dir():
            raise Refused("no folder", f"{folder.name} is not there: is its volume mounted?")
    hermes = read_hermes(h.remote_in)
    through = max([0, *inbox_seqs(h.remote_in / "in"), hermes["inbox_next"] - 1 if hermes else 0])
    state = {**fresh_state(through, outbox_next(h.remote_out / "out", hermes, number)), **kept}
    messages, state, _ = scan(h.home, state, h.now)
    return state, messages


def _finish(h, key, state, messages, command, reason):
    """The audit row of a host command, the state, then what there is to say: on the terminal when it cannot be sent,
    as the state is new by then, and an error would look like a command that did nothing."""
    audit_append(h.folder / "audit.jsonl", key, state, {"step": "host", "command": command, "decision": "host",
                                                        "reason": reason}, h.now)
    write_json(h.folder / "state.json", state)
    for message in messages:
        try:
            outbox_put(h.remote_out / "out", state, message, h.now.strftime(TIME))
        except OSError as e:
            print(f"not sent to Telegram ({type(e).__name__}): {message['text']}")
    if messages:
        write_json(h.folder / "state.json", state)


def _write_key(path, key):
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
        f.write(key)
        f.flush()
        os.fsync(f.fileno())


def _init(h):
    """init: the audit key, the log with its first row, and the state."""
    for name in ("state.json", "audit.key", "audit.jsonl"):
        if os.path.lexists(h.folder / name):
            raise Refused("not new", f"remote/{name} is there. To start again, put all three of state.json, audit.key and "
                                     "audit.jsonl away by hand")
    enrolled = os.path.lexists(h.folder / "totp.key")  # its codes may be used, or locked, in the state that was put away
    state, messages = _present(h, **(_unsure(h) if enrolled else {}))
    if _too_full(h, state):  # Hermes deletes what a heartbeat acks, and there is none now: waiting would not help
        raise Refused("flooded", "there are too many files in the inbox, so `serve` would run no command. None of them "
                                 "would ever be run: delete them by hand, then run `factory remote init` again")
    if not _delete(h.remote_out / "heartbeat.json"):  # it anchors the log that was put away: `serve` would refuse on that
        raise Refused("busy", "remote-out/heartbeat.json is open in another program and cannot be deleted. Try again")
    key = secrets.token_bytes(AUDIT_KEY)
    _write_key(h.folder / "audit.key", key)
    _finish(h, key, state, messages, "init", f"inbox from {state['inbox_through'] + 1}, outbox from {state['outbox_next']}")
    print("remote is set up. " + ("resume and retry are locked, as remote/totp.key is from before. Next: factory remote unlock"
                                  if enrolled else "Next: factory remote enroll"))


def _enroll(h):
    """enroll: a new TOTP key, shown once on the terminal."""
    if not sys.stdout.isatty():
        raise Refused("no terminal", "the key is shown on a terminal only, never in a file or a pipe")
    audit_key, state = read_audit_key(h.folder), load_state(h.folder)
    if os.path.lexists(h.folder / "totp.key"):
        raise Refused("not new", "remote/totp.key is there. To enroll another app, delete it by hand first")
    key, tmp = secrets.token_bytes(TOTP_KEY), h.folder / ".totp.key.tmp"
    tmp.unlink(missing_ok=True)  # of an enroll that was stopped: nobody was shown that key
    try:  # the row says that there is a key, so the key is on the disk first, and gets its name last
        _write_key(tmp, key)
        _finish(h, audit_key, state, [], "enroll", "a new totp.key")
        os.replace(tmp, h.folder / "totp.key")
    finally:
        tmp.unlink(missing_ok=True)
    print("Add this to your authenticator app now. It is not shown again:\n"
          f"  otpauth://totp/HSF:operator?secret={base64.b32encode(key).decode()}&issuer=HSF&algorithm=SHA1&digits=6"
          f"&period={TOTP_SECONDS}")


def _unlock(h):
    """unlock: open the lockout of resume and retry."""
    key, state = read_audit_key(h.folder), load_state(h.folder)
    if not state["locked"]:
        raise Refused("not locked", "resume and retry are not locked")
    state.update(locked=False, totp_failures=[])
    _finish(h, key, state, [], "unlock", "the lockout is open")
    print("unlocked")


def _reset(h):
    """reset-state: a new state that starts at the present. It opens no lockout and gives no used code back, and it goes
    on only from a log that verifies. That log may go on after its anchor: a stop between a row and the state leaves it
    so, and only the holder of audit.key can have written what is there."""
    key, anchors = read_audit_key(h.folder), {}
    try:
        old = load_state(h.folder)
        anchors["state.json"] = old["audit_head"]
        kept = {name: old[name] for name in ("totp_last_step", "totp_failures", "locked", "refusals", "hermes_seen",
                                             "outbox_dropped")}
        kept["number"] = old["outbox_next"]  # hermes.json may be away for now, and Hermes still know what it sent
    except Refused:
        kept = _unsure(h)
    head = heartbeat_head(h.remote_out)
    if head is not None:
        anchors["heartbeat.json"] = head
    if not anchors:
        raise Refused("audit", "neither state.json nor heartbeat.json anchors audit.jsonl, so rows cut off its end would "
                               "not show. Put it, audit.key and state.json away by hand, then run init")
    log = h.folder / "audit.jsonl"
    last, problem = _walk(log, key, anchors)
    if problem:
        raise Refused("audit", f"{problem}. To start a new log, put this one, audit.key and state.json away by hand, then "
                               "run init")
    state, messages = _present(h, audit_head=_anchor(_last_row(log)), **kept)
    _finish(h, key, state, messages, "reset-state",
            f"inbox from {state['inbox_through'] + 1}, outbox from {state['outbox_next']}, after row {last}")
    acked = _ack(h, state)
    print("the state is new. " + ("resume and retry are locked: factory remote unlock" if state["locked"] else ""))
    if not acked:
        print("remote-out/heartbeat.json is missing, broken or open in another program, so Hermes was not told which files "
              "it may delete. `serve` writes a new one")
    if _too_full(h, state):
        print("There are still too many files in the inbox, so `serve` would find it flooded again. "
              + ("Hermes now deletes those it wrote: wait for that, and delete any others by hand," if acked
                 else "Delete them by hand") + " before you start `serve`")


def _too_full(h, state):
    """Whether `serve` would find the inbox flooded at its first tick, though `state` passes over what is there."""
    try:
        return inbox_names(h.remote_in / "in", state["inbox_skipped"])[1]
    except FileNotFoundError:  # Hermes has not made the folder yet
        return False


def _ack(h, state):
    """Put a new state's inbox_through in the heartbeat: Hermes deletes only what is acked there, and `serve`, which does
    not run now, may find too many files. The rest of it stays: its `at` is when `serve` last ticked. Whether that
    worked: by now the state is new, so no failure here may look like a reset that did not happen."""
    path = h.remote_out / "heartbeat.json"
    try:
        beat, _ = _read(path, dict)
        if beat is not None:
            write_json(path, {**beat, "acked_through": state["inbox_through"], "audit_head": state["audit_head"]})
        return beat is not None
    except (OSError, Refused):
        return False


def _verify(h):
    """audit verify: the log against its key and both anchors. Reads only, so it may run beside `serve`, which can write a
    row between a look at the anchors and one at the log, each time. So the rows after the anchor are no problem once a
    later anchor gets to where the log ended at first, and any other problem is believed when it stays."""
    key, end = read_audit_key(h.folder), None
    for left in reversed(range(5)):
        try:
            state, _ = _read(h.folder / "state.json", dict)
        except (OSError, Refused):
            state = None
        head = (state or {}).get("audit_head")
        last, problem = _walk(h.folder / "audit.jsonl", key, _anchors(head, heartbeat_head(h.remote_out)))
        if not problem:
            end = last if end is None else end
            if head["count"] >= end:
                return print(f"audit log: {head['count'] + 1} rows, every one in order and signed")
            problem = _goes_on(head)
        if left:
            time.sleep(0.3)
    raise Refused("audit", problem)


HOST = {"init": _init, "enroll": _enroll, "unlock": _unlock, "reset-state": _reset, "audit verify": _verify}


def _serve(h, actions, once, sleep):
    """serve: a tick every TICK seconds until the runner is no longer docker, or a signal, which lets the tick end."""
    service = Service(h.home, h.remote_in, h.remote_out, actions, h.clock)
    try:
        read_key(h.folder, "totp.key", TOTP_KEY)
    except Refused as e:
        print(f"factory remote serve: /resume and /retry are refused: {e.detail}. Stop this and run `factory remote "
              "enroll`", file=sys.stderr, flush=True)
    stop = []
    before = {sig: signal.signal(sig, lambda *_: stop.append(1)) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        while not stop:
            if not service.tick():
                raise Refused("runner", 'config.json no longer says "runner": "docker"')
            if once:
                return
            sleep(TICK)
    finally:
        for sig, handler in before.items():
            signal.signal(sig, handler)


def main(argv, home, remote_in=REMOTE_IN, remote_out=REMOTE_OUT, clock=_utc, actions=None, sleep=None):
    """`factory remote <command>`: its exit code. All need the docker runner. Each host command needs a person at a
    terminal, and all but `audit verify` need `serve` to be stopped. `serve` needs `actions`, its Actions."""
    command, serve = " ".join(argv), argv in (["serve"], ["serve", "--once"])
    if not serve and command not in HOST:
        print(USAGE, file=sys.stderr)
        return 2
    h = SimpleNamespace(home=Path(home), folder=Path(home) / "remote", remote_in=Path(remote_in),
                        remote_out=Path(remote_out), clock=clock, now=clock())
    try:
        if not serve and not (sys.stdin and sys.stdin.isatty()):
            raise Refused("no terminal", "this command is for a person at a terminal: docker compose exec -it control ...")
        if not _docker(_central(h.home)):
            raise Refused("runner", 'it needs "runner": "docker" in config.json: under any other, a job could read the keys')
        if command == "audit verify":
            _verify(h)
            return 0
        if command == "init":
            h.folder.mkdir(mode=0o700, exist_ok=True)
        with _alone(h.folder):
            if serve:
                _serve(h, actions, "--once" in argv, sleep or time.sleep)
            else:
                HOST[command](h)
        return 0
    except (OSError, ValueError) as e:  # Refused is a ValueError
        print(f"factory remote {command}: {e}", file=sys.stderr)
        return 1


# ---- Read commands ---------------------------------------------------------

ENDED = ("merged", "rejected")
MOVES_SHOWN = 3  # of a job's stage changes, the last ones, in /job


def _why(e):
    """What went wrong, without a path or a line of a file."""
    return e.detail if isinstance(e, Refused) else type(e).__name__


def _jobs(jobs):
    """{a job's id: its job.json, or None when that cannot be read}, in order, from a project's jobs folder."""
    found = {}
    for path in sorted(jobs.glob("*/job.json")):
        try:
            job = _read(path, dict)[0]
        except (OSError, Refused):
            found[path.parent.name] = None
            continue
        if job is not None:  # archived since the glob
            found[path.parent.name] = job
    return found


def find_job(jobs, given):
    """(the id, job.json) of the job that `given` names: an id, or an issue's number when only one job is of it."""
    if not given.isdigit():
        job = _read(jobs / given / "job.json", dict)[0]
        if job is None:
            raise Refused("no such job", "this project has no job with that id")
        return given, job
    found = [(name, job) for name, job in _jobs(jobs).items() if job and job.get("issue") == int(given)]
    if not found:
        raise Refused("no such job", "this project has no job of that issue")
    if len(found) > 1:  # `job` itself takes the first one
        raise Refused("which job", "there are several jobs of that issue, so give the id: "
                      + ", ".join(clean(name, JOB_LIMIT) for name, _ in found), LISTED)
    return found[0]


def _reading(work, at):
    """The last quota reading of a project, in words, at the time `at`."""
    try:
        status = _read(work / "quota-status.json", dict)[0]
    except (OSError, Refused) as e:
        return _why(e)
    said = ["the quota gate is blind"] if status and status.get("blind") else []
    for window in ("5h", "7d"):
        reading = (status or {}).get(window)
        if isinstance(reading, dict) and _number(reading.get("utilization")):
            reset = clean(reading.get("reset_at"), 40)
            said.append(f"{window} {reading['utilization']:.0%} used, {'resets' if reset > at else 'was reset'} at {reset}")
    return "; ".join(said) or "no reading"


def status_text(home, project, now):
    """/status of one project: whether it is paused, its jobs by stage, today's spend and the quota reading."""
    work, at, stages = home / "work" / project, now.strftime(TIME), {}
    jobs = _jobs(work / "jobs")
    for job in jobs.values():
        stage = clean(job.get("stage"), 40) if job else ""
        stages[stage] = stages.get(stage, 0) + 1
    unread = stages.pop("", 0)
    said = [f"{stage} {n}" for stage, n in sorted(stages.items())] + ([f"{unread} that cannot be read"] if unread else [])
    budget = (_read(home / "projects" / project / "config.json", dict)[0] or {}).get("daily_budget_usd")
    return "\n".join((f"{project}: {'paused' if (work / 'stop').exists() else 'not paused'}",
                      f"jobs: {', '.join(said) or 'no jobs'}",
                      f"spent today (UTC): ${_spent(work / 'jobs', at[:10]):.2f}"
                      + (f" of ${budget:.2f}" if _number(budget) else ""),
                      f"quota: {_reading(work, at)}"))


def jobs_text(home, project):
    """/jobs: the jobs that have not ended, one a line."""
    jobs = _jobs(home / "work" / project / "jobs")
    lines = [f"{clean(name, JOB_LIMIT)}: {_about(job.get('stage'), job) if job else 'job.json cannot be read'}"
             for name, job in jobs.items() if not job or job.get("stage") not in ENDED]
    ended = f"{len(jobs) - len(lines)} ended"
    shown = lines[:]
    while sum(len(line) + 1 for line in shown) > OUT_TEXT - 200:  # room for the first line and the last
        shown.pop()
    more = [f"and {len(lines) - len(shown)} more"] if len(shown) < len(lines) else []
    return "\n".join([f"{project}: {len(lines) or 'no'} open jobs, {ended}", *shown, *more])


def job_text(home, project, name, job):
    """/job: the job, and its last stage changes from events.jsonl."""
    jobs, moves = home / "work" / project / "jobs", []
    try:
        # ponytail: the whole file for each /job. Read it from the end if it grows past some megabytes.
        lines = (jobs / "events.jsonl").read_bytes().split(b"\n")
    except FileNotFoundError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and "type" not in row and row.get("job") == name:
            moves.append(f"{clean(row.get('at'), 40)} {clean(row.get('from'), 40)} to {clean(row.get('to'), 40)}")
    return "\n".join([f"{project} {clean(name, JOB_LIMIT)}: {_about(job.get('stage'), job)}",
                      f"issue #{clean(job.get('issue'), 20)}", *moves[-MOVES_SHOWN:]])


# ---- Commands that act -----------------------------------------------------

RESTING = ("merged", "rejected", "needs-info", "needs-human")  # `job stop` refuses a job in one of these
REMOTE_STOP_WHY = "Stopped by the operator from Telegram."
PAUSED = "Paused by the operator from Telegram.\n"  # what the stop file says
PAUSE_SAID = "`factory loop` ends after its current run, and running checks are cancelled."
RESUME_SAID = "The stop file is removed, but no loop is started: that is `factory loop`, at the desk."
CHANGED = "changed", "it is not what that approval was for any more, so nothing was done. Send the command again"


def is_paused(home, project):
    return (home / "work" / project / "stop").exists()


def switch(home, project, action, approval, approve):
    """"pause" or "resume" a project: make or remove its stop file, as the dashboard's run_loop does. `approval` is of
    whether the file is there. `approve` is proc.approved(), which checks that against what is now and logs the check
    in the project's events.jsonl. Resuming does not start a loop."""
    stop, shown = home / "work" / project / "stop", {"paused": is_paused(home, project)}
    if shown["paused"] == (action == "pause"):
        raise Refused("no change", f"{project} is {'already' if shown['paused'] else 'not'} paused")
    if not approve(stop.parent / "jobs", action, project, shown, approval):
        raise Refused(*CHANGED)
    if action == "pause":
        stop.write_text(PAUSED, encoding="utf-8", newline="\n")
    else:
        stop.unlink()


def _lists(*named):
    return "; ".join(f"{name}: {', '.join(items)}" for name, items in named if items)


def _refusal(e):
    """An exception as a Refused. Not its text, which could quote a path, or the message, which can hold a code."""
    return e if isinstance(e, Refused) else Refused("failed", type(e).__name__)


def _asked(entry):
    """A pending request as the operator typed it."""
    return " ".join(filter(None, (f"/{entry['command']}", entry["project"], entry["job"])))


# ---- The service -----------------------------------------------------------

TICK, SCAN_EVERY = 2, 30  # seconds
AHEAD = timedelta(minutes=1)  # how far ahead of this clock Hermes's may be
INBOX_PER_TICK, INBOX_FULL = 20, 500  # envelopes a tick, and files in the inbox that are too many
GAP_WAIT = 60  # seconds a missing envelope is waited for
GAPS_KEPT = 100  # ponytail: a file that comes later than this many gaps after its own is passed over without a row
# Left out of the audit row's hash of a message: every digit but an approval's. With the rest of the text known, a million
# tries would give a one-time code back, and one that was typed wrong (871 246) is still good.
DIGITS = re.compile(r"(?<!\S)([0-9a-f]{16})(?!\S)|\d+")


class Actions(NamedTuple):
    """What a command does to the engine, given by whoever starts the service. `job` and `stop` run a fixed argument list,
    never a shell string, end it after 60 seconds, and return (its exit code, its output)."""
    job: Callable  # job(project, "retry", job[, approval]): `factory job <project> retry <job> [<approval>]`
    stop: Callable  # stop(project, job, why): `factory job <project> stop <job>` with `why` on stdin
    approve: Callable  # approve(jobs, action, target, shown, approval): proc.approved()


class Service:
    """`remote serve`: one tick() after another, over the state in <home>/remote and the two drop folders. Only one may
    run at a time. `clock` gives the time in UTC. Raises Refused when the state, the key or the log is not in order."""

    def __init__(self, home, remote_in, remote_out, actions, clock=_utc):
        self.home, self.remote_in, self.remote_out, self.clock = Path(home), Path(remote_in), Path(remote_out), clock
        self.folder, self.outbox, self.actions = self.home / "remote", self.remote_out / "out", actions
        self.log = self.folder / "audit.jsonl"
        self.key = read_audit_key(self.folder)
        self.state = load_state(self.folder)
        problem = audit_verify(self.log, self.key, self.state["audit_head"], heartbeat_head(self.remote_out))
        if problem:
            raise Refused("audit", f"{problem}. See `factory remote audit verify`")
        self.saved = None  # state.json as last written
        self.config, self.scan = None, None  # this tick's remote_config(), and the heartbeat's scan field
        self.opted = set()  # the listed projects that take no commands
        self.scanned, self.flags = None, None  # when the last scan was, and FLAGS as it saw them
        self.told, self.strays = set(), set()  # problems with the settings, and inbox files not in order, in the log

    def at(self):
        return self.clock().strftime(TIME)

    def save(self):
        now = json.dumps(self.state)
        if now != self.saved:
            write_json(self.folder / "state.json", self.state)
            self.saved = now

    def audit(self, **row):
        audit_append(self.log, self.key, self.state, row, self.clock())
        self.save()  # at once: a log that goes on after its anchor does not verify

    def post(self, message, reply_to=None):
        outbox_put(self.outbox, self.state, message, self.at(), reply_to)

    def tick(self):
        """Read the settings again, act on them, and say in the heartbeat how it stands. False when this must end: the
        runner is not docker."""
        mode = self.configure()
        self.tidy()
        if mode == "ok":
            if not self.state["flooded"]:
                self.inbox()
            self.watch()
            if self.state["flooded"]:
                mode = "flooded"
        self.cap()
        audit_hour(self.log, self.key, self.state, self.clock())
        self.save()  # at once, as in audit()
        self.beat(mode)
        return mode != "runner-local"

    def configure(self):
        """The heartbeat's `state` that the central config.json asks for. Anything but "ok" acts on nothing."""
        self.config = None
        try:
            central = _central(self.home)
            if not _docker(central):
                return "runner-local"
            self.config = remote_config(central)
        except Refused as e:
            self.tell(e.detail)
            return "config-invalid"
        if not self.config["enabled"]:
            self.tell("remote.enabled is false")
            return "disabled"
        self.opted = set()
        for project in self.config["projects"]:
            try:
                config, _ = _read(self.home / "projects" / project / "config.json", dict)
                if config is None:
                    raise Refused("config", "config.json is missing")
                if opted_out(config):
                    self.opted.add(project)
            except (OSError, Refused) as e:  # it may have opted out, so it takes no command
                self.opted.add(project)
                self.tell(f"{project} takes no commands: {_why(e)}")
        return "ok"

    def tell(self, problem):
        """A problem with the settings, once in the audit log."""
        if problem not in self.told:
            self.told.add(problem)
            self.audit(step="config", decision="refused", reason=problem)

    def tidy(self):
        """Take what Hermes says of itself: delete the messages it has sent and number the next one above them. When it
        sends again after messages were dropped, say how many, before any other message."""
        state, seen = self.state, self.state["hermes_seen"] or {"at": None, "sent_through": 0}
        try:
            hermes = read_hermes(self.remote_in)
        except (OSError, Refused):  # its age in status.json shows that it is not seen
            hermes = None
        state["outbox_next"] = outbox_next(self.outbox, hermes, state["outbox_next"])
        if hermes is None:
            return
        for seq in outbox_seqs(self.outbox):
            if seq <= hermes["sent_through"]:
                _delete(self.outbox / f"{seq}.json")
        if state["outbox_dropped"] and hermes["sent_through"] > seen["sent_through"]:
            self.post(_notice(f"{state['outbox_dropped']} message(s) were dropped, as Hermes sent nothing for a long time"))
            state["outbox_dropped"] = 0
        ahead = hermes["at"] > (self.clock() + AHEAD).strftime(TIME)  # else a dead Hermes could look alive for ever
        state["hermes_seen"] = {"at": seen["at"] if ahead else hermes["at"], "sent_through": hermes["sent_through"]}

    def refuse(self, refusal, row):
        audit_refused(self.log, self.key, self.state, refusal, row, self.clock())
        self.save()

    def waiting(self):
        """The numbers of the envelopes that are not handled yet, in order. Too many files at once is a flood: then
        nothing is read until the host resets the state."""
        folder = self.remote_in / "in"
        try:
            if folder.is_symlink():
                raise NotADirectoryError
            names, flood = inbox_names(folder, self.state["inbox_skipped"])
        except FileNotFoundError:  # Hermes has not made it yet
            return []
        except OSError as e:  # Hermes owns the folder, and must not be able to end the watchdog with it
            self.tell(f"the inbox cannot be read ({type(e).__name__})")
            return []
        if flood:
            self.state["flooded"] = True
            self.audit(decision="flooded", reason=f"more than {INBOX_FULL} files in the inbox")
            return []
        self.strays.intersection_update(names)
        for name in names:
            seq, wrong = inbox_seq(name), None
            if not INBOX_NAME.fullmatch(name):  # 007.json has no place in the order
                seq, wrong = None, "not an inbox file name"
            elif any(first <= seq <= last for first, last in self.state["inbox_gaps"]):
                wrong = "it came after its number was skipped"
            if wrong and name not in self.strays:
                self.strays.add(name)
                self.refuse(Refused("malformed", f"inbox file {name[:40]!r}: {wrong}"), {"inbox_seq": seq})
        seqs = [int(name[:-5]) for name in names if INBOX_NAME.fullmatch(name)]
        return sorted(seq for seq in seqs if seq > self.state["inbox_through"])

    def inbox(self):
        """Handle the envelopes that wait, in order. One that is missing is waited for and then skipped: a command that
        never came is a command not run."""
        began = self.clock()
        for seq in self.waiting()[:INBOX_PER_TICK]:
            due, now = self.state["inbox_through"] + 1, self.clock()
            if (now - began).total_seconds() >= SCAN_EVERY:  # slow commands: the settings and the watchdog come first
                return
            if seq != due:
                wait, waited = self.state["inbox_missing"], -1
                if wait and wait["seq"] == due:
                    waited = (now.replace(tzinfo=None) - datetime.strptime(wait["since"], TIME)).total_seconds()
                if waited < 0:  # the wait starts now, or again when the clock was set back. A restart goes on with it
                    self.state["inbox_missing"] = {"seq": due, "since": now.strftime(TIME)}
                if waited < GAP_WAIT:
                    return
                self.state["inbox_through"] = seq - 1
                self.state["inbox_gaps"] = [*self.state["inbox_gaps"], [due, seq - 1]][-GAPS_KEPT:]
                self.audit(decision="gap", reason=f"inbox files {due} to {seq - 1} never came")
            self.handle(seq)
            self.beat("ok")  # an engine command may take a minute

    def handle(self, seq):
        """One envelope, from its file to the reply. Whatever it holds, the service goes on with the next one: only a log
        or a state that cannot be written stops it."""
        row, refusal = {"inbox_seq": seq}, None
        through, self.state["inbox_through"] = self.state["inbox_through"], seq
        try:
            envelope = read_envelope(self.remote_in / "in", f"{seq}.json", through)
            text = DIGITS.sub(lambda found: found[1] or "<code>", envelope["text"])
            row.update({"from": envelope["from"], "chat": envelope["chat"],
                        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()})
            check_sender(envelope, self.config)
            sent = datetime.strptime(envelope["at"], TIME).replace(tzinfo=timezone.utc)
            if abs(self.clock() - sent) > timedelta(minutes=self.config["confirm_minutes"]):
                raise Refused("expired", f"it is from {envelope['at']}; send it again")
            command = parse(envelope["text"], self.config, self.opted)
            row.update({"command": command.name, "class": command.cls, "project": command.project, "job": command.job,
                        "approval": command.approval})
            done, reply = self.run(command, row)
        except Exception as e:
            refusal = _refusal(e)
        if refusal:
            self.refuse(refusal, row)
            reply = None if refusal.reason in SILENT else f"refused: {refusal}"
        else:
            self.audit(**row, **done)
        if reply:
            self.post({"kind": "reply", "severity": None, "key": None, "text": reply}, seq)
            self.save()

    def run(self, command, row):
        """Do what a command says: (the fields its audit row gets beside `row`, the reply). What it puts in `row` is
        there in a refusal's row too."""
        self.expire()
        if command.cls == "read":
            row["step"] = "read"
            return {"decision": "ran"}, self.read(command, row)
        if command.name == "ok":
            row["step"] = "confirm"
            return self.confirm(command, row)
        if command.name == "cancel":
            row["step"] = "cancel"
            entry = self.waiting_for(command.approval, row)
            del self.state["pending"][command.approval]
            return {"decision": "ran"}, f"cancelled: {_asked(entry)}"
        row["step"] = "preview"
        return self.preview(command, row)

    def preview(self, command, row):
        """Say what a command will do, and keep it as a request that waits for its /ok."""
        project, job, minutes = command.project, None, self.config["confirm_minutes"]
        if command.cls == "loosen":
            self.may_loosen()
            for approval, waits in self.state["pending"].items():
                if waits["class"] == "loosen":  # so one code lets through one command at most
                    raise Refused("one at a time", f"/ok or /cancel {approval} first: {_asked(waits)} waits for its code")
        if command.job:
            row["job"] = job = find_job(self.jobs(project), command.job)[0]
        if command.name == "retry":
            shown, approval, will = None, *self.look_retry(row, project, job)
        else:
            what, will = self.look(command.name, project, job)
            shown, approval = what[2], proc.approval(*what)
        will = _cut(will, OUT_TEXT - 800)  # the /ok line comes after it in the same message
        row["approval"] = approval
        entry = {"command": command.name, "project": project, "job": job, "shown": shown, "class": command.cls,
                 "expires": (self.clock() + timedelta(minutes=minutes)).strftime(TIME), "inbox_seq": row["inbox_seq"]}
        there = self.state["pending"].get(approval)
        if there and _asked(there) != _asked(entry):  # an approval is of the job, not of its project
            raise Refused("same approval", f"/ok or /cancel {approval} first: {_asked(there)} waits with the same approval")
        self.state["pending"][approval] = entry
        return {"decision": "previewed"}, (
            f"{_asked(entry)}: {will}\nTo confirm, send this (it is good for {minutes} min):\n/ok {approval}"
            + (" <code>, with the code from your authenticator app" if command.cls == "loosen" else ""))

    def may_loosen(self):
        """The key of the one-time codes, refused while `resume` and `retry` are locked or without it."""
        if self.state["locked"] is not False:
            raise Refused("locked", FLAGS["locked"][1])
        return read_key(self.folder, "totp.key", TOTP_KEY)

    def look_retry(self, row, project, job):
        """(the approval, what will happen) from `job retry`'s own preview: only it knows the head the approval is of."""
        output = self.engine(row, self.actions.job, project, "retry", job)
        found = re.search(rf"job retry {re.escape(job)} ([0-9a-f]{{16}})\s*$", output)
        if not found:
            raise Refused("failed", "`job retry` printed no approval")
        return found[1], " ".join(clean(line, 400) for line in output[:found.start()].splitlines()).strip()

    def spend(self, code, row):
        """Check the one-time code of a loosen command. A good one is spent, and saved as spent, before anything runs."""
        key = self.may_loosen()
        if code is None:
            raise Refused("no code", "send /ok, the approval and the 6 digits from your authenticator app")
        row["totp"] = said = check_totp(self.state, key, code, self.clock())
        self.save()
        if self.state["locked"]:
            raise Refused("wrong code", f"one too many: {FLAGS['locked'][1]}")
        if said == "replay":
            raise Refused("code used", "wait for the next one, and send /ok again")
        if said != "ok":
            raise Refused("wrong code", "it is not the code of this moment")

    def look(self, name, project, job):
        """What a command is about now: (the action, target and `shown` that its approval is of, the same as the
        dashboard's, and what will happen). Refused when there is nothing to do."""
        if name == "stop":
            now = find_job(self.jobs(project), job)[1]
            shown = {"stage": now.get("stage"), "round": now.get("round"), "pr": now.get("pr")}
            if shown["stage"] in RESTING:
                raise Refused("no change", f"it is already {shown['stage']}")
            return ("stop", job, shown), f"{_about(shown['stage'], now)}. It goes to needs-human."
        if project != EVERY:
            shown = {"paused": is_paused(self.home, project)}
            if shown["paused"] == (name == "pause"):
                raise Refused("no change", f"{project} is {'already' if shown['paused'] else 'not'} paused")
            return (name, project, shown), PAUSE_SAID if name == "pause" else RESUME_SAID
        paused = {p: is_paused(self.home, p) for p in self.config["projects"] if p not in self.opted}
        already = "already paused", [p for p in paused if paused[p]]
        if all(paused.values()):  # so also when none takes commands: then it must not read as if all were paused
            raise Refused("no change", "nothing was paused. "
                          + (_lists(self.untouched(), already) or "no project is listed in remote.projects"), LISTED)
        return ("pause-all", EVERY, paused), _lists(
            self.untouched(), ("will pause", [p for p in paused if not paused[p]]), already) + f". {PAUSE_SAID}"

    def untouched(self):
        """The projects that `/pause all` leaves running, if they run, for _lists(). What may still run always comes
        first: a list that is too long loses its end."""
        return "not touched, takes no commands", sorted(self.opted)

    def confirm(self, command, row):
        """/ok: do what a request asked for, if it is still what was shown. The request is spent and has its row in the
        log before anything runs, so nothing runs twice or unseen."""
        approval, entry = command.approval, self.waiting_for(command.approval, row)
        name, project, job = entry["command"], entry["project"], entry["job"]
        row.update({"command": name, "class": entry["class"]})
        asked = parse(_asked(entry), self.config, self.opted)  # the settings may have changed since the preview
        if asked.cls != "tighten":
            self.spend(command.totp, row)  # with a wrong code the request still waits, until its time is over
        del self.state["pending"][approval]
        self.audit(**row, decision="confirmed")
        try:
            return self.act(name, project, job, approval, row)
        except Exception as e:  # a row for each, not a count of them: a confirmed row has its outcome after it
            refusal = _refusal(e)
            return {"decision": "refused", "reason": str(refusal)}, f"refused: {refusal}"

    def act(self, name, project, job, approval, row):
        """Run a confirmed command: what run() returns."""
        if name == "stop":
            what, _ = self.look(name, project, job)
            if not self.actions.approve(self.jobs(project), *what, approval):
                raise Refused(*CHANGED)
            output = self.engine(row, self.actions.stop, project, job, REMOTE_STOP_WHY)
        elif name == "retry":  # `job retry` checks the approval and logs that itself
            output = self.engine(row, self.actions.job, project, "retry", job, approval)
        elif project == EVERY:
            said = self.pause_all(approval)
            return {"decision": "ran", "reason": _cut(said, LISTED)}, said
        else:
            switch(self.home, project, name, approval, self.actions.approve)
            return {"decision": "ran"}, f"{project}: " + ("paused" if name == "pause" else f"resumed. {RESUME_SAID}")
        return {"decision": "ran"}, f"/{name} {project} {job}: exit 0. {clean(output)}"

    def engine(self, row, action, *args):
        """Run one of the engine's commands: what it printed. Its exit code goes in the row."""
        try:
            code, output = action(*args)
            row["exit"], output = int(code), str(output)
        except Exception as e:  # its text could hold a path
            raise Refused("failed", f"{type(e).__name__}. It may have taken effect all the same: look with /job") from None
        if row["exit"]:
            raise Refused("failed", f"exit {row['exit']}: {clean(output)}")
        return output

    def pause_all(self, approval):
        """Pause every project that takes commands and is not paused, each with its own approval in its own events.jsonl:
        what was done, in words."""
        what, _ = self.look("pause", EVERY, None)
        if proc.approval(*what) != approval:
            raise Refused(*CHANGED)
        done, failed = [], []
        for project in [p for p, paused in what[2].items() if not paused]:
            try:
                switch(self.home, project, "pause", proc.approval("pause", project, {"paused": False}), self.actions.approve)
                done.append(project)
            except Exception as e:  # whatever is wrong with one project, the others are still paused
                failed.append(f"{project} ({_why(e)})")
        said = _lists(("failed", failed), self.untouched(), ("paused", done),
                      ("skipped", [p for p, paused in what[2].items() if paused]))
        if not done:
            raise Refused("failed", said, LISTED)
        return said

    def read(self, command, row):
        if command.name == "jobs":
            return jobs_text(self.home, command.project)
        if command.name == "job":
            row["job"], job = find_job(self.jobs(command.project), command.job)
            return job_text(self.home, command.project, row["job"], job)
        return "\n\n".join(f"{project}: takes no commands, by its own config.json" if project in self.opted
                           else status_text(self.home, project, self.clock())
                           for project in ([command.project] if command.project else self.config["projects"])
                           ) or "no project is listed in remote.projects"

    def jobs(self, project):
        return self.home / "work" / project / "jobs"

    def expire(self):
        """Drop the requests that were not confirmed in time, so that an old one does not hold a place. One whose end is
        further away than confirm_minutes is from before the clock was set back, or that setting lowered: it ends too."""
        most, now = timedelta(minutes=self.config["confirm_minutes"]), self.clock().replace(tzinfo=None)
        self.state["pending"] = {
            approval: entry for approval, entry in self.state["pending"].items()
            if timedelta(0) <= datetime.strptime(entry["expires"], TIME) - now <= most}

    def waiting_for(self, approval, row):
        """The request that `approval` is of, which `row` then names."""
        entry = self.state["pending"].get(approval)
        if entry is None:
            raise Refused("expired", "nothing waits for this approval. If it is an old one, send the command again")
        row.update(project=entry["project"], job=entry["job"])
        return entry

    def cap(self):
        for seq in outbox_seqs(self.outbox)[:-OUTBOX_KEEP]:
            self.state["outbox_dropped"] += _delete(self.outbox / f"{seq}.json")

    def watch(self):
        """The watchdog's scan, every SCAN_EVERY seconds and at once when a flag of the state turned."""
        now, flags = self.clock(), [self.state[flag] for flag in FLAGS]
        if (self.scanned and flags == self.flags
                and 0 <= (now - self.scanned).total_seconds() < SCAN_EVERY):  # not 0 <=: the clock was set back
            return
        try:
            messages, state, result = scan(self.home, self.state, now)
        except (OSError, ValueError):  # config.json changed since this tick read it: the next tick says what is wrong
            return
        # The messages first, the state after them: a stop in between sends them again, which beats losing one.
        self.state, self.scan, self.scanned, self.flags = state, result, now, flags
        for message in messages:
            self.post(message)

    def beat(self, mode):
        """heartbeat.json for Hermes and status.json for the dashboard. After save(): Hermes deletes what is acked."""
        state, now = self.state, self.clock()
        locked, seen = state["locked"], state["hermes_seen"] or {"at": None}
        write_json(self.remote_out / "heartbeat.json", {
            "v": 1, "at": self.at(), "hsf": proc.hsf(), "state": mode, "acked_through": state["inbox_through"],
            "locked": locked, "scan": self.scan, "audit_head": state["audit_head"]}, sync=False)
        age = seen["at"] and max(0, int((now.replace(tzinfo=None) - datetime.strptime(seen["at"], TIME)).total_seconds()))
        last = _last_row(self.log) or {}
        write_json(self.folder / "status.json", {
            "v": 1, "at": self.at(), "enabled": bool(self.config and self.config["enabled"]), "locked": locked,
            "hermes_at": seen["at"], "hermes_age_s": age,
            "last_audit": {key: last.get(key) for key in ("at", "command", "decision")}, "state": mode}, sync=False)
