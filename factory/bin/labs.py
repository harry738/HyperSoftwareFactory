"""The central lab ledger (RM-074, multi-lab design slice 7a): the stage count every project shares for each lab other
than claude, its lock, the headroom check, the lab-down marker, and what a stage on such a lab does when it starts
and ends: run, wait (never for ever) or stop the job. run does not call this yet: no other lab has an adapter.

Usage, from a script in factory/bin:
    import labs
    ids, why = labs.lab_reserve(central, project, project_name, lab, job, agent)  # ([ids], None) or ([], why)
    labs.lab_use(ids) / labs.lab_release(ids)  # after the stage ran / when it never started: None, or why not settled
    labs.mark_down(lab, reason); labs.down(lab); labs.reset(lab); labs.counts(lab)
    what, got = labs.stage_start(central, project, project_name, lab, job, stage, agent, events)  # before an attempt
    wait = labs.stage_end(lab, ids, labs.flat_row(row), stage, agent)  # after one: None, or the `wait` row to log
    labs.separation_problem(central, project, project_name)  # why `separation` would stop jobs, or None

State lives in <home>/labs/ (home defaults to $FACTORY_HOME): ledger.jsonl, labs.lock and <lab>.down. Nothing is read
or created at import. Every doubtful case refuses: a bad ledger line holds a slot of every lab and job until it is
mended, a reservation nobody settled counts as used, a ledger or quota reading that cannot be read refuses the
reservation, and a lab or limit that is not configured is never unlimited.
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
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:  # an int past any float
        return False


def parse(text):
    """json.loads, with ValueError for nesting too deep to read as well."""
    try:
        return json.loads(text)
    except RecursionError:
        raise ValueError("nested too deeply") from None


def shown(value):
    """`value`, or None when JSON text cannot carry it to every reader: a NaN or Infinity, which json.loads takes and
    also makes of 1e999, or nesting too deep to write where quota_status puts it."""
    try:
        json.dumps([[[value]]], allow_nan=False)
    except (ValueError, RecursionError):
        return None
    return value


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
        r = parse(line)
    except ValueError:
        return None
    ours = isinstance(r, dict) and isinstance(r.get("lab"), str) and {"project", "job"} <= r.keys()
    return r if ours and number(r.get("at")) and r.get("state") in STATES else None


def held(lines, lab, now):
    """(age, (project, job)) of each row that holds a slot of the lab: used, or reserved, as the stage behind a
    reservation nobody settled may have run, or run still. A line that is not a row may be a slot of any lab and job,
    so it counts as one used now, with None for its job.
    ponytail: age is from the reservation, so a stage that runs for over 5 hours leaves the 5h window before it ends;
    the 7d one still holds it."""
    for line in lines:
        if not line.strip():
            continue
        r = row(line)
        if r is None:
            yield 0, None
        elif r.get("lab") == lab and r["state"] != "released":
            yield now - r["at"], (r.get("project"), r.get("job"))


def reading(lab, quota_dir):
    """The lab's quota reading, {} when there is none (the stage caps are the backstop), or None when it cannot be
    read."""
    if quota_dir is None:
        quota_dir = Path(os.environ.get("QUOTA_FILE", "/run/quota/quota.json")).parent
    where = Path(quota_dir)
    try:
        r = parse((where / f"{lab}.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return r if isinstance(r, dict) else None


def lab_headroom(entry, project_name, lab, job, n, lines, home=None, quota_dir=None, now=None):
    """Why `n` more stages of job `job` may not run on `lab` now, naming the setting, or None (design 5.6). `entry` is
    the lab's effective config and `lines` the ledger's lines, read under the ledger lock."""
    check(lab)
    now = time.time() if now is None else now
    slots = list(held(lines, lab, now))
    mine, bad = (sum(who == whose for _, who in slots) for whose in ((project_name, job), None))
    if mine + n > entry["max_stages_per_job"]:  # first: a job that no wait can help must not wait for a window
        return Refusal(f"labs.{lab}.max_stages_per_job: {project_name} {job} has {mine} stages plus {n}, over the limit "
                       f"of {entry['max_stages_per_job']}", final=True)
    if (mark := down(lab, home)) is not None:
        return f"lab {lab} is down ({lab}.down: {mark.get('reason')}); reset the lab to clear it"
    quota = reading(lab, quota_dir)
    if quota is None:
        return f"the quota reading {lab}.json cannot be read, and it may say lab {lab} is full; mend or remove it"
    seen = [at for key in ("observed_at", "limited_at") if (at := seconds(quota.get(key))) is not None]
    for window, span in WINDOWS.items():
        key = f"quota_{window}_pct"
        pct = entry.get(key, proc.LAB_DEFAULTS[key])
        if not number(pct):
            return f"labs.{lab}.{key}: not set to a number, and a gate that is not a number is no gate"
        if window not in quota:  # nothing reported: the stage caps are the backstop
            continue
        w = quota[window] if isinstance(quota[window], dict) else {}
        used, reset = w.get("utilization"), seconds(w.get("reset_at"))
        if number(used) and used * 100 < pct and w.get("status") != "rejected":
            continue
        # with no reset reported, a window has passed once its whole length has since it was last seen; a reset in
        # another time format holds it for as long as that text sorts after now, too
        text = w.get("reset_at")
        ahead = isinstance(text, str) and text > stamp(now)
        if ahead or (reset if reset is not None else max(seen, default=math.inf) + span) > now:
            how = f"{used:.0%} used" if number(used) else "not shown to have room"
            until = text if ahead or reset is not None else f"{window} after a reading that gives no reset"
            return Refusal(f"labs.{lab}.{key}: the {window} window is {how} (the gate is at {pct}%) until {until}",
                           reset_at=None if reset is None else w["reset_at"])
    counted = {f"max_stages_{window}": (sum(age < span for age, _ in slots), f"in the last {window}")
               for window, span in WINDOWS.items()}
    for key, (have, where) in {**counted, "max_stages_per_job": (mine + bad, f"of {project_name} {job}")}.items():
        if have + n > entry[key]:
            damage = f"; {bad} of them are lines of ledger.jsonl that cannot be read, and count until it is mended"
            return (f"labs.{lab}.{key}: {have} stages {where} plus {n} is over the limit of {entry[key]}"
                    + (damage if bad else ""))
    return None


def lab_reserve(central, project, project_name, lab, job, agent, n=1, home=None, quota_dir=None, now=None):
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
    try:
        labs.mkdir(parents=True, exist_ok=True)
        with ledger_lock(labs) as ledger:
            text = read(ledger)
            if why := lab_headroom(entry, project_name, lab, job, n, text.splitlines(), home, quota_dir, now):
                return [], why
            rows = [{"id": uuid.uuid4().hex, "lab": lab, "project": project_name, "job": job, "agent": agent, "at": now,
                     "state": "reserved"} for _ in range(n)]
            with ledger.open("a", encoding="utf-8", newline="\n") as f:
                f.write("\n" if text and not text.endswith("\n") else "")
                f.writelines(json.dumps(r) + "\n" for r in rows)
    except (OSError, ValueError) as e:  # ValueError: not UTF-8
        return [], f"the lab ledger in {labs} cannot be read or written: {e}"
    return [r["id"] for r in rows], None


def settle(ids, state, home):
    """Set `state` on the reserved rows whose id is in `ids`, rewriting the ledger in one replace. Lines that are not
    rows are written back unchanged: dropping one could free a real slot. Returns None, or why the ledger could not be
    settled: it is as it was, so the slots stay reserved, which counts as used."""
    labs, ids = folder(home), set(ids)
    try:
        if not labs.is_dir():
            return None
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
    except (OSError, ValueError) as e:  # ValueError: not UTF-8
        return f"the lab ledger in {labs} cannot be read or written, so its slots stay reserved: {e}"
    return None


def lab_use(ids, home=None):
    """The stages behind these reservations ran: their slots stay held for the windows. None, or why not settled."""
    return settle(ids, "used", home)


def lab_release(ids, home=None):
    """The stages behind these reservations never ran: their slots are free again. None, or why not settled."""
    return settle(ids, "released", home)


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
        mark = shown(parse(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as e:
        if isinstance(e, FileNotFoundError) and not path.is_symlink():  # a link to nothing takes mark_down's place
            return None
        return {"at": None, "reason": f"the marker {path.name} cannot be read: {e}"}
    return mark if isinstance(mark, dict) else {"at": None, "reason": f"the marker {path.name} is not a usable object"}


def reset(lab, home=None):
    """Remove the lab's down marker; whether there was one."""
    check(lab)
    try:
        (folder(home) / f"{lab}.down").unlink()
        return True
    except FileNotFoundError:
        return False


def counts(lab, home=None, now=None):
    """The slots of the lab held in each window, {"5h": n, "7d": n}, read under the ledger lock, or None when the
    ledger cannot be read."""
    check(lab)
    now = time.time() if now is None else now
    labs = folder(home)
    try:
        if not labs.is_dir():
            return {window: 0 for window in WINDOWS}
        with ledger_lock(labs) as ledger:
            slots = list(held(read(ledger).splitlines(), lab, now))
    except (OSError, ValueError):  # ValueError: not UTF-8
        return None
    return {window: sum(age < span for age, _ in slots) for window, span in WINDOWS.items()}


def quota_status(claude, blind, central, project, project_name, home=None, quota_dir=None):
    """The text of work/<project>/quota-status.json: Claude's reading (`claude`) and `blind` at the top level as
    before, plus a `labs` key for each lab other than claude that serves the project (design 5.5), or none when no
    lab does.
    A lab reading or ledger that cannot be read is null, and so is a reading JSON cannot carry (Claude's is left out):
    the dashboard could then parse none of the text. This never raises for any of them."""
    status = {**(shown(claude) or {}), "blind": blind}
    out = {}
    for lab, entry in proc.effective_labs(central, project).items():
        roles = entry.get("roles")
        # ponytail: "*" passes lab_serves' role checks for any name, so "*" itself stands for every role
        if lab == "claude" or all(proc.lab_serves(central, project, project_name, lab, r)
                                  for r in (roles if isinstance(roles, list) else ["*"])):
            continue
        out[lab] = {"reading": shown(reading(lab, quota_dir)) or None, "counts": counts(lab, home),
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


def wait_expired(first_wait_at, entry, resets=(), now=None):
    """Whether a wait has lasted too long (design 5.6): past the lab's max_wait_hours, or past an hour after the latest
    of `resets`, the times the lab reported, when that is later. One further from the first wait than the longest window
    is not believed: a reset slides on for as long as others keep the window full, and the wait must end. A wait whose
    start or limit cannot be read is over."""
    now = time.time() if now is None else now
    first = seconds(first_wait_at)
    hours = entry.get("max_wait_hours", proc.LAB_DEFAULTS["max_wait_hours"])
    if first is None or first > now + HOUR or not number(hours) or not number(hours * HOUR):
        return True
    believed = [r for r in map(seconds, resets) if r is not None and r <= first + WINDOWS["7d"]]
    return now > max([first + hours * HOUR, *(r + HOUR for r in believed)])


def stage_start(central, project, project_name, lab, job, stage, agent, events, home=None, quota_dir=None, now=None):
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
    rows = waits(events, job, stage)
    # a row ahead of a clock that was set back starts no wait, the next one does; an unreadable time stays, and ends it
    waited = [w for w in rows if (seconds(w.get("at")) or 0) <= now]
    hold = next((w for w in reversed(rows) if w.get("lab") == lab and (seconds(w.get("hold_until")) or 0) > now), None)
    if hold:  # the lab itself said when: trying sooner only takes another slot
        why = Refusal(hold.get("reason"), hold.get("reset_at"))
    else:
        ids, why = lab_reserve(central, project, project_name, lab, job, agent, 1, home, quota_dir, now)
        if ids:
            return "run", ids
        if getattr(why, "final", False):
            return "stop", why
    if waited:
        first = min(waited, key=lambda w: seconds(w.get("at")) or 0).get("at")  # whatever lab it was for
        resets = [w.get("reset_at") for w in waited if w.get("lab") == lab] + [getattr(why, "reset_at", None)]
        if wait_expired(first, proc.effective_labs(central, project)[lab], resets, now):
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
    wait = None
    if row.get("class") == "config":
        why = f"the login was refused, or the CLI did not start, in a {agent} stage"
        mark_down(lab, why, home)  # before the slot, whose ledger may fail; a marker that cannot be written raises
        wait = {"reason": f"lab {lab} is down: {why}; mend it, then `factory lab-reset {lab}`", "reset_at": None,
                "hold_until": None}
    elif row.get("class") == "quota":
        reset = seconds(row.get("retry_not_before"))
        reset = stamp(reset) if reset is not None and now < reset <= now + WINDOWS["7d"] else None
        until = reset or stamp(now + HOUR)
        wait = {"reason": f"lab {lab} reported its usage limit; held until {until}", "reset_at": reset,
                "hold_until": until}
    lab_use(ids, home)  # not settled, the slot stays reserved, and the next reservation names the ledger's trouble
    return wait and {"stage": stage, "agent": agent, "lab": lab, **wait}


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
    grade a job can have, so the rule has one copy; it also refuses a builder whose family is `unverified`, which
    separate() lets pass: no reviewer can be shown to be of another family than one nobody knows."""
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
    eff = proc.effective_labs(central, project)
    for (code, builder, holdout), (tier, where) in cases.items():
        if proc.ref_family(builder, eff) == "unverified":
            return f"{where}: the builder {builder} is of an unverified family, which no reviewer is independent of"
        agents = {"version": 2, "builder": builder, "holdout": holdout, "reviewers": {"code": code}}
        try:
            proc.separate(agents, tier, central, project, project_name, proc.holdouts_on(project))
        except ValueError as e:
            return f"{where}: {e}"
    return None
