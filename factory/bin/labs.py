"""The central lab ledger (RM-074, multi-lab design slice 7a): the stage count every project shares for each lab other
than claude, its lock, the headroom check, the lab-down marker, and what a stage on such a lab does when it starts
and ends: run, wait (never for ever) or stop the job. run does not call this yet: no other lab has an adapter.

Usage, from a script in factory/bin:
    import labs
    ids, why = labs.lab_reserve(central, project, project_name, lab, job, agent)  # ([ids], None) or ([], why)
    labs.lab_use(ids) / labs.lab_release(ids)  # after the stage ran / when it never started
    labs.mark_down(lab, reason); labs.down(lab); labs.reset(lab); labs.counts(lab)
    what, got = labs.stage_start(central, project, project_name, lab, job, stage, agent, events)  # before an attempt
    wait = labs.stage_end(lab, ids, labs.flat_row(row), stage, agent)  # after one: None, or the `wait` row to log
    labs.separation_problem(central, project, project_name)  # why `separation` would stop jobs, or None

State lives in <home>/labs/ (home defaults to $FACTORY_HOME): ledger.jsonl, labs.lock and <lab>.down. Nothing is read
or created at import. Every doubtful case refuses: a bad ledger line holds a slot of every lab and job, an unreadable
ledger refuses the reservation, and a lab or limit that is not configured is never unlimited.
"""

import json
import math
import os
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import proc

LEDGER_LOCK = threading.Lock()  # this process's threads; labs.lock holds off other processes and projects
STATES = ("reserved", "used", "released")
HOUR = 3600
WINDOWS = {"5h": 5 * HOUR, "7d": 7 * 24 * HOUR}
STAMP = "%Y-%m-%dT%H:%M:%SZ"


class Refusal(str):
    """Why a stage may not run now, as text. `reset_at`: when the lab said it has room again, or None. `final`: waiting
    cannot help this job."""

    def __new__(cls, text, reset_at=None, final=False):
        self = super().__new__(cls, text)
        self.reset_at, self.final = reset_at, final
        return self


def check(lab):
    """Raise ValueError for a lab name that is not proc.LAB_NAME, before any path is built from it."""
    if not (isinstance(lab, str) and proc.LAB_NAME.fullmatch(lab)):
        raise ValueError(f"lab name {json.dumps(lab)} is not a lab name")


def folder(home):
    return Path(home if home is not None else os.environ["FACTORY_HOME"]) / "labs"


def number(value):
    """A real, finite number: json.loads takes NaN and Infinity, and a NaN `at` would hold no slot."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@contextmanager
def ledger_lock(labs):
    """Hold the ledger lock, as run.budget_lock() does, and yield the ledger's path. The lock file is opened with "w"
    and never written, so every handle sits at position 0: the byte Windows locks is the same in every process."""
    with LEDGER_LOCK, (labs / "labs.lock").open("w") as f:
        proc.lock(f)
        yield labs / "ledger.jsonl"


def read(ledger):
    """The ledger's text, "" when there is none. Any other OSError propagates."""
    try:
        return ledger.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def row(line):
    """The row a line holds, or None when it is not one this module could have written."""
    try:
        r = json.loads(line)
    except ValueError:
        return None
    return r if isinstance(r, dict) and number(r.get("at")) and r.get("state") in STATES else None


def held(lines, lab, now, life):
    """(age, (project, job)) of each row that holds a slot of the lab: used, or reserved for less than `life`. A line
    that is not a row may be a slot of any lab and job, so it counts as one used now, with None for its job."""
    for line in lines:
        if not line.strip():
            continue
        r = row(line)
        if r is None:
            yield 0, None
        elif r.get("lab") == lab and (r["state"] == "used" or r["state"] == "reserved" and now - r["at"] < life):
            yield now - r["at"], (r.get("project"), r.get("job"))


def reading(lab, quota_dir):
    """The lab's quota reading, {} when there is none or it cannot be read: the stage caps are the backstop."""
    if quota_dir is None:
        quota_dir = Path(os.environ.get("QUOTA_FILE", "/run/quota/quota.json")).parent
    where = Path(quota_dir)
    try:
        r = json.loads((where / f"{lab}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return r if isinstance(r, dict) else {}


def lab_headroom(entry, project_name, lab, job, n, lines, home=None, quota_dir=None, now=None, life=7800):
    """Why `n` more stages of job `job` may not run on `lab` now, naming the setting, or None (design 5.6). `entry` is
    the lab's effective config and `lines` the ledger's lines, read under the ledger lock."""
    check(lab)
    now = time.time() if now is None else now
    slots = list(held(lines, lab, now, life))
    mine = sum(who in (None, (project_name, job)) for _, who in slots)
    if mine + n > entry["max_stages_per_job"]:  # first: a job that no wait can help must not wait for a window
        return Refusal(f"labs.{lab}.max_stages_per_job: {project_name} {job} has {mine} stages plus {n}, over the limit "
                       f"of {entry['max_stages_per_job']}", final=True)
    if (mark := down(lab, home)) is not None:
        return f"lab {lab} is down ({lab}.down: {mark.get('reason')}); reset the lab to clear it"
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime(STAMP)
    quota = reading(lab, quota_dir)
    for window in WINDOWS:
        key = f"quota_{window}_pct"
        pct = entry.get(key, proc.LAB_DEFAULTS[key])
        if not number(pct):
            return f"labs.{lab}.{key}: not set to a number, and a gate that is not a number is no gate"
        w = quota.get(window)
        used = w.get("utilization") if isinstance(w, dict) else None
        # a NaN or +/-Infinity reading (json.loads takes them) refuses, as it did before number() checked finite
        if (isinstance(used, (int, float)) and not isinstance(used, bool)
                and (not math.isfinite(used) or not used * 100 < pct)
                and isinstance(w.get("reset_at"), str) and w["reset_at"] > stamp):
            return Refusal(f"labs.{lab}.{key}: the {window} window is {used:.0%} used (the gate is at {pct}%) "
                           f"until {w['reset_at']}", reset_at=w["reset_at"])
    for window, span in WINDOWS.items():
        key = f"max_stages_{window}"
        have = sum(age < span for age, _ in slots)
        if have + n > entry[key]:
            return f"labs.{lab}.{key}: {have} stages in the last {window} plus {n} is over the limit of {entry[key]}"
    return None


def lab_reserve(central, project, project_name, lab, job, agent, n=1, home=None, quota_dir=None, now=None, life=7800):
    """Reserve `n` stage slots of `lab` for a job: (ids, None), or ([], why) with nothing written. The headroom check
    and the append happen under one lock, so two threads, runs or projects never both take the last slot."""
    check(lab)
    if lab == "claude":
        return [], "claude is accounted in dollars"
    if not (isinstance(n, int) and not isinstance(n, bool) and n >= 1):
        return [], f"n: {n!r} is not a whole number of at least 1"
    entry = proc.effective_labs(central, project).get(lab)
    if entry is None:
        return [], f"lab {lab} is not in the effective labs config"
    for key in proc.LAB_STAGES:
        if not number(entry.get(key)):
            return [], f"labs.{lab}.{key}: not set to a number, and a missing limit is not unlimited"
    now = time.time() if now is None else now
    labs = folder(home)
    labs.mkdir(parents=True, exist_ok=True)
    with ledger_lock(labs) as ledger:
        try:
            text = read(ledger)
        except (OSError, ValueError) as e:  # ValueError: not UTF-8
            return [], f"the lab ledger {ledger} cannot be read: {e}"
        if why := lab_headroom(entry, project_name, lab, job, n, text.splitlines(), home, quota_dir, now, life):
            return [], why
        rows = [{"id": uuid.uuid4().hex, "lab": lab, "project": project_name, "job": job, "agent": agent, "at": now,
                 "state": "reserved"} for _ in range(n)]
        with ledger.open("a", encoding="utf-8", newline="\n") as f:
            f.write(("\n" if text and not text.endswith("\n") else "") + "".join(json.dumps(r) + "\n" for r in rows))
    return [r["id"] for r in rows], None


def settle(ids, state, home):
    """Set `state` on the reserved rows whose id is in `ids`, rewriting the ledger in one replace. Lines that are not
    rows are written back unchanged: dropping one could free a real slot."""
    labs = folder(home)
    if not labs.is_dir():
        return
    ids = set(ids)
    with ledger_lock(labs) as ledger:
        lines = read(ledger).splitlines()
        out = []
        for line in lines:
            r = row(line)
            if r is not None and isinstance(r.get("id"), str) and r["id"] in ids and r["state"] == "reserved":
                line = json.dumps({**r, "state": state})
            out.append(line)
        if out != lines:
            part = ledger.with_suffix(".part")
            part.write_text("".join(line + "\n" for line in out), encoding="utf-8", newline="\n")
            os.replace(part, ledger)


def lab_use(ids, home=None):
    """The stages behind these reservations ran: their slots stay held for the windows."""
    settle(ids, "used", home)


def lab_release(ids, home=None):
    """The stages behind these reservations never ran: their slots are free again."""
    settle(ids, "released", home)


def mark_down(lab, reason, home=None):
    """Mark the lab down, unless it already is: the first reason wins, as only one exclusive create can succeed."""
    check(lab)
    labs = folder(home)
    labs.mkdir(parents=True, exist_ok=True)
    try:
        with (labs / f"{lab}.down").open("x", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"at": datetime.now(timezone.utc).strftime(STAMP), "reason": reason}) + "\n")
    except FileExistsError:
        pass


def down(lab, home=None):
    """The lab's down marker as a dict, or None. A marker that cannot be read still keeps the lab down."""
    check(lab)
    path = folder(home) / f"{lab}.down"
    try:
        mark = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        return {"at": None, "reason": f"the marker {path.name} cannot be read: {e}"}
    return mark if isinstance(mark, dict) else {"at": None, "reason": f"the marker {path.name} is not an object"}


def reset(lab, home=None):
    """Remove the lab's down marker; whether there was one."""
    check(lab)
    try:
        (folder(home) / f"{lab}.down").unlink()
        return True
    except FileNotFoundError:
        return False


def counts(lab, home=None, now=None, life=7800):
    """The slots of the lab held in each window, {"5h": n, "7d": n}, read under the ledger lock."""
    check(lab)
    now = time.time() if now is None else now
    labs = folder(home)
    if not labs.is_dir():
        return {window: 0 for window in WINDOWS}
    with ledger_lock(labs) as ledger:
        slots = list(held(read(ledger).splitlines(), lab, now, life))
    return {window: sum(age < span for age, _ in slots) for window, span in WINDOWS.items()}


def quota_status(claude, blind, central, project, project_name, home=None, quota_dir=None):
    """The text of work/<project>/quota-status.json: Claude's reading (`claude`) and `blind` at the top level as
    before, plus a `labs` key for each lab other than claude that serves the project (design 5.5), or none when no
    lab does.
    A lab reading or ledger that cannot be read is null; this never raises for it."""
    status = {**(claude or {}), "blind": blind}
    out = {}
    for lab, entry in proc.effective_labs(central, project).items():
        roles = entry.get("roles")
        # ponytail: "*" passes lab_serves' role checks for any name, so "*" itself stands for every role
        if lab == "claude" or all(proc.lab_serves(central, project, project_name, lab, r)
                                  for r in (roles if isinstance(roles, list) else ["*"])):
            continue
        try:
            held_now = counts(lab, home)
        except (OSError, ValueError):  # ValueError: a torn ledger that is not UTF-8
            held_now = None
        out[lab] = {"reading": reading(lab, quota_dir) or None, "counts": held_now,
                    "max_stages_5h": entry.get("max_stages_5h"), "max_stages_7d": entry.get("max_stages_7d"),
                    "down": down(lab, home)}
    return json.dumps({**status, "labs": out} if out else status)


def seconds(text):
    """A time as event rows store it, in seconds, or None when it is not one."""
    try:
        return datetime.strptime(str(text), STAMP).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime(STAMP)


def waits(events, job, stage):
    """The job's `wait` rows since it last entered `stage`, oldest first. Every stage change, `job retry` included, is
    a row with `to`, so a new round or a retry starts a new wait."""
    found = []
    for r in events:
        if not isinstance(r, dict) or r.get("job") != job:
            continue
        if "to" in r and not r.get("type"):
            found = []
        elif r.get("type") == "wait" and r.get("stage") == stage:
            found.append(r)
    return found


def wait_expired(first_wait_at, entry, reset_at=None, now=None):
    """Whether a wait has lasted too long (design 5.6): past the lab's max_wait_hours, or past an hour after the reset
    the lab reported when that is later. Pass the reset of this lab's first wait: a later one slides on for as long as
    others keep the window full. One further ahead than the longest window is not believed, and a wait whose start or
    limit cannot be read is over."""
    now = time.time() if now is None else now
    first, reset = seconds(first_wait_at), seconds(reset_at)
    hours = entry.get("max_wait_hours", proc.LAB_DEFAULTS["max_wait_hours"])
    if first is None or first > now + HOUR or not number(hours):
        return True
    bound = first + hours * HOUR
    if reset is not None and reset <= first + WINDOWS["7d"]:
        bound = max(bound, reset + HOUR)
    return now > bound


def stage_start(central, project, project_name, lab, job, stage, agent, events, home=None, quota_dir=None, now=None,
                life=7800):
    """What an attempt of `agent` for a job in `stage` does on a lab other than claude (design 5.6), asked before each
    one with the project's parsed events.jsonl rows:
      ("run", ids)      one slot is reserved; stage_end() settles it, or lab_release(ids) when nothing started
      ("wait", row)     log `row` as the job's `wait` event and leave the job in its stage
      ("stop", reason)  stop the job: the lab was removed, the job is at its own cap, or it waited too long
    claude raises ValueError: it keeps run's quota gate, which ends the run, and its dollar budgets."""
    check(lab)
    if lab == "claude":
        raise ValueError("claude keeps run's own quota gate and budgets")
    if why := proc.lab_serves(central, project, project_name, lab, agent):
        return "stop", why
    if lab not in proc.LAB_ADAPTERS:
        return "stop", f"no adapter for lab {lab} in this HSF version"
    now = time.time() if now is None else now
    waited = waits(events, job, stage)
    hold = next((w for w in reversed(waited) if w.get("lab") == lab and (seconds(w.get("hold_until")) or 0) > now), None)
    if hold:  # the lab itself said when: trying sooner only takes another slot
        why = Refusal(hold.get("reason"), hold.get("reset_at"))
    else:
        ids, why = lab_reserve(central, project, project_name, lab, job, agent, 1, home, quota_dir, now, life)
        if ids:
            return "run", ids
        if getattr(why, "final", False):
            return "stop", why
    if waited:
        first, entry = waited[0].get("at"), proc.effective_labs(central, project)[lab]  # first: whatever lab it was for
        reset = next((w.get("reset_at") for w in waited if w.get("lab") == lab), getattr(why, "reset_at", None))
        if wait_expired(first, entry, reset, now):
            hours = "too many" if seconds(first) is None else int((now - seconds(first)) // HOUR)
            return "stop", f"waited {hours} hours in {stage} for {lab}, since {first}: {why}"
    return "wait", {"stage": stage, "agent": agent, "lab": lab, "reason": str(why),
                    "reset_at": getattr(why, "reset_at", None), "hold_until": hold and hold["hold_until"]}


def stage_end(lab, ids, row, stage, agent, home=None, now=None):
    """After an attempt that ran on a lab other than claude: its slots are used, whatever came of it. Returns None when
    its usage row's `class` is the stage's own affair, or the `wait` row to log when it is the lab's: a refused login
    (`config`) marks the lab down for every project, and a usage limit (`quota`) holds the stage until the reset the
    CLI reported, or for an hour. `class` must come from the CLI's own result: output can carry text from the code
    under build, and this can take a lab away from every job."""
    check(lab)
    now = time.time() if now is None else now
    lab_use(ids, home)
    wait = {"stage": stage, "agent": agent, "lab": lab, "reset_at": None, "hold_until": None}
    if row.get("class") == "config":
        why = f"the login was refused, or the CLI did not start, in a {agent} stage"
        mark_down(lab, why, home)
        return {**wait, "reason": f"lab {lab} is down: {why}; mend it, then `factory lab-reset {lab}`"}
    if row.get("class") == "quota":
        reset = seconds(row.get("retry_not_before"))
        reset = stamp(reset) if reset is not None and now < reset <= now + WINDOWS["7d"] else None
        until = reset or stamp(now + HOUR)
        return {**wait, "reason": f"lab {lab} reported its usage limit; held until {until}", "reset_at": reset,
                "hold_until": until}
    return None


def flat_row(row):
    """A usage row with no dollars when its lab is not claude (design 5.4): a flat-rate stage is counted in the ledger,
    and a dollar on it would use up budgets that only claude spends. 0, not null, because run, job and intake add
    up `cost_usd` as it is."""
    if row.get("lab", "claude") == "claude":
        return row
    return {**{k: v for k, v in row.items() if k != "estimated"}, "cost_usd": 0, "cost_status": "none"}


def separation_problem(central, project, project_name):
    """Why `separation` would stop jobs under this config, naming the missing piece, or None (RM-088, design 5.3).
    proc.labs_problem() leaves this to route, which finds out one paid intake at a time; asked at the start of a run,
    after labs_problem, it refuses first. `required` asks route's own proc.separate() for every tier, surface and
    grade a job can have, so the rule has one copy."""
    if why := proc.labs_problem(central, project, project_name):
        return why
    mode = proc.effective_separation(central, project)
    if mode == "off":
        return None
    for name, lab in proc.effective_labs(central, project).items():
        for family in (lab["family"], *lab["models"].values()):  # compared exactly: "Anthropic" would pass as another
            if family != family.strip().lower():
                return f"central labs.{name}: write the family {json.dumps(family)} in lowercase, with no spaces around it"
    if mode == "shadow":
        return None
    if "labs" not in central:
        return "separation: required needs the central labs block with a lab of another family"
    if "grades" not in central:
        return "separation: required needs the central grades block; without it every job runs on claude alone"
    cases = {}  # (code reviewer, builder, holdout) -> the first settings that give a job those
    # ponytail: every pair, so also a weak grade at a high tier, which route's bound() never assigns; that only refuses
    for tier, kinds in project["routing"].items():
        for surface, extra in [(None, {}), *project.get("surface_reviewers", {}).items()]:
            for grade, g in project.get("grades", central["grades"]).items():
                where = f"surface_reviewers.{surface}" if "code" in extra else f"routing.{tier}"
                cases.setdefault((extra.get("code", kinds["code"]), g["builder"], g.get("holdout")),
                                 (tier, f"{where} with grades.{grade}"))
    for (code, builder, holdout), (tier, where) in cases.items():
        agents = {"version": 2, "builder": builder, "holdout": holdout, "reviewers": {"code": code}}
        try:
            proc.separate(agents, tier, central, project, project_name, proc.holdouts_on(project))
        except ValueError as e:
            return f"{where}: {e}"
    return None
