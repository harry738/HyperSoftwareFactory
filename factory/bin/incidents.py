"""The incident loop's files (RM-073 slices 2 and 5, RM-095 slice 7): reference/design/rm095-sre.md, sections 4.2 to 4.4,
4.6 and 6.

The rules are incident.py's; this is the side that reads and writes. Nothing calls it yet. A ValueError is a refusal: it
names the reason, and what it was about is as it was.

  settings(central, project) -> dict           the `incidents` block in force, from the two config.json objects
  drop(home, project, source, stream) -> str   put one alert, read from a binary stream, in the inbox; its file name
  ingest(home, project, summarise, isolated, gh) -> list
      turn waiting alerts into incidents, close the ones that ended and file the new ones' issues, under the caller's
      work/<project>/run.lock; what happened, a line each. When no summariser may start, or the module cannot write a
      file, it takes no more alerts, closes and files all the same, and then raises: the ValueError has "the ingest
      stopped: ..." and those lines. The three functions are the caller's:
        summarise(name, raw) -> the summary object the summariser gave for the alert at the path raw. It raises
                                NotStarted when no run may start (budget, quota), ValueError for output that cannot be
                                trusted (not JSON, tools were offered), and anything else for a run that failed
        isolated() -> None when the summariser's container passed its isolation check, else why not
        gh(*args) -> what `gh <args>` printed, run in the project's repo; it raises when gh fails
  listing(home, project) -> list               the incidents that are open, held or lately refused, and the rollback
                                               requests nobody has answered, a line each
  dismiss(home, project, name, gh, given=None) -> list
      without an approval, what dismissing the incident would do and the approval it takes; with it, do it

<home>/incidents/<project>/ holds inbox/<source>/, processed/, refused/ and envelopes/<incident>/. It is not under work/,
the only volume a job container mounts. work/<project>/incidents.json is the state: only this module writes it, under
incidents.lock (state()). Each decision is a row with "type": "incident" in the project's jobs/events.jsonl.
"""

import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

import archive
import incident
import proc

PER_INGEST = 10  # inbox files one ingest looks at
SUMMARY_TRIES = 3  # summariser runs that may fail before an incident is refused
INBOX_LIMIT = 1000  # files in inbox/, and in refused/: past it `drop` refuses, or keeps no copy, so no flood fills the disk
REPLACE_WAIT = 5  # seconds. Windows: how long a file another program has open is waited for
NAME = re.compile(r"[0-9]{20}-[0-9a-f]{8}\.txt")  # an alert's file name, made here: a name from outside is never kept
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # every control character but newline and tab
STAMP = "%Y-%m-%dT%H:%M:%SZ"
OPEN = ("received", "held", "filing", "filed")
STATUSES = (*OPEN, "refused", "duplicate", "dismissed", "closed")
OUTCOMES = ("fixed", "rejected", "not-reproduced", "abandoned", "rolled-back")  # of a closed incident
# One incident's row. received: it has an envelope and no summary yet; duplicate: its summary matched duplicate_of.
ROW = {"status": "received", "fingerprint": None, "raw_sha256": None, "norm_sha256": None, "source": None,
       "environment": None, "service": None, "severity": None, "first_received": None, "last_received": None,
       "occurrences": 1, "summariser_runs": 0, "nonce": None, "body_sha256": None, "filed_at": None, "issue": None,
       "job": None, "recurrence_of": None, "duplicate_of": None, "rollback_request": None, "closed": None,
       "outcome": None, "root_cause": None, "problems": []}


class NotStarted(Exception):
    """summarise raises it when no summariser may start now. Nothing ran, so it counts as no try and no summary."""


# ---- Config ----------------------------------------------------------------

DEFAULTS = {
    "enabled": False, "auto_queue": False, "allow_local": False,
    "max_open": 1, "max_new_per_day": 3, "max_summaries_per_day": 20, "max_alert_bytes": 65536,
    "dedup_days": 7, "dismiss_days": 30,
    "sources": {},
    "test_paths": ["tests/**", "test/**", "**/test_*.py", "**/*_test.py", "**/*_test.go", "**/*.test.js", "**/*.test.ts"],
    "test_config_paths": ["**/conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", "package.json",
                          "jest.config.*", "vitest.config.*", "**/fixtures/**", "**/testdata/**"],
    # --tb=native and --rootdir=.: without them incident.py's verdicts find no frame, or no test of ours, in a report
    "runner": "python -m pytest -p no:cacheprovider --tb=native --rootdir=. -o junit_family=xunit1 "
              "--junitxml={report} -- {tests}",
    "frame_pattern": r'File "([^"]+)", line (\d+)',
    "error_markers": ["ERROR collecting", "ImportError while importing"],
    "require_signature_match": True,
    "severity_rules": [{"if": {"environment": "production"}, "severity": "critical"}],
    "rollback": {"when": [{"environment": "production", "severity": "critical"}], "execute": False},
}


def _flag(value):
    return None if type(value) is bool else "use true or false"


def _whole(low, high):
    return lambda v: None if type(v) is int and low <= v <= high else f"give it as a whole number from {low} to {high}"


def _texts(value):
    ok = isinstance(value, list) and value and all(isinstance(v, str) and v for v in value)
    return None if ok else "give it as a list of at least one text, none of them empty"


def _runner(value):
    try:
        incident.render_repro(value if isinstance(value, str) else "", ["tests/test_x.py"])
    except ValueError as e:
        return str(e)
    return None


def _source_name(name):
    # Windows: a file in a folder with a device's name cannot be written there. Refused on every system, as one rule
    return (isinstance(name, str) and len(name) <= 100 and re.fullmatch(proc.PROJECT_NAME, name) is not None
            and not re.fullmatch(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?", name, re.I))


def _sources(value):
    if not isinstance(value, dict):
        return "give them as an object"
    for name, about in value.items():
        if not _source_name(name):
            return f"{name!r} is not a plain folder name"
        env = about.get("environment") if isinstance(about, dict) and set(about) == {"environment"} else None
        # what incident.issue_body takes, so that an alert's issue cannot fail on it later
        if not (isinstance(env, str) and re.fullmatch(r"[^`]{1,100}", env) and env.isprintable()):
            return f"{name!r}: give it an environment, 1 to 100 printable characters with no backtick, and nothing else"
    return None


def _rollback(value):
    if not (isinstance(value, dict) and set(value) <= {"when", "execute"}):
        return "give it as an object with when and execute, and nothing else"
    if value.get("execute", False) is not False:
        return "execute: rollback execution needs RM-071; use false"
    return incident.rollback_when_problem(value.get("when", []))


# Each setting's check: why a value is invalid, or None.
CHECKS = {
    "enabled": _flag, "auto_queue": _flag, "allow_local": _flag, "require_signature_match": _flag,
    "max_open": _whole(0, 100), "max_new_per_day": _whole(0, 1000), "max_summaries_per_day": _whole(0, 1000),
    "max_alert_bytes": _whole(1, 2**20), "dedup_days": _whole(1, 3650), "dismiss_days": _whole(1, 3650),
    "test_paths": _texts, "test_config_paths": _texts, "error_markers": _texts, "sources": _sources, "runner": _runner,
    "frame_pattern": incident.frame_pattern_problem, "severity_rules": incident.severity_rules_problem,
    "rollback": _rollback,
}
CENTRAL_ONLY = ("allow_local", "severity_rules", "test_config_paths")  # and rollback.when


def settings(central, project):
    """The incidents block in force: the central one over DEFAULTS, tightened by the project's. A project value that
    is looser than the centre's does not count; one the design keeps out of a project is a ValueError, as is any
    invalid value in either."""
    blocks = []
    for which, config in (("central ", central), ("", project)):
        block = config.get("incidents", {})
        if not isinstance(block, dict):
            raise ValueError(f"{which}incidents: give it as an object")
        for key, value in block.items():
            if key not in CHECKS:
                raise ValueError(f"{which}incidents.{key}: unknown setting; it may set {', '.join(CHECKS)}")
            if why := CHECKS[key](value):
                raise ValueError(f"{which}incidents.{key}: {why}")
            if not which and (key in CENTRAL_ONLY or key == "rollback" and "when" in value):
                raise ValueError(f"incidents.{key}: only the central config.json may set it")
        blocks.append(block)
    top, mine = {**DEFAULTS, **blocks[0]}, blocks[1]
    out = {**top, "rollback": {**DEFAULTS["rollback"], **top["rollback"]}}
    for key in ("enabled", "auto_queue"):  # off unless both say on
        out[key] = top[key] and mine.get(key, False)
    for key in ("max_open", "max_new_per_day", "max_summaries_per_day", "max_alert_bytes"):
        out[key] = min(top[key], mine.get(key, top[key]))
    for key in ("dedup_days", "dismiss_days", "require_signature_match"):  # a longer window files less; True is over False
        out[key] = max(top[key], mine.get(key, top[key]))
    for key in ("runner", "frame_pattern", "test_paths"):
        out[key] = mine.get(key, top[key])
    if extra := [p for p in out["test_paths"] if p not in top["test_paths"]]:
        raise ValueError(f"incidents.test_paths: {extra[0]!r} is not one of the central patterns")
    out["error_markers"] = list(dict.fromkeys(top["error_markers"] + mine.get("error_markers", [])))
    sources = {**mine.get("sources", {}), **top["sources"]}
    for name, about in mine.get("sources", {}).items():
        if sources[name] != about:
            raise ValueError(f"incidents.sources: {name!r} has another environment in the central config.json")
    # Windows: one folder answers to every case of its name, so its own spelling may be another drop's mistake. A
    # source is in lower case from here on: in this list, in the rules and in an incident's row
    out["sources"] = {name.lower(): about for name, about in sources.items()}
    if len(out["sources"]) < len(sources):
        raise ValueError("incidents.sources: two of the names differ only in case")
    out["severity_rules"] = [{**rule, "if": _lower_source("severity_rules", rule["if"])} for rule in out["severity_rules"]]
    out["rollback"]["when"] = [_lower_source("rollback.when", cond) for cond in out["rollback"]["when"]]
    return out


def _lower_source(key, cond):
    """A rule's condition as settings() gives it. ValueError for a source no alert can have: it would never match."""
    if "source" not in cond:
        return cond
    if not _source_name(cond["source"]):
        raise ValueError(f"central incidents.{key}: source: {cond['source'][:100]!r} is not a plain folder name")
    return {**cond, "source": cond["source"].lower()}


def _config(path):
    try:
        return proc.json_object(path)
    except RecursionError:
        raise ValueError(f"{path} cannot be read: it is nested too deep") from None


class Project:
    """One project's folders and its settings, read and checked now. ValueError when there is no such project."""

    def __init__(self, home, name):
        if not re.fullmatch(proc.PROJECT_NAME, name):  # so it cannot point outside the home
            raise ValueError(f"{name!r} is not a project name: {proc.PROJECT_NAME_RULE}")
        self.home, self.name = Path(home), name
        conf = self.home / "projects" / name / "config.json"
        if not conf.is_file():
            raise ValueError(f"there is no project {name}; onboard it first")
        self.folder = self.home / "incidents" / name
        self.work = self.home / "work" / name
        self.jobs = self.work / "jobs"
        self.central, self.config = _config(self.home / "config.json"), _config(conf)
        self.settings = settings(self.central, self.config)
        self.base = self.config.get("base_branch", "main")
        if not (isinstance(self.base, str) and self.base):
            raise ValueError("base_branch: give it as a branch's name")
        labels = self.config.get("labels", {})
        if not (isinstance(labels, dict)
                and all(isinstance(v, str) and v for k, v in labels.items() if k in ("incident", "queue"))):
            raise ValueError("labels: give them as an object, incident and queue each as a label's name")


# ---- Files -----------------------------------------------------------------


def _why(e):
    """What an OSError or a ValueError says, as the reason of a refusal."""
    return f"{e.filename}: {e.strerror}" if isinstance(e, OSError) and e.filename else str(e)


def _as_refusal(fn):
    """Let an OSError leave fn as the refusal this module promises, whichever of its files it was."""
    @wraps(fn)
    def run(*args, **kw):
        try:
            return fn(*args, **kw)
        except OSError as e:
            raise ValueError(_why(e)) from e
    return run


def _link(path):  # Windows: a junction is a link that is_symlink() does not see
    return os.path.islink(path) or getattr(os.path, "isjunction", lambda _: False)(path)


def _replace(path, to):
    """os.replace. Windows: that fails while another program has one of the two open, so it waits for that to end, and
    raises a ValueError when it does not."""
    until = time.monotonic() + REPLACE_WAIT
    while True:
        try:
            return os.replace(path, to)
        except PermissionError as e:
            if not proc.WINDOWS:
                raise
            if time.monotonic() > until:
                raise ValueError(f"cannot replace {to}: another program may have it open ({e.strerror})") from None
        time.sleep(0.02)


def _write(path, data):
    """Write data (bytes) at path whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        part.write_bytes(data)
        _replace(part, path)
    except (OSError, ValueError):  # a full disk must not fill the inbox with halves, which nothing takes out again
        part.unlink(missing_ok=True)
        raise


def _read_json(path):
    """The JSON value in the file at path; a ValueError when there is none, whatever the reason."""
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError) as e:  # RecursionError: a file of nothing but "["
        raise ValueError(f"{path} cannot be read: {_plain(e)}") from None


def _json(data):
    return (json.dumps(data, indent=2) + "\n").encode()


def _stamp(now):
    return now.strftime(STAMP)


def _new_name():
    return f"{time.time_ns():020d}-{secrets.token_hex(4)}.txt"  # in name order, the oldest first


def _like(pattern):
    return lambda v: isinstance(v, str) and re.fullmatch(pattern, v) is not None


def _count(low):
    return lambda v: _whole(low, 10**9)(v) is None


def _is_stamp(value):
    try:
        return _stamp(datetime.strptime(value, STAMP)) == value
    except (TypeError, ValueError):
        return False


INCIDENT, LAST_ID = r"inc-[0-9]{4,9}", 10**9 - 1
# What each value of a row is, or null unless it is in ALWAYS.
VALUES = {
    "status": lambda v: v in STATUSES, "severity": lambda v: v in incident.SEVERITIES,
    "occurrences": _count(1), "summariser_runs": _count(0), "issue": _count(1), "nonce": _like(r"[0-9a-f]{32}"),
    "problems": lambda v: isinstance(v, list) and all(isinstance(p, str) for p in v),
    **dict.fromkeys(("fingerprint", "raw_sha256", "norm_sha256", "body_sha256"), _like(r"[0-9a-f]{64}")),
    **dict.fromkeys(("first_received", "last_received", "filed_at", "rollback_request", "closed"), _is_stamp),
    **dict.fromkeys(("source", "environment", "service", "job", "outcome", "root_cause"), _like(r"(?s:.+)")),
    **dict.fromkeys(("recurrence_of", "duplicate_of"), _like(INCIDENT)),
}
ALWAYS = ("status", "raw_sha256", "norm_sha256", "source", "environment", "first_received", "last_received", "occurrences",
          "summariser_runs", "problems")


# Exact keys, here and in _state_ok: a value nobody checks could be too deep to write back, or mean something to an engine
# that knows it. A newer engine that adds one gives the file a new version.
def _row_ok(row, rows):
    if not (isinstance(row, dict) and set(row) == set(ROW)
            and all(row[k] is None and k not in ALWAYS or ok(row[k]) for k, ok in VALUES.items())):
        return False
    if row["status"] == "duplicate":
        first = rows.get(row["duplicate_of"])
        return isinstance(first, dict) and first.get("status") != "duplicate"
    needs = {"filed": "issue", "closed": "closed", "dismissed": "closed"}.get(row["status"])
    return (needs is None or row[needs] is not None) and (row["status"] != "closed" or row["outcome"] in OUTCOMES)


def _state_ok(state):
    if not (isinstance(state, dict) and set(state) | {"counted"} == {"version", "incidents", "summaries_today", "counted"}):
        return False
    rows, today, counted = state["incidents"], state["summaries_today"], state.get("counted", {})
    return (state["version"] == 1 and isinstance(rows, dict)
            and all(re.fullmatch(INCIDENT, i) and _row_ok(row, rows) for i, row in rows.items())
            and isinstance(today, dict) and set(today) == {"date", "count"}
            and _like(r"|[0-9]{4}-[0-9]{2}-[0-9]{2}")(today["date"]) and _count(0)(today["count"])
            and isinstance(counted, dict) and all(map(_like(r"[0-9a-f]{64}"), counted.values())))


@contextmanager
def state(p):
    """The project's incidents.json, held under incidents.lock and saved when the block ends without an error. A file
    this engine cannot read is a ValueError and stays as it is: the operator fixes or restores it. So is a change that
    would make it one. "counted" has the inbox files that are on an incident and may not be out of the inbox yet, with
    the sha256 of what they said: none counts twice."""
    path = p.work / "incidents.json"
    p.work.mkdir(parents=True, exist_ok=True)
    with (p.work / "incidents.lock").open("w") as held:
        proc.lock(held)
        found = {"version": 1, "incidents": {}, "summaries_today": {"date": "", "count": 0}}
        if path.exists():
            try:
                found = _read_json(path)
            except ValueError:
                found = None
            if not _state_ok(found):
                raise ValueError(f"{path} is not an incidents.json this engine reads; fix or restore it")
        found.setdefault("counted", {})
        before = _json(found)
        yield found
        if _json(found) != before:
            if not _state_ok(found):
                raise ValueError(f"{path} stays as it was: this engine could not read it again after the change")
            _write(path, _json(found))


def _event(p, now, name, event, **more):
    """One row about the incident `name` (None for an alert that never became one) in the project's events.jsonl."""
    p.jobs.mkdir(parents=True, exist_ok=True)
    with (p.jobs / "events.lock").open("w") as held:  # the lock factory/bin/job takes for the same file
        proc.lock(held)
        with (p.jobs / "events.jsonl").open("a") as f:
            f.write(json.dumps({"at": _stamp(now), "type": "incident", "incident": name, "event": event, **more,
                                "hsf": proc.hsf()}) + "\n")


# ---- Drop ------------------------------------------------------------------


def _alert(data, limit):
    """An alert's text, its control characters replaced. ValueError for one that is refused."""
    if data is None or len(data) > limit:
        raise ValueError(f"not a plain file of at most {limit} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("not UTF-8 text") from None
    if not text.strip():
        raise ValueError("it is empty")
    return CONTROL.sub("\ufffd", text.replace("\r\n", "\n"))


@_as_refusal
def drop(home, project, source, stream, now=None):
    p, now = Project(home, project), now or datetime.now(timezone.utc)
    if not p.settings["enabled"]:
        raise ValueError(f"incidents are off for {project}: incidents.enabled is not true in both config.json files")
    source = "default" if source is None else source
    if not _source_name(source):
        raise ValueError(f"source {source[:100]!r} is not a plain folder name of at most 100 characters")
    inbox, refused, name, limit = p.folder / "inbox", p.folder / "refused", _new_name(), p.settings["max_alert_bytes"]
    data = stream.read(limit + 1) or b""
    try:
        if _link(inbox / source):
            raise ValueError(f"inbox/{source} is a link")
        if sum(1 for _ in inbox.glob("*/*")) >= INBOX_LIMIT:
            raise ValueError(f"the inbox is full: {INBOX_LIMIT} alerts are waiting")
        _alert(data, limit)
        _write(inbox / source / name, data)
        return name
    except (OSError, ValueError) as e:
        why, kept = _why(e), name
    try:
        if sum(1 for _ in refused.glob("*")) >= INBOX_LIMIT:
            raise ValueError(f"refused/ has {INBOX_LIMIT} files, look at them and empty it")
        _write(refused / name, data)
    except (OSError, ValueError) as e:
        why, kept = f"{why}; no copy is kept: {_why(e)}", None
    _event(p, now, None, "refused", source=source, file=kept, why=why)
    raise ValueError(f"alert refused: {why}")


# ---- Ingest ----------------------------------------------------------------


def _source(folder):
    """The source an inbox folder's name stands for. The name is not trusted: it may not have come through `drop`."""
    return folder.lower() if _source_name(folder) else "default"


def _waiting(p):
    """(source folder, path) of everything in the inbox, oldest first, with None for what is not in a source's folder;
    and a line for each folder that cannot be read."""
    found, unread = [], []
    for folder in (p.folder / "inbox").glob("*"):
        try:
            if _link(folder) or not folder.is_dir():
                found.append((None, folder))
            else:  # .part: a drop still writing
                found += [(folder.name, f) for f in folder.iterdir() if f.suffix != ".part"]
        except OSError as e:
            unread.append(f"inbox/{_source(folder.name)} cannot be read: {e.strerror}")
    return sorted(found, key=lambda e: e[1].name), unread


def _move(p, path, folder):
    """Move an inbox entry, itself and not what a link names, to processed/ or refused/: (its name there, ""), or
    (None, why it is still in the inbox)."""
    name = path.name if NAME.fullmatch(path.name) else _new_name()
    try:
        (p.folder / folder).mkdir(parents=True, exist_ok=True)
        _replace(path, p.folder / folder / name)
    except (OSError, ValueError) as e:  # an OSError's own text has the entry's name in it, which is not trusted
        return None, e.strerror if isinstance(e, OSError) else str(e)
    return name, ""


def _latest(rows, **values):
    """The id of the newest incident whose row has all these values, or None."""
    return max((i for i, row in rows.items() if all(row[k] == v for k, v in values.items())),
               key=lambda i: int(i[4:]), default=None)


def _seen(p, rows, source, environment, norm, now):
    """The id of the incident this alert text already belongs to, or None when it needs an envelope of its own."""
    found = _latest(rows, norm_sha256=norm, source=source, environment=environment)  # an equal raw_sha256 is one of these
    if found is None:
        return None
    found = rows[found]["duplicate_of"] or found  # never a duplicate itself: _settle matches none
    row = rows[found]
    if row["status"] == "received" or incident.dedup_action(row, now, p.settings) == "count":
        return found
    return None


def _summaries(st, now):
    """The day summaries count on and how many it has had. A clock that goes back opens no new day: the later one goes on."""
    today, day = st["summaries_today"], _stamp(now)[:10]
    return (today["date"], today["count"]) if today["date"] >= day else (day, 0)


def _no_summary_left(p, st, what, now):
    """The line that says why `what` waits, or None when there is a summary left for it."""
    (day, used), most = _summaries(st, now), p.settings["max_summaries_per_day"]
    return f"{what}: waits: the {most} summaries of {day} are used" if used >= most else None


def _take(p, folder, path, now):
    """Refuse one inbox entry, count it on the incident it repeats, or give it an envelope, unless it cannot be read yet
    or there is no summary or id left for it: then it stays where it is. (The new incident's id or None, what happened
    as a line). A file that cannot leave the inbox counts all the same, once; each ingest tries to move it again."""
    entry, source = (f"{folder}/{path.name}", _source(folder)) if folder else (None, None)
    shown = path.name if NAME.fullmatch(path.name) else f"a file in inbox/{source or ''}"  # no name from outside is said
    try:
        # read_output: a link, a folder, a pipe or a file over the limit is None, and nothing is opened twice
        text = _alert(entry and proc.read_output(p.folder / "inbox", entry, p.settings["max_alert_bytes"]),
                      p.settings["max_alert_bytes"])
    except OSError as e:  # Windows: a program can have the file to itself
        return None, f"{shown}: waits: it cannot be read: {e.strerror}"
    except ValueError as e:
        name, stuck = _move(p, path, "refused")
        if stuck:
            return None, f"{shown}: to be refused: {e}; it cannot leave the inbox: {stuck}"
        _event(p, now, None, "refused", source=source, file=name, why=str(e))
        return None, f"{name}: refused: {e}"
    environment = p.settings["sources"].get(source, {}).get("environment", "other")  # never what the alert says
    raw = text.encode()
    sha, norm = (hashlib.sha256(d).hexdigest() for d in (raw, incident.normalise(text).encode()))
    inbox, envelopes = p.folder / "inbox", p.folder / "envelopes"
    with state(p) as st:
        rows = st["incidents"]
        st["counted"] = {e: said for e, said in st["counted"].items() if os.path.lexists(inbox / e)}
        # the folders too: a restored older incidents.json must not give an id twice
        last = max((int(i[4:]) for i in [*rows, *(f.name for f in envelopes.glob("inc-*"))] if re.fullmatch(INCIDENT, i)),
                   default=0)
        if st["counted"].get(entry) == sha:  # by an ingest that ended, or could not move it, after this block
            name, event, line = None, None, f"{shown}: counted before"
        elif name := _seen(p, rows, source, environment, norm, now):
            rows[name]["occurrences"] += 1
            rows[name]["last_received"] = _stamp(now)
            event, line = "repeated", f"{name}: seen again, {rows[name]['occurrences']} times now"
        elif waits := _no_summary_left(p, st, shown, now):
            return None, waits
        elif last >= LAST_ID:
            return None, f"{shown}: waits: inc-{last} is the last id there is; take it out of envelopes/ if it is no incident"
        else:
            name = f"inc-{last + 1:04d}"
            _write(envelopes / name / "raw.txt", raw)
            _write(envelopes / name / "meta.json", _json({
                "version": 1, "id": name, "received_at": _stamp(now), "source": source, "environment": environment,
                "sha256": sha, "norm_sha256": norm, "bytes": len(raw)}))
            rows[name] = {**ROW, "problems": [], "raw_sha256": sha, "norm_sha256": norm, "source": source,
                          "environment": environment, "first_received": _stamp(now), "last_received": _stamp(now)}
            event, line = "received", f"{name}: a new alert from {source}"
        st["counted"][entry] = sha
    file, stuck = _move(p, path, "processed")
    if event:
        _event(p, now, name, event, source=source, file=file)
    if not stuck:  # so that a later file of this name counts
        with state(p) as st:
            st["counted"].pop(entry, None)
    return name if event == "received" else None, line + (f"; {shown} cannot leave the inbox: {stuck}" if stuck else "")


def _plain(e):
    """An error's text fit for one line of a log: the end of it, where gh and git say what went wrong."""
    return " ".join("".join(c if c.isprintable() else " " for c in f"{type(e).__name__}: {e}").split())[-300:]


def _refuse(p, name, problems, now):
    with state(p) as st:
        row = st["incidents"][name]
        if row["status"] == "dismissed":  # by the operator, while the summariser ran: that is the longer quiet
            return f"{name}: dismissed meanwhile"
        row.update(status="refused", problems=problems, filed_at=None)
    _event(p, now, name, "refused", why="; ".join(problems))
    return f"{name}: refused: {'; '.join(problems)}"


def tracked_files(p):
    """The files at the tip of the base branch in the engine's clone: all a summary's frames may name."""
    ref = f"refs/remotes/origin/{p.base}"
    try:
        res = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", ref], cwd=p.work / "repo", capture_output=True)
        why = res.stderr.decode(errors="replace").strip() if res.returncode else None
    except OSError as e:
        why = str(e)
    if why is not None:
        raise ValueError(f"cannot list the files at {ref.removeprefix('refs/remotes/')}: {why}")
    return [f for f in res.stdout.decode(errors="surrogateescape").split("\0") if f]


def _settle(p, name, summary, tracked, now):
    """Decide what a summarised incident is: refused, a repeat of another, or one to file."""
    problems = incident.validate_summary(summary, tracked)
    if not problems and archive.SECRET.search(json.dumps(summary)):  # it would go into a GitHub issue
        problems = ["the summary has what looks like an access token in it"]
    if problems:
        return _refuse(p, name, problems, now)
    try:
        _write(p.folder / "envelopes" / name / "summary.json", _json(summary))
    except (OSError, ValueError):
        # The engine's own fault, so it is no try of the alert's. The day's count stays, for a summariser did run.
        # The next ingest finds the fault before it starts one: see summed_up.
        with state(p) as st:
            st["incidents"][name]["summariser_runs"] -= 1
        raise
    with state(p) as st:
        rows = st["incidents"]
        row = rows[name]
        if row["status"] != "received":  # the operator dismissed it while the summariser ran
            return f"{name}: {row['status']} meanwhile"
        row["service"] = summary["service"]
        row["fingerprint"] = incident.fingerprint(summary, row["source"], row["environment"])
        others = {i: r for i, r in rows.items() if i != name and r["status"] != "duplicate"}
        match = _latest(others, fingerprint=row["fingerprint"])
        action = incident.dedup_action(rows.get(match), now, p.settings)
        if action == "count":
            row.update(status="duplicate", duplicate_of=match)
            rows[match]["occurrences"] += row["occurrences"]
            rows[match]["last_received"] = _stamp(now)
            seen = rows[match]["occurrences"]
        else:
            row.update(status="held", recurrence_of=match if action == "recurrence" else None,
                       severity=incident.severity(row["source"], row["environment"], p.settings["severity_rules"]))
            _ask_for_rollback(p, name, row, summary["release"], now)
    if action == "count":
        _event(p, now, match, "repeated", source=row["source"], duplicate=name)
        return f"{name}: the same fault as {match}, seen {seen} times now"
    _event(p, now, name, "held", severity=row["severity"], fingerprint=row["fingerprint"],
           recurrence_of=row["recurrence_of"])
    if row["rollback_request"]:
        _event(p, now, name, "rollback-requested", source=row["source"], environment=row["environment"],
               severity=row["severity"])
    return (f"{name}: {row['severity']}, to be filed" + (f"; {match} is back" if row["recurrence_of"] else "")
            + ("; it asks for a rollback, which is yours to do" if row["rollback_request"] else ""))


def _ask_for_rollback(p, name, row, release, now):
    """Record that an operator's rollback.when rule matches a new incident. A record and no more: RM-071 is what will
    act on one, and `release` is the alert's word, for the operator to read and never a target."""
    rules = [n for n, cond in enumerate(p.settings["rollback"]["when"])
             if incident.rollback_matches(row["source"], row["environment"], row["severity"], [cond])]
    if rules:
        row["rollback_request"] = _stamp(now)
        _write(p.folder / "envelopes" / name / "rollback-request.json", _json({
            "version": 1, "incident": name, "environment": row["environment"], "service": row["service"],
            "release": release, "requested_at": _stamp(now), "executed": False, "reason": f"rule {rules[0]} matched"}))


# ---- Filing ----------------------------------------------------------------


def _label(p, key, default):
    return p.config.get("labels", {}).get(key, default)


def _day_is_full(p, rows, now):
    """Why today may have no more issues than these rows' ones, or None. A later day's count too: the clock went back."""
    day = _stamp(now)[:10]
    made = sum((row["filed_at"] or "") >= day for row in rows)
    most = p.settings["max_new_per_day"]
    return f"{made} filed since {day} began and max_new_per_day is {most}" if made >= most else None


def _no_room(p, rows, now):
    """Why no new issue may be filed now, or None."""
    is_open = sum(row["status"] in ("filing", "filed") for row in rows.values())
    if is_open >= p.settings["max_open"]:
        return f"{is_open} open and max_open is {p.settings['max_open']}"
    return _day_is_full(p, rows.values(), now)


def _filed_already(p, row, gh):
    """The number of the issue an earlier try made for this row, or None. Only the engine's own: its author, its label
    and byte for byte the body that was sent, which holds the row's nonce."""
    me, label = gh("api", "user", "--jq", ".login").strip(), _label(p, "incident", "factory:incident")
    # all states: one the operator has already closed must not be filed again
    for issue in json.loads(gh("issue", "list", "--state", "all", "--label", label, "--limit", "100", "--json",
                               "number,author,body,labels")):
        if (me and issue["author"]["login"] == me and label in [n["name"] for n in issue["labels"]]
                and hashlib.sha256(issue["body"].encode()).hexdigest() == row["body_sha256"]):
            if not _count(1)(issue["number"]):  # as None it would be made once more
                raise ValueError("gh gave no number for the issue it has")
            return issue["number"]
    return None


def _texts_in(value):
    """Every text in a JSON value."""
    if isinstance(value, str):
        return [value]
    inside = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [text for v in inside for text in _texts_in(v)]


def file_issue(p, name, gh, now):
    """File a held incident's issue, or finish a filing that was cut short; what happened, as a line. The row is
    `filing`, with the nonce and the hash of the exact body, before GitHub hears of it."""
    folder = p.folder / "envelopes" / name
    try:
        summary = json.loads((folder / "summary.json").read_bytes())
        policy = proc.record_policy(p.home, p.name, p.central, p.config)
        with state(p) as st:
            row = st["incidents"][name]
            if new := row["status"] == "held":
                nonce = secrets.token_hex(16)
                about = {"id": name, "summary": summary, **{k: row[k] for k in ("source", "environment", "severity")}}
                body = proc.footer(incident.issue_body(about, nonce), policy).encode()
                _write(folder / "issue-body.md", body)
                row.update(status="filing", nonce=nonce, body_sha256=hashlib.sha256(body).hexdigest(), filed_at=_stamp(now))
            elif row["status"] != "filing":
                return f"{name}: {row['status']}, not filed"
        number = None if new else _filed_already(p, row, gh)
        if number is None and not new:  # it is sent again, maybe days later: it counts on the day it is sent
            with state(p) as st:
                rows = st["incidents"]
                if why := _day_is_full(p, [r for i, r in rows.items() if i != name], now):
                    return f"{name}: not filed yet: {why}"
                rows[name]["filed_at"] = _stamp(now)
        if number is None:
            body = (folder / "issue-body.md").read_bytes()
            if hashlib.sha256(body).hexdigest() != row["body_sha256"]:
                raise proc.PublishRefused("issue-body.md is not the body that was to be filed")
            args = ["issue", "create", "--title", f"Incident {name}: {summary['service']} {summary['error_signature'][:80]}",
                    "--body", body.decode(), "--label", _label(p, "incident", "factory:incident"),
                    *(["--label", _label(p, "queue", "factory")] if p.settings["auto_queue"] else [])]
            # RM-011, whatever the caller's gh does. The summary's own words too: in the body they are JSON, where a
            # quote, a backslash or an accented letter is an escape that the denylist does not match and a reader knows
            proc.publish_guard("\n".join(_texts_in(summary)), p.home)
            proc.guard_gh(args, home=p.home)
            url = re.search(r"/issues/([1-9][0-9]{0,8})\s*$", gh(*args))  # a number that a row may have
            if not url:
                raise ValueError("gh gave no issue URL")
            number = int(url[1])
    except proc.PublishRefused as e:  # it can never be sent as it is, and must not hold a max_open place
        return _refuse(p, name, [_plain(e)], now)
    except Exception as e:  # whatever the caller's gh raises: the next ingest goes on from the row
        _event(p, now, name, "not-filed", why=_plain(e))
        return f"{name}: not filed yet: {_plain(e)}"
    with state(p) as st:
        st["incidents"][name].update(status="filed", issue=number)
    _event(p, now, name, "filed", issue=number)
    return f"{name}: filed as #{number}"


def _file_all(p, gh, now):
    """Finish what is `filing`, then file the held incidents, oldest first, while the caps leave room."""
    with state(p) as st:
        rows = {i: row["status"] for i, row in sorted(st["incidents"].items(), key=lambda e: int(e[0][4:]))}
    said = [file_issue(p, i, gh, now) for i, status in rows.items() if status == "filing"]
    held = [i for i, status in rows.items() if status == "held"]
    for n, name in enumerate(held):
        with state(p) as st:
            why = _no_room(p, st["incidents"], now)
        if why:
            return [*said, f"held, not filed: {', '.join(held[n:])}: {why}"]
        said.append(file_issue(p, name, gh, now))
    return said


# ---- Close, list and dismiss -------------------------------------------------


def _jobs_by_issue(p):
    """{issue number: (job folder name, job.json)}: an issue has one job at most (factory/bin/job cmd_create)."""
    found = {}
    for path in p.jobs.glob("*/job.json"):
        job = _read_json(path)
        if not (isinstance(job, dict) and _count(1)(job.get("issue"))):
            raise ValueError(f"{path} is not the job of an issue")
        found[job["issue"]] = path.parent.name, job
    return found


def _outcome(p, row, job, gh):
    """How a filed incident ended, or None while it is open. The job's word goes before GitHub's."""
    stage = job.get("stage")
    if stage in ("merged", "rejected"):
        return {"merged": "fixed"}.get(stage, stage)
    if stage == "needs-human" and job.get("outcome") == "not-reproduced":
        return "not-reproduced"
    issue = json.loads(gh("issue", "view", str(row["issue"]), "--json", "state,labels"))
    if issue["state"] not in ("OPEN", "CLOSED"):
        raise ValueError(f"issue #{row['issue']} has no state this engine knows")
    if issue["state"] == "OPEN" and _label(p, "incident", "factory:incident") in [n["name"] for n in issue["labels"]]:
        return None
    # A merge on GitHub closes the issue at once, but the job reads `merged` only after a later step of the run
    if job.get("pr") and json.loads(gh("pr", "view", str(job["pr"]), "--json", "state"))["state"] == "MERGED":
        return "fixed"
    return "abandoned"


def _root_cause(p, job_name):
    """The text under `## Root cause` in the job's build.md, at most 2000 characters, or None: it is optional."""
    data = proc.read_output(p.jobs / job_name, "build.md") if job_name else None
    text = (data or b"").decode(errors="replace").replace("\r\n", "\n")
    found = re.search(r"^## Root cause[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return CONTROL.sub("\ufffd", found[1]).strip()[:2000] or None if found else None


def close_pass(p, gh, now):
    """Close each filed incident whose job or issue has ended; what happened, a line each."""
    with state(p) as st:
        filed = {i: dict(row) for i, row in st["incidents"].items() if row["status"] == "filed"}
    try:
        jobs = _jobs_by_issue(p) if filed else {}
    except (OSError, ValueError) as e:  # the job that cannot be read may be one that fixed an incident
        return [f"no incident closed this time: a job.json cannot be read: {_plain(e)}"]
    said = []
    for name, row in filed.items():
        job_name, job = jobs.get(row["issue"], (None, {}))
        try:
            outcome = _outcome(p, row, job, gh)
            cause = _root_cause(p, job_name) if outcome else None
        except Exception as e:  # whatever the caller's gh raises, and a reply with a part missing: it stays open
            said.append(f"{name}: cannot tell how it stands: {_plain(e)}")
            continue
        with state(p) as st:
            row = st["incidents"][name]
            if row["status"] != "filed":  # the operator dismissed it since
                continue
            row["job"] = job_name
            if outcome:
                row.update(status="closed", outcome=outcome, closed=_stamp(now), root_cause=cause)
        if outcome:
            _event(p, now, name, "closed", outcome=outcome, fingerprint=row["fingerprint"], issue=row["issue"],
                   job=job_name, pr=job.get("pr"), root_cause=row["root_cause"])
            said.append(f"{name}: closed, {outcome}")
    return said


@_as_refusal
def listing(home, project, now=None):
    p, now = Project(home, project), now or datetime.now(timezone.utc)
    with state(p) as st:
        rows = st["incidents"]
    lines = [] if p.settings["enabled"] else ["incidents are off: nothing new is ingested"]
    waiting, unread = _waiting(p)
    lines += [f"{len(waiting)} alert(s) waiting in the inbox", *unread]
    for name, row in sorted(rows.items(), key=lambda e: int(e[0][4:])):
        status = row["status"]
        # an ended incident's too: closed is not rolled back. Only RM-071 or the operator's dismissal answers one
        asked = row["rollback_request"] and status != "dismissed" and row["outcome"] != "rolled-back"
        lately = status == "refused" and incident.dedup_action(row, now, p.settings) == "count"
        if not (status in OPEN or lately or asked):
            continue
        about = [name, status, row["outcome"], row["severity"], f"{row['source']} ({row['environment']})", row["service"],
                 f"seen {row['occurrences']}x, last {row['last_received']}", row["issue"] and f"#{row['issue']}", row["job"],
                 row["rollback_request"] and f"rollback requested {row['rollback_request']}", "; ".join(row["problems"])]
        lines.append("  ".join(a for a in about if a))
    return lines


def _dismissal(p, st, name):
    """What dismissing an incident would do: what the operator is shown, and what their approval is bound to."""
    row = st["incidents"].get(name)
    if row is None:
        raise ValueError(f"no incident {name!r} in {p.name}")
    if row["status"] not in (*OPEN, "refused"):
        raise ValueError(f"{name} is {row['status']}: there is nothing to dismiss")
    keys = ("status", "source", "environment", "service", "severity", "issue", "job", "rollback_request")
    return {"incident": name, **{k: row[k] for k in keys}, "label_removed_from_issue": _label(p, "queue", "factory"),
            "days_repeats_are_ignored": p.settings["dismiss_days"]}


def _unqueue(p, number, gh):
    """Take the queue label off an incident's issue and say why there, once."""
    issue = json.loads(gh("issue", "view", str(number), "--json", "labels,comments"))
    if (queue := _label(p, "queue", "factory")) in [n["name"] for n in issue["labels"]]:
        gh("issue", "edit", str(number), "--remove-label", queue)
    # the marker: without it factory/bin/job would take this for the operator's own answer to a question
    body = (f"<!-- factory -->\nThe operator dismissed this incident. The same alert files nothing for "
            f"{p.settings['dismiss_days']} days.")
    if not any(proc.without_footer(c["body"]).strip() == body for c in issue["comments"]):
        args = ["issue", "comment", str(number), "--body",
                proc.footer(body, proc.record_policy(p.home, p.name, p.central, p.config))]
        proc.guard_gh(args, home=p.home)
        gh(*args)


@_as_refusal
def dismiss(home, project, name, gh, given=None, now=None):
    p, now, target = Project(home, project), now or datetime.now(timezone.utc), f"{project}/{name}"
    with state(p) as st:
        shown = _dismissal(p, st, name)
    if given is None:
        return [*(f"{k.replace('_', ' ')}: {json.dumps(v)}" for k, v in shown.items()),
                *(["a job already started for it goes on: reject that job to stop it"] if shown["job"] else []),
                f"to dismiss it, give this approval: {proc.approval('incident-dismiss', target, shown)}"]
    if not proc.approved(p.jobs, "incident-dismiss", target, shown, given):
        raise ValueError(f"that approval is not for what dismissing {name} would do now; look again and give the new one")
    number, filing = shown["issue"], shown["status"] == "filing"
    with (p.work / "run.lock").open("a") if filing else nullcontext() as held:
        if filing and not proc.try_lock(held):  # an ingest may be making its issue at this moment
            raise ValueError(f"a run is in progress and may be filing {name}; try again when it ends")
        with state(p) as st:
            row = dict(st["incidents"][name])
        try:
            if filing:
                number = _filed_already(p, row, gh)
            if number:
                _unqueue(p, number, gh)
        except Exception as e:  # whatever the caller's gh raises
            raise ValueError(f"{name} is not dismissed: {_plain(e)}") from None
        with state(p) as st:
            if _dismissal(p, st, name) != shown:
                raise ValueError(f"{name} changed while it was being dismissed; look again")
            st["incidents"][name].update(status="dismissed", outcome="dismissed", closed=_stamp(now), issue=number)
    _event(p, now, name, "dismissed", issue=number)
    return [f"{name}: dismissed" + (f", and #{number} is out of the queue" if number else "")]


# ---- The ingest itself -------------------------------------------------------


def _needs_run_lock(p):
    """ValueError unless a process holds work/<project>/run.lock. The caller must: it keeps two ingests apart, and the
    summariser, which reads an attacker's text, off the model network while a job's agent is on it."""
    p.work.mkdir(parents=True, exist_ok=True)
    with (p.work / "run.lock").open("a") as held:
        if proc.try_lock(held):
            raise ValueError(f"an ingest runs only while its caller holds {p.work / 'run.lock'}")


@_as_refusal
def ingest(home, project, summarise, isolated, gh, now=None):
    p, now = Project(home, project), now or datetime.now(timezone.utc)
    if not p.settings["enabled"]:
        return [f"incidents are off for {project}: nothing ingested"]
    for name in ("stop", "incidents-stop"):
        if (p.work / name).exists():
            return [f"{p.work / name} is there: nothing ingested"]
    if p.central.get("runner", "local") != "docker" and not p.settings["allow_local"]:
        raise ValueError("incidents need the docker runner: a local summariser is not isolated from this machine")
    _needs_run_lock(p)
    with state(p) as st:  # a file that cannot be read stops the ingest here, before an alert moves
        unsummarised, counted = [i for i, row in st["incidents"].items() if row["status"] == "received"], st["counted"]
    tracked, broken = None, []

    def summed_up(name):
        """Run the summariser on one incident's raw alert and settle it; what happened, as a line. NotStarted when it,
        or what it needs first, cannot be had now: then no other incident's can."""
        nonlocal tracked
        with state(p) as st:
            row, waits = dict(st["incidents"][name]), _no_summary_left(p, st, name, now)
        if row["status"] != "received":
            return f"{name}: {row['status']} meanwhile"
        if (tries := row["summariser_runs"]) >= SUMMARY_TRIES:  # the engine died in the last: nothing refused it then
            return _refuse(p, name, [f"the summariser ran {tries} times and gave no answer"], now)
        if waits:
            return waits
        try:  # before a summariser is paid for: can its answer be saved? If not, only this alert waits
            _write(p.folder / "envelopes" / name / "summary.json", b"")
            (p.folder / "envelopes" / name / "summary.json").unlink()
        except (OSError, ValueError) as e:
            broken.append(f"{name}: waits, its summary could not be saved: {_why(e)}")
            _event(p, now, name, "stopped", why=_why(e))
            return broken[-1]
        if tracked is None:  # the first of this ingest
            try:
                why = isolated()
            except Exception as e:  # whatever the caller's isolated raises: a check that broke did not pass
                why = _plain(e)
            if why is not None:
                raise NotStarted(f"the summariser's isolation check did not pass: {why}")
            try:
                tracked = tracked_files(p)
            except ValueError as e:
                raise NotStarted(e) from None
        with state(p) as st:  # counted before it runs, so that a run that never ends is counted too
            day, used = _summaries(st, now)
            st["summaries_today"] = {"date": day, "count": used + 1}
            st["incidents"][name]["summariser_runs"] = tries + 1
        try:
            summary = summarise(name, p.folder / "envelopes" / name / "raw.txt")
        except NotStarted as e:
            with state(p) as st:
                st["summaries_today"]["count"] = used
                st["incidents"][name]["summariser_runs"] = tries
            raise NotStarted(f"no summariser may start: {e}") from None
        except ValueError as e:  # no second try: it would let an alert's text probe the checks
            return _refuse(p, name, [_plain(e)], now)
        except Exception as e:
            if tries + 1 >= SUMMARY_TRIES:
                return _refuse(p, name, [f"the summariser failed {tries + 1} times, last with {_plain(e)}"], now)
            _event(p, now, name, "summary-failed", why=_plain(e))
            return f"{name}: the summariser failed, to be tried again: {_plain(e)}"
        return _settle(p, name, summary, tracked, now)

    # Before the inbox: an alert that comes after its fault's fix was merged is that fault back, not one more repeat.
    # ponytail: one that was dropped before the merge and is read after it counts as back too
    said, stopped = close_pass(p, gh, now), None
    try:
        for name in unsummarised:
            said.append(summed_up(name))
        waiting, unread = _waiting(p)
        said += unread
        # those that were counted and could not leave come last, or ten of them would keep every other one waiting
        for folder, path in sorted(waiting, key=lambda e: f"{e[0]}/{e[1].name}" in counted)[:PER_INGEST]:
            name, line = _take(p, folder, path, now)
            said.append(line)
            if name:
                said.append(summed_up(name))
    except (NotStarted, OSError, ValueError) as e:  # the last two: a file that could not be read or written
        stopped = f"the ingest stopped: {_why(e)}"
        _event(p, now, None, "stopped", why=_why(e))
    # Neither of these needs a summariser. Closing again, and before filing: a place that is free now is used now
    said += [line for line in close_pass(p, gh, now) if line not in said]
    said += _file_all(p, gh, now)
    if stopped or broken:
        first = [stopped] if stopped else []
        raise ValueError("\n".join([*first, *broken, *(line for line in said if line not in broken)]))
    return said
