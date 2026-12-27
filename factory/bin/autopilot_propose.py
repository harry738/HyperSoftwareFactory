"""The roadmap autopilot's intake steps (RM-025): trusted signals in, reviewed changes to roadmap.json out.
Design: reference/design/rm024-autopilot.md, section 4.5.

A module for factory/bin/autopilot, not a command, and nothing calls it yet. The caller has passed the gate and holds
autopilot.lock, and FACTORY_HOME and FACTORY_PROJECT name the project, as for every engine script.

  collect(settings)   reads the trusted signals: GitHub issues, job records, CI records and grades. No model.

`settings` is the project's effective `autopilot` block. A step runs only when its `mode` is `dry-run` or `on`.
Each step returns the fields of its runs.jsonl row. Refused means the step stopped with nothing changed; its text is
the row's reason.
"""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import proc  # helpers shared by the factory scripts, factory/bin/proc.py

BIN = Path(__file__).resolve().parent
LIMIT = 1000  # ponytail: one list call, so a project with this many open issues cannot be collected
# Every signal kind, first match first: a ref that fits two kinds is one signal of the earlier one. The value is the
# roadmap item `source` it maps to; the script picks it, never the model.
KINDS = {"ci": "ci", "review-followup": "review-followup", "failed-job": "failed-job", "grading": "ci",
         "operator": "operator"}
BAD_GRADES = ("hot-fixed", "reverted")  # the worse one last
MARKER = "Written by the roadmap autopilot"  # how the body of every issue the autopilot files starts
SIGNAL_CHARS = 4000  # of one signal's text a model sees
SIGNAL_ID = re.compile(r"S-\d{4}-\d\d-\d\d-\d{3,}", re.A)


class Refused(Exception):
    """The step stopped and changed nothing. The message is the reason for its runs.jsonl row."""


_scripts = {}


def script(name):
    """factory/bin/<name>, an engine script with no extension, as a module: its rules are used here, not copied."""
    if name not in _scripts:
        loader = importlib.machinery.SourceFileLoader(f"autopilot_{name}", str(BIN / name))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        _scripts[name] = module
    return _scripts[name]


def places():
    """The project's files: proc.layout()'s, and the autopilot's beside config.json, where no job container sees them."""
    where = proc.layout()
    conf = where["config"].parent
    return SimpleNamespace(**where, state=conf / "autopilot")


def mode(settings):
    """`dry-run` or `on`. Anything else, a missing mode too, refuses the step."""
    got = settings.get("mode")
    if got not in ("dry-run", "on"):
        raise Refused(f"mode is {json.dumps(got)}, not dry-run or on")
    return got


def stamp(now):
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def rows(path):
    """Every row of a JSON Lines file, or [] when there is none. One that is not whole refuses the step: what a
    ledger said is never guessed."""
    try:
        text = path.read_text(encoding="utf-8")
        found = [json.loads(line) for line in text.split("\n") if line.strip()]
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise Refused(f"{path.name} cannot be read ({type(e).__name__})") from None
    if (text and not text.endswith("\n")) or not all(isinstance(r, dict) for r in found):
        raise Refused(f"{path.name} is not whole JSON Lines")
    return found


def append(path, new):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write("".join(json.dumps(row) + "\n" for row in new))


def scrub(text):
    """text as it may leave the factory home: no token, local path, @mention or control character."""
    return script("job").publishable({}, text, len(text) * 9 + 99)  # never cut here: publishable keeps the end


def one_line(text, limit=300):
    """The first line of text that says something, scrubbed, with nothing in it that is not printable."""
    line = next((x for x in (text or "").splitlines() if x.strip()), "")
    return " ".join("".join(c if c.isprintable() else " " for c in scrub(line)).split())[:limit]


# ---- Collect ---------------------------------------------------------------


def gh(where, *args):
    """The output of one read-only gh call in the project's clone. Any failure refuses the step."""
    name = f"gh {args[0]} {args[1]}"
    try:
        res = subprocess.run([*shlex.split(os.environ.get("FACTORY_GH", "gh")), *args], cwd=where.repo,
                             capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(f"{name} did not run ({type(e).__name__})") from None
    if res.returncode != 0:
        raise Refused(f"{name} failed: {one_line(res.stderr.decode('utf-8', 'replace'))}")
    try:
        return res.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"{name} printed output that is not UTF-8") from None


def trusted(where, config):
    """The operator (the login gh runs as) and the project's `trusted_logins`: factory/bin/policy's rule, except that
    not knowing who the operator is stops the step."""
    me = gh(where, "api", "user", "--jq", ".login").strip()
    if not me:
        raise Refused("gh does not say who the operator is")
    more = config.get("trusted_logins", [])
    return {me, *(x for x in (more if isinstance(more, list) else []) if isinstance(x, str) and x)}


def open_issues(where):
    try:
        found = json.loads(gh(where, "issue", "list", "--state", "open", "--limit", str(LIMIT), "--json",
                              "number,title,body,author,labels,url"))
        whole = isinstance(found, list) and all(type(i["number"]) is int and isinstance(i["title"], str) for i in found)
        found = [SimpleNamespace(number=i["number"], title=i["title"], body=str(i["body"] or ""), url=str(i["url"]), raw=i,
                                 author=(i["author"] or {}).get("login"), labels={x["name"] for x in i["labels"]})
                 for i in found]
        if not whole:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise Refused("gh issue list did not print a list of issues") from None
    if len(found) >= LIMIT:
        raise Refused(f"gh issue list returned {len(found)} rows, the limit, so the list may be cut short")
    return found


def read_jobs(where):
    """{job id: (its record, its folder)}."""
    jobs = {}
    for path in sorted(where.jobs.glob("*/job.json")):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            job = None
        if not (isinstance(job, dict) and isinstance(job.get("id"), str) and isinstance(job.get("stage"), str)):
            raise Refused(f"{path.parent.name}/job.json is not a job record")
        jobs[job["id"]] = job, path.parent
    return jobs


def failed(where, job, folder):
    """Whether a stopped job is a failure. An approved job whose PR is open waits for the operator's merge, which is how
    every good job ends in supervised mode, and one whose PR a person merged only waits for the queue to notice."""
    if job["stage"] in ("rejected", "needs-info"):
        return True
    if job["stage"] != "needs-human":
        return False
    if not job.get("pr"):
        return True
    try:
        state = json.loads(gh(where, "pr", "view", str(job["pr"]), "--json", "state"))["state"]
    except (ValueError, TypeError, KeyError):
        raise Refused(f"gh pr view did not give the state of PR #{job['pr']}") from None
    decision = folder / "decision.md"
    approved = not job.get("stopped_in") and decision.exists() and \
        decision.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0].strip() == "APPROVE"
    return state != "MERGED" and not (approved and state == "OPEN")


def stop_reason(job, folder):
    """The first line of why the job stopped, from the file factory/bin/job kept it in."""
    try:
        if job["stage"] == "rejected" and (folder / "rejection.md").exists():  # REJECTED, who, then the reason
            why = (folder / "rejection.md").read_text(encoding="utf-8").split("\n\n", 2)[2:]
            return one_line(why[0] if why else "")
        name, heading = {"needs-human": ("decision.md", "Why"), "needs-info": ("intake.md", "Questions"),
                         "rejected": ("intake.md", "Why")}[job["stage"]]
        return one_line(script("job").section(folder / name, heading))
    except (OSError, ValueError):
        return ""


def read_url(path):
    """The issue URL the engine recorded in path, or None when it has filed no such issue."""
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise Refused(f"{path.name} cannot be read ({type(e).__name__})") from None


def bad_grades(where):
    """{PR: (grade, job id)} for the merges graded reverted or hot-fixed, by factory/bin/grade or by the autopilot,
    whose rows say `failure: reverted` or `ok: hot-fixed` as an outcome. The worse verdict on a PR wins."""
    found = {}
    for path in (where.jobs / "grading.jsonl", where.state / "grades.jsonl"):
        for row in rows(path):
            grade = str(row.get("grade") or row.get("outcome")).rsplit(": ", 1)[-1]
            if grade not in BAD_GRADES:
                continue
            if type(row.get("pr")) is not int:
                raise Refused(f"{path.name} has a {grade} row with no PR number")
            if BAD_GRADES.index(grade) >= BAD_GRADES.index(found.get(row["pr"], BAD_GRADES)[0]):
                found[row["pr"]] = grade, row.get("job")
    return found


def candidates(where, config, kinds):
    """(kind, ref, title, text, cited item) for everything that is a signal now, before one ref is made one signal."""
    job, cites = script("job"), script("roadmap").citation
    jobs = read_jobs(where)
    records = [j for j, _ in jobs.values()]
    who, flaky, alert = trusted(where, config), read_url(job.FLAKE_ISSUE), read_url(where.state / "stopped-issue")
    queue = (config.get("labels") or {}).get("queue", "factory")
    for i in open_issues(where):
        # Every issue the engine and the autopilot file is by the operator's login. The autopilot's own never come
        # back as signals of any kind, or it would feed itself.
        if i.author not in who or i.url == alert or "autopilot" in i.labels or i.body.startswith(MARKER):
            continue
        kind = "ci" if i.url == flaky else "review-followup" if job.is_followup_issue(i.raw, records) else "operator"
        if kind == "operator" and (queue in i.labels or cites(i.title)):  # queued, or already an item's
            continue
        yield kind, f"#{i.number}", i.title, i.body, cites(i.title)
    try:
        stopped = {str(k): ", ".join(f"#{n}" for n in v) for k, v in job.stopped_checks().items()}
    except (OSError, ValueError, TypeError, AttributeError):
        raise Refused("stopped-checks.json cannot be read") from None
    for name, prs in stopped.items():
        yield "ci", f"check:{one_line(name)}", f"{name} stopped the line", f"{name} stopped the line on {prs}", None
    for record, folder in jobs.values() if "failed-job" in kinds else ():  # only then is a gh call per PR worth it
        if failed(where, record, folder):
            stage = record["stage"] + (f", stopped in {record['stopped_in']}" if record.get("stopped_in") else "")
            title = str(record.get("title") or record["id"])
            yield ("failed-job", f"job:{record['id']}", title,
                   f"{title}\nThe job ended {stage}: {stop_reason(record, folder) or 'no reason recorded'}", cites(title))
    for pr, (grade, name) in bad_grades(where).items():
        title = str(jobs[name][0].get("title") or "") if name in jobs else ""
        yield "grading", f"#{pr}", f"PR #{pr} was {grade}", f"PR #{pr} was {grade} after it merged. {title}", cites(title)


def collect(settings, now=None):
    """(row, found). found is every signal that is true now, each with its id, kind, ref, title, cited item and the
    text a model may see. A signal seen for the first time is appended to signals.jsonl, without its text."""
    mode(settings)
    where, now = places(), now or datetime.now(timezone.utc)
    kinds = settings.get("intake_sources", list(KINDS))
    if not isinstance(kinds, list) or not all(isinstance(k, str) and k in KINDS for k in kinds):
        raise Refused(f"intake_sources: must be a list of {', '.join(sorted(KINDS))}")
    try:
        config = proc.json_object(where.config)
    except ValueError:
        raise Refused("config.json cannot be read") from None

    log = where.state / "signals.jsonl"
    seen = rows(log)
    if not all(isinstance(s.get("id"), str) and SIGNAL_ID.fullmatch(s["id"]) and s.get("kind") in KINDS
               and isinstance(s.get("ref"), str) for s in seen):
        raise Refused("signals.jsonl holds a row that is not a signal")
    ids = {(s["kind"], s["ref"]): s["id"] for s in seen}
    day = now.strftime("%Y-%m-%d")
    last = max((int(s["id"].rsplit("-", 1)[1]) for s in seen if s["id"].startswith(f"S-{day}-")), default=0)

    first = {}  # ref -> its candidate of the earliest kind; the sources that are off still take their refs
    for found in sorted(candidates(where, config, kinds), key=lambda c: list(KINDS).index(c[0])):
        first.setdefault(found[1], found)
    found, new = [], []
    for kind, ref, title, text, item in first.values():
        if kind not in kinds:
            continue
        signal = {"id": ids.get((kind, ref)), "kind": kind, "ref": ref, "title": one_line(title), "item": item}
        if signal["id"] is None:
            last += 1
            signal["id"] = f"S-{day}-{last:03d}"
            new.append({"id": signal["id"], "kind": kind, "ref": ref, "seen": stamp(now), "title": signal["title"],
                        "text_sha256": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest(),
                        "text_chars": len(text), "item": item})
        found.append({**signal, "text": scrub(text)[:SIGNAL_CHARS]})  # scrubbed whole, so no cut token slips by
    append(log, new)  # last: nothing is written unless every read above was whole
    return {"step": "collect", "outcome": "ok", "reason": None, "stages": 0, "new": len(new), "live": len(found)}, found
