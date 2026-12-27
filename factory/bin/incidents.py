"""The incident loop's files (RM-073 slice 2): reference/design/rm095-sre.md, sections 4.2 to 4.4 and 4.6.

The rules are incident.py's; this is the side that reads and writes. Nothing calls it yet. A ValueError is a refusal: it
names the reason, and what it was about is as it was.

  settings(central, project) -> dict           the `incidents` block in force, from the two config.json objects
  drop(home, project, source, stream) -> str   put one alert, read from a binary stream, in the inbox; its file name
  ingest(home, project) -> list                turn waiting alerts into incidents, under the caller's work/<project>/run.lock;
                                               what happened, a line each

<home>/incidents/<project>/ holds inbox/<source>/, processed/, refused/ and envelopes/<incident>/. It is not under work/,
the only volume a job container mounts. work/<project>/incidents.json is the state: only this module writes it, under
incidents.lock (state()). Each decision is a row with "type": "incident" in the project's jobs/events.jsonl.
"""

import hashlib
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import incident
import proc

PER_INGEST = 10  # inbox files one ingest looks at
INBOX_LIMIT = 1000  # waiting files in a project's inbox: past it `drop` refuses, so a flood cannot fill the disk
NAME = re.compile(r"[0-9]{20}-[0-9a-f]{8}\.txt")  # an alert's file name, made here: a name from outside is never kept
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # every control character but newline and tab
STATUSES = ("received", "refused", "held", "filing", "filed", "duplicate", "dismissed", "closed")
# One incident's row. received: it has an envelope and no summary yet; duplicate: its summary matched duplicate_of.
ROW = {"status": "received", "fingerprint": None, "raw_sha256": None, "norm_sha256": None, "source": None,
       "environment": None, "service": None, "severity": None, "first_received": None, "last_received": None,
       "occurrences": 1, "summariser_runs": 0, "nonce": None, "body_sha256": None, "filed_at": None, "issue": None,
       "job": None, "recurrence_of": None, "duplicate_of": None, "rollback_request": None, "closed": None,
       "outcome": None, "root_cause": None, "problems": []}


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
    return isinstance(name, str) and len(name) <= 100 and re.fullmatch(proc.PROJECT_NAME, name) is not None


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
    out["sources"] = {**mine.get("sources", {}), **top["sources"]}
    for name, about in mine.get("sources", {}).items():
        if out["sources"][name] != about:
            raise ValueError(f"incidents.sources: {name!r} has another environment in the central config.json")
    return out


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
        self.central, self.config = proc.central_config(self.home), proc.json_object(conf)
        self.settings = settings(self.central, self.config)


# ---- Files -----------------------------------------------------------------


def _write(path, data):
    """Write data (bytes) at path whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)


def _json(data):
    return (json.dumps(data, indent=2) + "\n").encode()


def _stamp(now):
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_name():
    return f"{time.time_ns():020d}-{secrets.token_hex(4)}.txt"  # in name order, the oldest first


def _state_ok(state):
    rows, today = (state.get("incidents"), state.get("summaries_today")) if isinstance(state, dict) else (None, None)
    return (isinstance(rows, dict) and state.get("version") == 1
            and all(re.fullmatch(r"inc-[0-9]{4,}", i) and isinstance(row, dict) and set(ROW) <= set(row)
                    and row["status"] in STATUSES for i, row in rows.items())
            and isinstance(today, dict) and isinstance(today.get("date"), str) and type(today.get("count")) is int)


@contextmanager
def state(p):
    """The project's incidents.json, held under incidents.lock and saved when the block ends without an error. A file
    this engine cannot read is a ValueError and stays as it is: the operator fixes or restores it."""
    path = p.work / "incidents.json"
    p.work.mkdir(parents=True, exist_ok=True)
    with (p.work / "incidents.lock").open("w") as held:
        proc.lock(held)
        found = {"version": 1, "incidents": {}, "summaries_today": {"date": "", "count": 0}}
        if path.exists():
            try:
                found = json.loads(path.read_bytes())
            except ValueError:
                found = None
            if not _state_ok(found):
                raise ValueError(f"{path} is not an incidents.json this engine reads; fix or restore it")
        before = _json(found)
        yield found
        if _json(found) != before:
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


def drop(home, project, source, stream, now=None):
    p, now = Project(home, project), now or datetime.now(timezone.utc)
    if not p.settings["enabled"]:
        raise ValueError(f"incidents are off for {project}: incidents.enabled is not true in both config.json files")
    source = "default" if source is None else source
    if not _source_name(source):
        raise ValueError(f"source {source[:100]!r} is not a plain folder name of at most 100 characters")
    inbox, name, limit = p.folder / "inbox", _new_name(), p.settings["max_alert_bytes"]
    if sum(1 for _ in inbox.glob("*/*")) >= INBOX_LIMIT:
        raise ValueError(f"the inbox is full: {INBOX_LIMIT} alerts are waiting")
    data = stream.read(limit + 1)
    try:
        _alert(data, limit)
    except ValueError as e:
        _write(p.folder / "refused" / name, data)
        _event(p, now, None, "refused", source=source, file=name, why=str(e))
        raise ValueError(f"alert refused: {e}") from None
    _write(inbox / source / name, data)
    return name


# ---- Ingest ----------------------------------------------------------------


def _waiting(p):
    """(source folder, path) of everything in the inbox, oldest first; None for what is not in a source's folder."""
    found = []
    for folder in (p.folder / "inbox").glob("*"):
        if folder.is_symlink() or not folder.is_dir():
            found.append((None, folder))
        else:
            found += [(folder.name, f) for f in folder.iterdir() if f.suffix != ".part"]  # .part: a drop still writing
    return sorted(found, key=lambda e: e[1].name)


def _move(p, path, folder):
    """Move an inbox entry, itself and not what a link names, to processed/ or refused/; its name there."""
    name = path.name if NAME.fullmatch(path.name) else _new_name()
    (p.folder / folder).mkdir(parents=True, exist_ok=True)
    os.replace(path, p.folder / folder / name)
    return name


def _latest(rows, **values):
    """The id of the newest incident whose row has all these values, or None."""
    return max((i for i, row in rows.items() if all(row[k] == v for k, v in values.items())),
               key=lambda i: int(i[4:]), default=None)


def _seen(p, rows, source, environment, norm, now):
    """The id of the incident this alert text already belongs to, or None when it needs an envelope of its own."""
    found = _latest(rows, norm_sha256=norm, source=source, environment=environment)  # an equal raw_sha256 is one of these
    if found is None:
        return None
    row = rows[found]
    if row["status"] == "received" or incident.dedup_action(row, now, p.settings) == "count":
        return found
    return None


def _take(p, folder, path, now):
    """Refuse one inbox entry, count it on the incident it repeats, or give it an envelope; what happened, as a line."""
    entry = None if folder is None else f"{folder}/{path.name}"
    try:
        # read_output: a link, a folder, a pipe or a file over the limit is None, and nothing is opened twice
        text = _alert(entry and proc.read_output(p.folder / "inbox", entry, p.settings["max_alert_bytes"]),
                      p.settings["max_alert_bytes"])
    except ValueError as e:
        name = _move(p, path, "refused")
        _event(p, now, None, "refused", source=folder, file=name, why=str(e))
        return f"{name}: refused: {e}"
    source = folder if _source_name(folder) else "default"
    environment = p.settings["sources"].get(source, {}).get("environment", "other")  # never what the alert says
    raw = text.encode()
    sha, norm = (hashlib.sha256(d).hexdigest() for d in (raw, incident.normalise(text).encode()))
    envelopes = p.folder / "envelopes"
    with state(p) as st:
        rows = st["incidents"]
        if name := _seen(p, rows, source, environment, norm, now):
            rows[name]["occurrences"] += 1
            rows[name]["last_received"] = _stamp(now)
            event, line = "repeated", f"{name}: seen again, {rows[name]['occurrences']} times now"
        else:
            # the folders too: a restored older incidents.json must not give an id twice
            taken = [int(i[4:]) for i in [*rows, *(f.name for f in envelopes.glob("inc-*"))] if i[4:].isdigit()]
            name = f"inc-{max(taken, default=0) + 1:04d}"
            _write(envelopes / name / "raw.txt", raw)
            _write(envelopes / name / "meta.json", _json({
                "version": 1, "id": name, "received_at": _stamp(now), "source": source, "environment": environment,
                "sha256": sha, "norm_sha256": norm, "bytes": len(raw)}))
            rows[name] = {**ROW, "problems": [], "raw_sha256": sha, "norm_sha256": norm, "source": source,
                          "environment": environment, "first_received": _stamp(now), "last_received": _stamp(now)}
            event, line = "received", f"{name}: a new alert from {source}"
    # ponytail: a crash before this move counts the alert once more at the next ingest; nothing is lost or filed twice
    _event(p, now, name, event, source=source, file=_move(p, path, "processed"))
    return line


def _needs_run_lock(p):
    """ValueError unless a process holds work/<project>/run.lock. The caller must: it keeps two ingests apart, and the
    summariser, which reads an attacker's text, off the model network while a job's agent is on it."""
    p.work.mkdir(parents=True, exist_ok=True)
    with (p.work / "run.lock").open("a") as held:
        if proc.try_lock(held):
            raise ValueError(f"an ingest runs only while its caller holds {p.work / 'run.lock'}")


def ingest(home, project, now=None):
    p, now = Project(home, project), now or datetime.now(timezone.utc)
    if not p.settings["enabled"]:
        return [f"incidents are off for {project}: nothing ingested"]
    for name in ("stop", "incidents-stop"):
        if (p.work / name).exists():
            return [f"{p.work / name} is there: nothing ingested"]
    if p.central.get("runner", "local") != "docker" and not p.settings["allow_local"]:
        raise ValueError("incidents need the docker runner: a local summariser is not isolated from this machine")
    _needs_run_lock(p)
    with state(p):  # a file that cannot be read stops the ingest here, before an alert moves
        pass
    return [_take(p, folder, path, now) for folder, path in _waiting(p)[:PER_INGEST]]
