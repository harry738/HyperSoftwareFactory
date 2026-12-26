"""Remote operations, the parts that decide: reference/design/rm017-remote-ops.md (RM-096, RM-067). A library: nothing
here listens, serves, starts a process or writes under work/.

  inbox_seq(name)                     the number of an inbox file, or None for a name that is not one
  read_envelope(folder, name, through)  one inbox envelope, checked field by field, from a file that is not a link
  check_sender(envelope, config)      refuses an envelope that is not from the operator's private chat
  remote_config(central)              the central config.json's `remote` block, checked, with its defaults
  opted_out(project_config)           whether a project's config.json turns remote commands off for it
  parse(text, config, opted_out)      a message's text as a Command

Everything in the inbox is untrusted: the process that writes it talks to Telegram. What is not exactly right raises
Refused, whose `reason` is a fixed name. A detail never repeats an argument, which could be a one-time code.
"""

import json
import re
from datetime import datetime
from typing import NamedTuple

import proc  # helpers shared by the factory scripts, factory/bin/proc.py


class Refused(ValueError):
    """Something this module will not act on: a fixed `reason`, and a `detail` for the operator and the audit log."""

    def __init__(self, reason, detail):
        self.reason, self.detail = reason, detail[:200]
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
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%dT%H:%M:%SZ") == text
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
ARGUMENTS = {"job": ("bad job id", r"[0-9]{1,20}(-[a-z0-9-]{1,80})?", "a job id such as 004-dark-mode, or an issue number"),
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
