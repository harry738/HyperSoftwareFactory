#!/usr/bin/env python3
"""One dashboard, a board per project.

Usage:
    python scripts/factory-dashboard.py [port]      (default 8020)

Serves factory/dashboard-pixel.html at / (the previous layout, factory/dashboard.html, at
/dashboard.html) with a tab per project, from two places:

- config/projects.yaml (per-repo installs): a board reads <path>/factory/jobs/,
  where `path` is the project's local checkout. A project with no `path` gets a
  tab that says so.
- the central factory home, $FACTORY_HOME (default ~/factory-home): each
  projects/<project>/config.json gets a board reading work/<project>/jobs/.

Each tab lists the repo's pull requests, read with the GitHub CLI (`gh`, signed in).
The project list is read again each time the page loads. A factory home made by `factory test-drive`
(it holds a test-drive file) is flagged, and the page says it runs on stand-ins; start the dashboard
on it with the command test-drive prints, so FACTORY_GH and FACTORY_CLAUDE name the stand-ins too.
On such a home config/projects.yaml is not read, so only the test drive's project shows, and its
Settings checklist is checked again in the background, so Settings opens at once.

/<slug>/settings.json is a central project's settings, read-only: its config.json with
secrets hidden, the readiness checklist from `factory check <project> --json`, and
today's spend (UTC) against its daily budget, and the subscription quota gate's last reading
(work/<project>/quota-status.json, which factory/bin/run writes after each stage). (Readiness's
one write, an empty-body no-op PATCH on the queue label, proves the token has label write access:
Issues or Pull requests.) POST /<slug>/fix {"id", "approval"} is the Settings page's Fix
button: it runs `factory setup <project> --fix <id>` after the operator confirms the change it
shows. POST /<slug>/retry and /<slug>/stop {"job"[, "approval"]} are a job's RETRY and STOP
buttons (RM-094): without an approval they preview what would happen and the approval for
exactly that; with one they run `factory job <project> retry <job> <approval>`, or re-check the
approval against job.json and run `factory job <project> stop <job>`. POST /<slug>/feedback {"job",
"text"[, "approval"]} is the drawer's FEEDBACK for a job waiting for a person: the approval binds its
stage, round, PR and the exact text; re-checked against job.json, the text goes on stdin to `factory
job <project> feedback <job>`, the path a `/factory` PR comment takes. POST /<slug>/pause and /<slug>/resume
{["approval"]} create and remove work/<project>/stop, which `factory loop` reads between runs and the gate
reads during checks; the approval binds whether it exists. POST /<slug>/sync {["approval"]} runs `factory roadmap
<project> sync`; the approval binds roadmap.json's bytes. POST /<slug>/roadmap/edit {"id", "command"[, "reason"][,
"approval"]} is the Roadmap view's PIN / UNPIN, BLOCK / UNBLOCK and CLOSE: `command` is one of pin, unpin, block,
unblock, close-done and close-superseded (with a "reason" of 1-500 printable characters); the approval binds
roadmap.json's bytes and the exact command, ID and reason; re-checked, one edit of a project at a time, it runs
`factory roadmap <project> <command> <id>` with FACTORY_ROADMAP_ORIGIN=dashboard, so the edit log says `dashboard`.
The dashboard only reads roadmap.json: that subprocess is its one writer. These are the only writes, and only from
this machine.

/<slug>/roadmap.json is a central project's roadmap.json items, each with the status, rank and readiness
the last `factory roadmap <project> sync` wrote to roadmap.status.json, for the Roadmap view. Read-only.

/<slug>/evidence.json maps each of a central project's jobs to its evidence bundle's state (RM-091): pass, fail
with the problem, or missing (no bundle, or one from an earlier round), from `evidence.verify()`. The badge re-hashes
the holdouts log and mutation lines the bundle names, as `factory evidence verify` and `factory status` do. Read-only; verify needs only evidence.allowed_signers, never the
signing key.

/analytics.html is the Analytics view (RM-068). It reads /<slug>/analytics.json?days=7|30|90, from the project's job files,
and /<slug>/analytics-github.json?days=...[&author=<login>], from GitHub with `gh api` (pull requests, review comments, CI runs;
kept for ANALYTICS_TTL seconds; the author filters the PRs and their comments, not the CI runs). Read-only.

config/projects.yaml is gitignored: this repo is public, and the registry names
real projects and paths on your machine. config/projects.example.yaml shows its shape.

Requires PyYAML (pip install -r requirements.txt) for config/projects.yaml. Listens on localhost only, unless
FACTORY_DASHBOARD_READONLY=1, which refuses every POST, and FACTORY_DASHBOARD_BIND names another address: the
opt-in console container (RM-057, deploy/README.md), published on the host's 127.0.0.1 only.
"""
import hashlib, ipaddress, json, os, re, shlex, subprocess, sys, threading, time
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "factory" / "bin"))
import proc  # noqa: E402  kill_tree, for a factory check that runs too long
import analytics  # noqa: E402  the Analytics view
import evidence  # noqa: E402  verify, for the evidence badge

FACTORY_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.environ.get("FACTORY_REGISTRY") or FACTORY_ROOT / "config" / "projects.yaml")  # test-drive names none
HOME = Path(os.environ.get("FACTORY_HOME") or Path.home() / "factory-home")  # as factory/bin/factory
READ_ONLY = os.environ.get("FACTORY_DASHBOARD_READONLY") == "1"  # RM-057: no writes at all
BIND = os.environ.get("FACTORY_DASHBOARD_BIND", "127.0.0.1")
GH = shlex.split(os.environ.get("FACTORY_GH", "gh"))
PR_TTL = 60  # seconds; the page polls every 2s and GitHub rate-limits
pr_cache = {}  # repo -> (fetched at, payload)
FACTORY = [sys.executable, str(FACTORY_ROOT / "factory" / "bin" / "factory")]
CHECK_TTL, CHECK_TIMEOUT = 60, 45  # seconds; the checklist asks gh several times, so a slow gh must not hang the page
FIX_TIMEOUT = 120  # seconds; a fix re-reads the checklist, then may push a branch and open a PR
JOB_TIMEOUT = 60  # seconds; `job retry` and `job stop` read the job's head and label the issue
STOP_WHY = "Stopped by the operator from the dashboard."
FEEDBACK_LIMIT = 4000  # characters of feedback text; the POST body may be up to FEEDBACK_BODY bytes
FEEDBACK_BODY = 16384  # JSON escapes a non-ASCII character as 6 bytes
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # feedback is text: newlines and tabs only
WAITING = {"merged", "rejected", "needs-info", "needs-human"}  # as factory/bin/job: `job stop` refuses these
ANALYTICS_TTL = 600  # seconds; one read is up to 30 GitHub calls
analytics_cache = {}  # (repo, days) -> (fetched at, what analytics.fetch read)
analytics_lock = threading.Lock()  # one read of GitHub at a time
check_cache = {}  # project -> (fetched at, rows or {"error": ...})
check_locks = {}  # project -> Lock: one factory check at a time, so requests during a slow one wait for it
sync_locks = {}  # project -> Lock: refuses a second SYNC at once; roadmap.lock makes any other sync wait
edit_locks = {}  # project -> Lock: one roadmap edit at a time, so a second approval of the same bytes is re-checked after the first
EDITS = {"pin": ("pin",), "unpin": ("unpin",), "block": ("block",), "unblock": ("unblock",), "close-done": ("close", "done"),
         "close-superseded": ("close", "superseded")}  # the Roadmap view's buttons; never set, add, reopen or evidence
EDIT_CHANGES = {"pin": "sets pinned to true", "unpin": "sets pinned to false", "block": "sets never_queue to true",
                "unblock": "sets never_queue to false", "close-done": "closes it as done"}
REASON_LIMIT = 500  # characters of a superseded reason: one printable line
ROADMAP_ID = re.compile(r"[A-Z][A-Za-z0-9.-]*")  # as factory/bin/roadmap's ID and valid_id()
verified = {}  # bundle path -> (bundle stat, (problem, commit entry, entries to re-hash)): the page polls every 2s
SECRET = re.compile(r"token|secret|password|passwd|api[_-]?key|authorization|credential|private[_-]?key|auth[_-]?config", re.I)
HIDDEN = "[hidden]"


def config_repo(conf):
    """The repo a central project's config.json names, or None if it cannot be read."""
    try:
        return json.loads(conf.read_text(encoding="utf-8")).get("repo")
    except (OSError, ValueError):
        return None


def test_drive():
    """Is HOME a home made by `factory test-drive` (it holds a test-drive file)?"""
    return (HOME / "test-drive").is_file()


def load_projects():
    """slug -> {"name", "repo", "jobs": Path to the project's jobs, or None}. On a test-drive home the registry
    is left out: its real projects would come first on the page, and their names would be on screen."""
    config = {}
    if CONFIG_PATH.exists() and not test_drive():
        import yaml  # only for the registry; the console container has none and no PyYAML
        config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    out = {}
    for slug, p in (config.get("projects") or {}).items():
        factory = Path(p["path"]).expanduser() / "factory" if p.get("path") else None
        out[slug] = {"name": p.get("name") or slug, "repo": p.get("repo"),
                     "jobs": factory / "jobs" if factory and factory.is_dir() else None}
    for conf in sorted(HOME.glob("projects/*/config.json")):
        slug = name = conf.parent.name
        repo = config_repo(conf) or out.get(slug, {}).get("repo")
        if slug in out:
            if out[slug]["jobs"]:  # installed both ways: keep both boards
                slug, name = f"{slug}-central", f"{out[slug]['name']} (central)"
            else:
                name = out[slug]["name"]
        # The jobs directory appears with the first job; until then the board is empty.
        out[slug] = {"name": name, "repo": repo, "jobs": HOME / "work" / conf.parent.name / "jobs",
                     "project": conf.parent.name}  # the page shows the central commands
    return out


def check_state(rollup):
    """One word for a PR's checks: fail, pending, pass, or none."""
    states = [c.get("conclusion") or c.get("state") or "PENDING" for c in rollup or []]
    if any(s in ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE") for s in states):
        return "fail"
    if any(s in ("PENDING", "EXPECTED") for s in states):
        return "pending"
    return "pass" if states else "none"


def pull_requests(repo):
    at, payload = pr_cache.get(repo, (0, None))
    if time.time() - at < PR_TTL:
        return payload
    # ponytail: the newest 50 PRs in any state; page through them when a repo outgrows that
    cmd = [*GH, "pr", "list", "--repo", repo, "--state", "all", "--limit", "50", "--json",
           "number,title,url,state,isDraft,reviewDecision,mergeable,updatedAt,statusCheckRollup"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=30)
        if r.returncode:
            payload = {"error": r.stderr.strip() or f"gh exited {r.returncode}"}
        else:
            prs = json.loads(r.stdout)
            for pr in prs:
                pr["checks"] = check_state(pr.pop("statusCheckRollup", None))
            payload = {"prs": prs}
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        payload = {"error": str(e)}
    pr_cache[repo] = (time.time(), payload)
    return payload


def github_analytics(repo, days, author=None):
    """The GitHub half of the Analytics view, or {"error": ...}. An error is not kept, so a reload asks again."""
    if not repo:
        return {"error": "this project names no GitHub repo"}
    try:
        with analytics_lock:
            at, raw = analytics_cache.get((repo, days), (0, None))
            if raw is None or time.time() - at >= ANALYTICS_TTL:
                raw = analytics.fetch(repo, days, GH)
                analytics_cache[(repo, days)] = (time.time(), raw)
        return analytics.github(raw, days, author=author)
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as e:
        return {"error": f"GitHub could not be read: {e}"}


def redact(value):
    """A copy of config.json with every value under a secret-looking key, at any depth, replaced."""
    if isinstance(value, dict):
        return {k: HIDDEN if SECRET.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def short_repo(repo):
    """A local-path repo (a test-drive's origin) by its folder name only: no user names on screen."""
    if isinstance(repo, str) and re.match(r"[A-Za-z]:[\\/]|[/\\~]", repo):
        return "\u2026/" + re.split(r"[\\/]", repo.rstrip("\\/"))[-1]
    return repo


def redact_config(config):
    out = redact(config)
    if "repo" in out:
        out["repo"] = short_repo(out["repo"])
    # An MCP server's headers and env carry its credentials whatever their names, so all their values go.
    # ponytail: a secret written into a server's url or args is still shown; put it in headers or env.
    mcp = out.get("mcp") if isinstance(out.get("mcp"), dict) else {}
    for entry in mcp.values():
        places = [entry, entry.get("server")] if isinstance(entry, dict) else []
        for place in (p for p in places if isinstance(p, dict)):
            for key in ("headers", "env"):
                if key in place:  # the names stay, so the operator can see which ones are set
                    place[key] = {k: HIDDEN for k in place[key]} if isinstance(place[key], dict) else HIDDEN
    return out


def readiness(project, max_age=CHECK_TTL):
    """The rows of `factory check <project> --json`, or {"error": ...}; cached for max_age seconds.
    A fresh cached answer does not wait for a check that is running."""
    at, payload = check_cache.get(project, (0, None))
    if time.time() - at < max_age:
        return payload
    with check_locks.setdefault(project, threading.Lock()):
        at, payload = check_cache.get(project, (0, None))
        if time.time() - at < max_age:
            return payload
        try:
            payload = run_check(project)
        except subprocess.TimeoutExpired:
            payload = {"error": f"factory check took longer than {CHECK_TIMEOUT}s (is gh slow or waiting?)"}
        except (OSError, ValueError) as e:
            payload = {"error": str(e)}
        check_cache[project] = (time.time(), payload)
        return payload


def keep_ready():
    """Check each central project again before its cached checklist is CHECK_TTL old, so Settings opens at once."""
    while True:
        for p in list(Handler.projects.values()):
            if p.get("project"):
                readiness(p["project"], max_age=CHECK_TTL / 2)
        time.sleep(CHECK_TTL / 4)


def job_id_ok(job_id):
    """A job id: ASCII digits, a dash, then 1-80 of [a-z0-9-]. String ops for the digits, so no regex can backtrack."""
    if not isinstance(job_id, str):
        return False
    num, dash, rest = job_id.partition("-")
    return bool(dash) and num.isascii() and num.isdigit() and re.fullmatch(r"[a-z0-9-]{1,80}", rest) is not None


def run_factory(args, timeout, stdin=None, env=None):
    """Run `factory <args>`, with `stdin` as its input and `env` added to its environment: {"ok", "output"}. On
    timeout the process tree is stopped."""
    try:
        with subprocess.Popen([*FACTORY, *args], stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                              errors="replace", env={**os.environ, "FACTORY_HOME": str(HOME), "PYTHONIOENCODING": "utf-8", **(env or {})},
                              start_new_session=True) as child:  # utf-8 both ways: feedback text on stdin
            try:
                out, _ = child.communicate(stdin, timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill_tree(child.pid)
                child.communicate()
                return {"ok": False, "output": f"factory {args[0]} took longer than {timeout}s and was stopped"}
    except OSError as e:
        return {"ok": False, "output": str(e)}
    return {"ok": child.returncode == 0, "output": out.strip()}


def run_fix(project, row, approval):
    """Run `factory setup <project> --fix <row> --approve <approval>`: {"ok", "output"}. The cached checklist is
    dropped, so the page's next read shows the row as it is now."""
    with check_locks.setdefault(project, threading.Lock()):  # not while a check of the same project runs
        try:
            return run_factory(["setup", project, "--fix", row, "--approve", approval], FIX_TIMEOUT)
        finally:
            check_cache.pop(project, None)


def run_retry(project, job_id, approval):
    """RETRY: without an approval, `job retry <job>`'s preview and the approval it prints; with one, `job retry
    <job> <approval>`, which re-checks it against the job as it is now and logs the check to events.jsonl."""
    if approval:
        return run_factory(["job", project, "retry", job_id, approval], JOB_TIMEOUT)
    out = run_factory(["job", project, "retry", job_id], JOB_TIMEOUT)
    found = re.search(rf"job retry {re.escape(job_id)} ([0-9a-f]{{16}})\s*$", out["output"]) if out["ok"] else None
    return {**out, "approval": found.group(1)} if found else {**out, "ok": False}


def run_stop(jobs, project, job_id, approval):
    """STOP: `job stop <job>` from a running stage to needs-human, as when a limit is hit. The approval is of the
    job's stage, round and PR; it is re-checked against job.json now, and the check logged to events.jsonl."""
    try:
        job = json.loads((jobs / job_id / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"ok": False, "output": f"cannot read {job_id}'s job.json: {e}"}
    shown = {"stage": job.get("stage"), "round": job.get("round"), "pr": job.get("pr")}
    if not approval:
        if shown["stage"] in WAITING:
            return {"ok": False, "output": f"{job_id} is already {shown['stage']}"}
        said = ", ".join(f"{k} {v}" for k, v in shown.items())
        return {"ok": True, "output": f"{job_id}: {said}. STOP sends it to needs-human.",
                "approval": proc.approval("stop", job_id, shown)}
    if not proc.approved(jobs, "stop", job_id, shown, approval):
        return {"ok": False, "output": f"{job_id} is not what approval {approval} was for; press STOP again"}
    return run_factory(["job", project, "stop", job_id], JOB_TIMEOUT, stdin=STOP_WHY)


def run_feedback(jobs, project, job_id, approval, text):
    """FEEDBACK: `job feedback <job>` sends a job waiting for a person back to build, with `text` as its next
    feedback-<k>.md, in a new round. The approval is of the job's stage, round, PR and the exact text; it is
    re-checked against job.json now, and the check logged to events.jsonl. The text is data: it goes on stdin."""
    if not isinstance(text, str) or not text.strip():
        return {"ok": False, "output": "type the feedback first"}
    if len(text) > FEEDBACK_LIMIT or CONTROL.search(text):
        return {"ok": False, "output": f"feedback is plain text of at most {FEEDBACK_LIMIT} characters"}
    try:
        job = json.loads((jobs / job_id / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"ok": False, "output": f"cannot read {job_id}'s job.json: {e}"}
    shown = {"stage": job.get("stage"), "round": job.get("round"), "pr": job.get("pr"), "feedback": text}
    if not approval:
        if shown["stage"] != "needs-human":
            return {"ok": False, "output": f"{job_id} is in {shown['stage']}, not needs-human"}
        if job.get("stopped_in") in {"intake", "spec"}:
            return {"ok": False, "output": f"{job_id} was stopped before it was built; use RETRY"}
        return {"ok": True, "output": f"{job_id}: stage needs-human, round {shown['round']}, pr {shown['pr']}. "
                f"FEEDBACK sends it back to build with your {len(text)} characters, in a new round.",
                "approval": proc.approval("feedback", job_id, shown)}
    if not proc.approved(jobs, "feedback", job_id, shown, approval):
        return {"ok": False, "output": f"{job_id} is not what approval {approval} was for; press FEEDBACK again"}
    return run_factory(["job", project, "feedback", job_id], JOB_TIMEOUT, stdin=text)


def run_loop(project, act, approval):
    """PAUSE and RESUME: create or remove the project's stop file. The approval is of whether it exists; it is
    re-checked now, and the check logged to events.jsonl. RESUME does not start a loop: run `factory loop` again."""
    stop = HOME / "work" / project / "stop"
    shown = {"paused": stop.exists()}
    if shown["paused"] == (act == "pause"):
        return {"ok": False, "output": f"{project} is already {'paused' if shown['paused'] else 'running'}"}
    if not approval:
        said = ("PAUSE writes the stop file: `factory loop` stops after its current run, and running checks are "
                "cancelled." if act == "pause" else "RESUME removes the stop file; start `factory loop` again.")
        return {"ok": True, "output": f"{project}: {said}", "approval": proc.approval(act, project, shown)}
    if not proc.approved(HOME / "work" / project / "jobs", act, project, shown, approval):
        return {"ok": False, "output": f"{project} is not what approval {approval} was for; press {act.upper()} again"}
    try:
        if act == "pause":
            stop.parent.mkdir(parents=True, exist_ok=True)
            stop.write_text("Paused by the operator from the dashboard.\n", encoding="utf-8")
        else:
            stop.unlink()
    except OSError as e:
        return {"ok": False, "output": str(e)}
    return {"ok": True, "output": f"{project}: {'paused' if act == 'pause' else 'stop file removed'}"}


def run_sync(project, approval):
    """Re-sync: `factory roadmap <project> sync`. The approval is of roadmap.json's bytes, re-checked now."""
    try:
        shown = {"roadmap": hashlib.sha256((HOME / "projects" / project / "roadmap.json").read_bytes()).hexdigest()}
    except OSError as e:
        return {"ok": False, "output": f"cannot read {project}'s roadmap.json: {e}"}
    if not approval:
        return {"ok": True, "output": f"{project}: SYNC runs factory roadmap {project} sync, which reads GitHub and "
                "rewrites roadmap.status.json, ROADMAP.md and ROADMAP.html.", "approval": proc.approval("sync", project, shown)}
    if not proc.approved(HOME / "work" / project / "jobs", "sync", project, shown, approval):
        return {"ok": False, "output": f"roadmap.json changed since approval {approval}; press SYNC again"}
    lock = sync_locks.setdefault(project, threading.Lock())
    if not lock.acquire(blocking=False):  # a double click or a second tab: refuse, never two writers at once
        return {"ok": False, "output": f"a sync of {project} is already running; wait for it"}
    try:
        return run_factory(["roadmap", project, "sync"], FIX_TIMEOUT)
    finally:
        lock.release()


def edit_ok(command, item_id, parsed):
    """Whether a Roadmap view edit's command, ID and reason are ones the buttons send. Nothing is read or run first."""
    if not isinstance(command, str) or command not in EDITS:
        return False
    if not (isinstance(item_id, str) and len(item_id) <= 80 and item_id.isascii() and ROADMAP_ID.fullmatch(item_id)
            and any(c.isdigit() for c in item_id)):
        return False
    if command != "close-superseded":
        return "reason" not in parsed
    reason = parsed.get("reason")
    return isinstance(reason, str) and 1 <= len(reason) <= REASON_LIMIT and reason.strip() != "" and reason.isprintable()


def edit_argv(project, command, item_id, reason):
    """The `factory roadmap` argv for one edit: a list, so the reason is one argument."""
    verb, *rest = EDITS[command]
    return ["roadmap", project, verb, item_id, *rest, *(["--reason", reason] if reason is not None else [])]


def run_roadmap_edit(project, command, item_id, reason, approval):
    """PIN / UNPIN, BLOCK / UNBLOCK and CLOSE in the Roadmap view: `factory roadmap <project> <command> <id>`. The
    approval binds roadmap.json's bytes and the exact command, ID and reason, re-checked now. This only reads
    roadmap.json; the subprocess is its one writer."""
    path = HOME / "projects" / project / "roadmap.json"

    def shown():
        data = path.read_bytes()
        return data, {"roadmap": hashlib.sha256(data).hexdigest(), "command": command, "id": item_id, "reason": reason}

    argv = edit_argv(project, command, item_id, reason)
    if not approval:
        try:
            data, seen = shown()
            items = json.loads(data).get("items")
        except (OSError, ValueError, AttributeError) as e:
            return {"ok": False, "output": f"cannot read {project}'s roadmap.json: {e}"}
        if not isinstance(items, list) or not any(isinstance(i, dict) and i.get("id") == item_id for i in items):
            return {"ok": False, "output": f"{project}'s roadmap.json has no item {item_id}"}
        change = EDIT_CHANGES.get(command) or f"closes it as superseded, with the reason {json.dumps(reason, ensure_ascii=False)}"
        return {"ok": True, "output": f"{project}: {item_id}: runs factory {shlex.join(argv)}, which {change}.",
                "approval": proc.approval("roadmap-edit", project, seen)}
    # ponytail: an edit from the command line or by hand that lands between this re-check and the command taking
    # roadmap.lock is not seen by the approval, as with SYNC; the lock below closes it for dashboard edits only.
    with edit_locks.setdefault(project, threading.Lock()):  # wait: the second approval is re-checked after the first edit
        try:
            _, seen = shown()
        except OSError as e:
            return {"ok": False, "output": f"cannot read {project}'s roadmap.json: {e}"}
        if not proc.approved(HOME / "work" / project / "jobs", "roadmap-edit", project, seen, approval):
            return {"ok": False, "output": f"roadmap.json or the request changed since approval {approval}; press the button again"}
        return run_factory(argv, JOB_TIMEOUT, env={"FACTORY_ROADMAP_ORIGIN": "dashboard"})


def loopback(address):
    """Whether a client address is this machine."""
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def run_check(project):
    """Run `factory check <project> --json`. On timeout the whole process tree is stopped, so the gh or
    claude it was waiting on is not left running."""
    with subprocess.Popen([*FACTORY, "check", project, "--json"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                          env={**os.environ, "FACTORY_HOME": str(HOME)}, start_new_session=True) as child:
        try:
            out, err = child.communicate(timeout=CHECK_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill_tree(child.pid)
            child.communicate()
            raise
    return json.loads(out) if child.returncode == 0 else {"error": err.strip() or f"factory check exited {child.returncode}"}


def spent_today(jobs):
    """Today's spend (UTC) across every job's usage.jsonl, as factory/bin/run counts it for daily_budget_usd."""
    today, total = datetime.now(timezone.utc).strftime("%Y-%m-%d"), 0.0
    for f in jobs.glob("*/usage.jsonl") if jobs else ():
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
                if isinstance(row, dict) and row.get("day") == today:
                    total += float(row.get("cost_usd") or 0)
            except (ValueError, TypeError):
                continue  # a row half-written by a running stage
    return today, round(total, 2)


def settings(p):
    """What the Settings panel shows for one project. Reads only."""
    if not p.get("project"):
        return {"error": "settings are shown for projects in the factory home only; "
                         "this one comes from config/projects.yaml"}
    try:
        config = json.loads((HOME / "projects" / p["project"] / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"error": f"cannot read the project's config.json: {e}"}
    if not isinstance(config, dict):
        return {"error": "the project's config.json is not a JSON object"}
    day, spent = spent_today(p["jobs"])
    try:
        quota = json.loads((p["jobs"].parent / "quota-status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        quota = None
    rows = readiness(p["project"])
    if isinstance(rows, list):  # FIX sends back the approval of the row it showed; factory setup re-checks it
        rows = [{**r, "approval": proc.approval("fix", f"{p['project']}/{r.get('id')}", r)} if r.get("change") else r
                for r in rows]
    return {"project": p["project"], "config": redact_config(config), "readiness": rows,
            "spend": {"day": day, "today_usd": spent, "daily_budget_usd": config.get("daily_budget_usd")},
            "quota": quota if isinstance(quota, dict) else None}


def bundle_check(path):
    """(problem or None, the commit entry) of an evidence bundle; None when there is no bundle. The signed chain is
    verified once per unchanged (mtime, size) of the bundle; the files its proof entries hash (the holdouts log and
    mutation lines, RM-091) are re-hashed on every request, since they are unsigned and a stat can be put back. Only a
    missing bundle is missing: a verifier that cannot run is a failure, and not cached."""
    try:
        st = path.stat()  # before the read: a file replaced in between is verified again on the next request
    except FileNotFoundError:
        return None
    except OSError as e:
        return (f"cannot verify the bundle: {e}", {})
    hit = verified.get(str(path))
    if hit and hit[0] == (st.st_mtime_ns, st.st_size):
        result = hit[1]
    else:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            result = (f"the bundle is not valid JSON: {e}", {}, None)
        else:
            try:
                problem = evidence.verify(HOME, data)
            except Exception as e:  # ssh-keygen that cannot start, mkstemp failing: retried on the next request
                return (f"cannot verify the bundle: {e}", {})
            result = (problem, {} if problem else next((e for e in data["entries"] if e.get("kind") == "commit"), {}),
                      None if problem else data["entries"])
        verified[str(path)] = ((st.st_mtime_ns, st.st_size), result)
    problem, commit, entries = result
    if entries is not None and (problem := evidence.files_problem(path.parent, entries)):
        return (problem, {})
    return (problem, commit)


def evidence_status(p):
    """job id -> {"status": pass | fail | missing, "problem"} for a central project's jobs; {} for a per-repo one.
    pass: the bundle verifies, the files it names re-hash to its hashes, and it was written for the job's round. That is
    current_evidence() in factory/bin/factory, which re-hashes them too (RM-106 slice 2)."""
    out = {}
    for job_file in sorted(p["jobs"].glob("*/job.json")) if p.get("project") and p["jobs"].is_dir() else ():
        try:
            job = json.loads(job_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            job = {}
        checked = bundle_check(job_file.parent / evidence.BUNDLE)
        if checked is None:  # no bundle yet
            out[job_file.parent.name] = {"status": "missing", "problem": None}
            continue
        problem, commit = checked
        current = (isinstance(job, dict) and commit.get("round") == job.get("round")
                   and isinstance(commit.get("commit"), str))  # fresh each time: a new round makes it missing
        out[job_file.parent.name] = ({"status": "fail", "problem": problem} if problem
                                     else {"status": "pass" if current else "missing", "problem": None})
    return out


def roadmap(p):
    """What the Roadmap view shows for one project: roadmap.json's items, each with the status, rank and readiness
    the last `factory roadmap <project> sync` wrote to roadmap.status.json. Reads only and computes no status."""
    if not p.get("project"):
        return {"empty": "The roadmap is shown for projects in the factory home only; this one comes from config/projects.yaml."}
    folder, name = HOME / "projects" / p["project"], p["project"]
    try:
        road = json.loads((folder / "roadmap.json").read_text(encoding="utf-8"))
        status = json.loads((folder / "roadmap.status.json").read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        if Path(e.filename).name == "roadmap.json":
            return {"empty": f"No roadmap yet. To start one, write projects/{name}/roadmap.json in the factory home "
                             "(format: reference/roadmap.md)."}
        return {"empty": f"No status yet. Run factory roadmap {name} sync."}
    except (OSError, ValueError) as e:
        return {"error": f"cannot read the roadmap: {e}"}
    if not isinstance(road, dict) or not isinstance(status, dict):
        return {"error": "roadmap.json or roadmap.status.json is not a JSON object"}
    computed = {s.get("id"): s for s in status.get("items") or [] if isinstance(s, dict)}
    items = [{**i, **{k: computed.get(i.get("id"), {}).get(k) for k in ("status", "rank", "ready")}}
             for i in road.get("items") or [] if isinstance(i, dict)]
    return {"stages": road.get("stages") or [], "current_stage": road.get("current_stage"), "items": items}


class Handler(SimpleHTTPRequestHandler):
    projects = {}

    def send_json(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # Private PR titles are served here: refuse a web page that rebinds its name to 127.0.0.1.
        if urlsplit("//" + self.headers.get("Host", "")).hostname not in ("localhost", "127.0.0.1"):
            return self.send_error(403)
        path = urlsplit(self.path).path
        if path == "/projects.json":
            try:
                Handler.projects = load_projects()  # a project onboarded since start, as a test-drive's is, shows on reload
            except Exception as e:  # a projects.yaml mid-edit: keep the list we had
                print(f"  projects not read again: {e}", flush=True)
            demo = test_drive()
            return self.send_json([{"slug": s, "name": p["name"], "installed": p["jobs"] is not None,
                                    "project": p.get("project"), "repo": short_repo(p["repo"]),
                                    **({"test_drive": True} if demo and p.get("project") else {})}
                                   for s, p in self.projects.items()])
        slug, _, leaf = path.lstrip("/").partition("/")
        if leaf == "prs.json" and self.projects.get(slug, {}).get("repo"):
            return self.send_json(pull_requests(self.projects[slug]["repo"]))
        if leaf == "settings.json" and slug in self.projects:
            return self.send_json(settings(self.projects[slug]))
        if leaf == "roadmap.json" and slug in self.projects:
            return self.send_json(roadmap(self.projects[slug]))
        if leaf == "evidence.json":
            return self.send_json(evidence_status(self.projects[slug])) if slug in self.projects else self.send_error(404)
        if leaf in ("analytics.json", "analytics-github.json") and slug in self.projects:
            query = parse_qs(urlsplit(self.path).query)
            asked, author = query.get("days", ["30"])[-1], query.get("author", [None])[-1]
            if asked not in map(str, analytics.DAYS) or author and not re.fullmatch(r"[A-Za-z0-9-]{1,39}(\[bot\])?", author):
                return self.send_error(400)
            p = self.projects[slug]
            if leaf == "analytics-github.json":
                return self.send_json(github_analytics(p["repo"], int(asked), author))
            return self.send_json(analytics.local(p["jobs"], int(asked)) if p["jobs"] else
                                  {"error": "this project has no local checkout with factory/ in it"})
        if self.mcp_file(path):
            return self.send_error(404)  # the stage's MCP servers, with their headers and env: secrets
        if path == "/":
            self.path = "/dashboard-pixel.html"  # the current layout; the previous one stays at /dashboard.html
        super().do_GET()

    def do_POST(self):
        """POST /<slug>/fix {"id": "<row id>", "approval": ...}: the Settings page's Fix button, after the operator
        confirmed it. Runs `factory setup <project> --fix <id> --approve <approval>`, which refuses when the row
        is no longer the one the operator was shown. POST /<slug>/retry and /<slug>/stop {"job": "<id>"[,
        "approval": ...]}: a job's RETRY and STOP buttons, and /<slug>/feedback with its "text", and /<slug>/roadmap/edit
        {"id", "command"[, "reason"]}, previewed first, acted on only with the approval of what the operator was shown. Only the page itself can send them: the client must be this machine, the
        Host too, the Origin this server, and the body JSON, which a form on another site cannot send."""
        host = self.headers.get("Host", "")
        if (READ_ONLY or not loopback(self.client_address[0]) or urlsplit("//" + host).hostname not in ("localhost", "127.0.0.1")
                or self.headers.get("Origin") != f"http://{host}"):
            return self.send_error(403)
        slug, _, leaf = urlsplit(self.path).path.lstrip("/").partition("/")
        if leaf not in ("fix", "retry", "stop", "feedback", "pause", "resume", "sync", "roadmap/edit"):
            return self.send_error(501)
        project = self.projects.get(slug, {}).get("project")
        if not project:
            return self.send_error(404)
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self.send_error(415)
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or not (lengths[0].strip().isascii() and lengths[0].strip().isdigit()):
            return self.send_error(400)
        length = int(lengths[0].strip())
        most = FEEDBACK_BODY if leaf == "feedback" else 4096
        if length < 1 or length > most:
            return self.send_error(413 if length > most else 400)
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                return self.send_error(400)
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            return self.send_error(400)
        approval = parsed.get("approval")
        if leaf in ("pause", "resume", "sync"):
            if approval is not None and not (isinstance(approval, str) and re.fullmatch(r"[0-9a-f]{16}", approval)):
                return self.send_error(400)
            return self.send_json(run_sync(project, approval) if leaf == "sync" else run_loop(project, leaf, approval))
        if leaf == "roadmap/edit":
            command, item_id = parsed.get("command"), parsed.get("id")
            if not edit_ok(command, item_id, parsed):
                return self.send_error(400)  # one of the six button commands on an item ID, never an option
            if approval is not None and not (isinstance(approval, str) and re.fullmatch(r"[0-9a-f]{16}", approval)):
                return self.send_error(400)
            reason = parsed["reason"] if command == "close-superseded" else None
            return self.send_json(run_roadmap_edit(project, command, item_id, reason, approval))
        if leaf != "fix":
            job_id, jobs = parsed.get("job"), self.projects[slug]["jobs"]
            if not job_id_ok(job_id):
                return self.send_error(400)  # a job id, never an issue number or an option
            if approval is not None and not (isinstance(approval, str) and re.fullmatch(r"[0-9a-f]{16}", approval)):
                return self.send_error(400)
            if not (jobs / job_id / "job.json").is_file():
                return self.send_error(404)
            if leaf == "feedback":
                return self.send_json(run_feedback(jobs, project, job_id, approval, parsed.get("text")))
            act = run_retry(project, job_id, approval) if leaf == "retry" else run_stop(jobs, project, job_id, approval)
            return self.send_json(act)
        row = parsed.get("id")
        if not isinstance(row, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", row):
            return self.send_error(400)
        if not isinstance(approval, str) or not re.fullmatch(r"[0-9a-f]{16}", approval):
            return self.send_error(400)  # a fix runs only against the row the operator was shown
        self.send_json(run_fix(project, row, approval))

    def mcp_file(self, path):
        """Whether a jobs path names a job's mcp-<agent>.json, however it is spelled: the name is taken from
        the file it resolves to, so case, escapes and Windows short or trailing-dot names do not get past."""
        name = os.path.basename(os.path.realpath(self.translate_path(path))).lower()
        return name.startswith("mcp-") and name.endswith(".json")

    def translate_path(self, path):
        # /<slug>/jobs/... is that project's jobs directory; all else is this repo's factory/.
        # The parent drops ".." parts, so a request cannot leave the directory set here.
        slug, jobs, rest = (urlsplit(path).path.lstrip("/").split("/", 2) + ["", ""])[:3]
        root = self.projects.get(slug, {}).get("jobs")
        if root and jobs == "jobs":
            self.directory = str(root)
            return super().translate_path("/" + rest)
        self.directory = str(FACTORY_ROOT / "factory")
        return super().translate_path(path)

    def log_message(self, *args):  # the dashboard polls every 2s
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8020
    if not (READ_ONLY or loopback(BIND)):
        sys.exit(f"FACTORY_DASHBOARD_BIND={BIND} needs FACTORY_DASHBOARD_READONLY=1: actions are for this machine only")
    Handler.projects = load_projects()
    if not Handler.projects:
        print(f"  no projects: onboard one into {HOME}, or create {CONFIG_PATH} (see projects.example.yaml)")
    for slug, p in Handler.projects.items():
        print(f"  {slug:<12} {p['jobs'] or 'no local checkout: set `path` in config/projects.yaml'}")
    if test_drive():  # Settings runs `factory check`, which takes seconds: keep it ready for a demo (stand-ins, no real gh)
        threading.Thread(target=keep_ready, daemon=True).start()
    print(f"http://localhost:{port}/")
    ThreadingHTTPServer((BIND, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
