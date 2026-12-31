"""Process helpers shared by the factory scripts.

  setup()                 call first in every script: UTF-8, no git prompts, children die with the script
  layout()                where the project's repo, jobs, worktrees and config are, in the central home
  bash()                  the bash to run checks.sh and setup.sh with
  runner()                how stages, checks and setup run: `runner` in <home>/config.json, "local" or "docker"
  containers(...)         a project's job container image, hosts, limits and test services, within the central block
  run_limits_problem(...) a project's budget, time or turn limit that is looser than the central one, named
  labs_problem(...)       the central labs block, lab modes or a project's tightening of them, that cannot run, named (RM-088)
  parse_model(ref)        a model ref as (lab, model); a bare name is claude's
  effective_labs(...)     the labs a project may use: the central block overlaid by the project's
  profile_problem(...)    a project's schedule, tests, merge or deploy block that is invalid, named (RM-015)
  schedule_open(...)      whether a run may start or resume a job now, under the project's schedule windows (RM-015)
  schema_problem(...)     a config.json schema_version this engine cannot read, named (RM-108)
  file_sha256(path)       the sha256 of a file, or None when it cannot be read (RM-108)
  unattended_merge(...)   whether an approved job may merge without a person: unattended_merge, tightened by merge.mode,
                          the docker runner and the evidence gate (merge_problem says why not)
  record_policy(...)      record a change to the central or project config.json as a policy revision; the policy id
  rollback_policy(...)    write an old policy revision back to its file, recorded as a new revision
  run_hosts(...)          docker mode: the names a run reaches on its private network, its test services and dev server
  no_proxy(...)           the NO_PROXY value of a job container that reaches those names
  port(...)               a job's port: offset 0 for the builder, 1 for the reviewers' dev server
  run_command(role, ...)  start an agent stage, checks.sh or setup.sh for a job; the one place they start
  communicate(p)          wait for a run_command process; on any error while waiting, stop it and its children
  stage_folders(...)      docker mode: a stage run's fresh inputs and empty output folder, from the job folder
  exempt_manifest(...)    docker mode: the files of a commit in the engine's clone that match a token pattern, as {path: blob}
  script_run(...)         docker mode: a checks.sh or setup.sh run's folders, and the command its container runs
  git_run(...)            docker mode: a bundle, sync or head run's fresh input and output folders
  git_command(...)        docker mode: the fixed command a bundle, sync or head run's container runs in the job's clone
  read_output(...)        docker mode: read one file from a run's output folder without following a link
  private_cache(...)      docker mode: a job's private package cache, which starts as a copy of the trusted one
  remove_tree(path)       delete a folder a job container wrote, never changing anything a link in it points at
  collect(...)            docker mode: copy the files a stage may write from its output folder into the job folder
  lock(f)                 wait for an exclusive lock on an open file, as flock does
  try_lock(f)             take that lock only if nobody holds it; whether it was taken
  approval(...)           the hash of an action, its target and exactly what the operator was shown
  approved(...)           whether an approval still matches what it was for; appended to the events log either way
  publish_guard(text)     refuse text for GitHub that holds a term from <home>/denylist.txt (RM-011)
  guard_gh(args, data)    publish_guard on a gh call's text when it creates, comments, edits or writes through the API
  spawn_detached(...)     start a process that outlives the script (the review dev server)
  listening(port)         PIDs listening on a TCP port
  stop_port(port)         stop whatever listens on a port, with its child processes
  kill_tree(pid)          stop a process and everything it started

As a script: `python factory/bin/proc.py stop-port <port>`, for agents stopping their dev server.
`python factory/bin/proc.py launch <stage> <job> <command-json>` is docker mode's client: it asks the launcher
(factory/bin/launcher) to run the command in a job container, prints its output and exits with its exit code.
Hanging up, by killing this process, kills the container.
"""

import collections
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

WINDOWS = sys.platform == "win32"
AGENTS = Path(__file__).resolve().parents[2] / ".claude" / "agents"


def mcp_problem(name, entry):
    """Why an entry of `mcp` in config.json grants nothing, or None when it is valid. The engine and the
    readiness checklist both ask this, so what the operator is shown is what the stages get."""
    e = entry if isinstance(entry, dict) else {}
    stages = e.get("stages")
    # The CLI renames other characters and splits tool names on "__", so either would leave the stage's
    # allow rule (mcp__<name>) missing the server's tools.
    if not re.fullmatch(r"[A-Za-z0-9-]+(_[A-Za-z0-9-]+)*", name):
        return "use only letters, digits, - and single _ between them in its name, or its tools are denied"
    if not (isinstance(e.get("why"), str) and e["why"].strip()):
        return "give it a why"
    if not (isinstance(stages, list) and stages and all(isinstance(s, str) for s in stages)):
        return "list its stages, as a list of agent names"
    unknown = [s for s in stages if not (AGENTS / f"{s}.md").exists()]
    if unknown:
        return f"unknown stage {', '.join(unknown)}"
    if "tools" in e:  # optional: the server's tools the stages may call, and no others; null is invalid
        tools = e["tools"]
        if not (isinstance(tools, list) and tools
                and all(isinstance(t, str) and re.fullmatch(r"[A-Za-z0-9_-]+", t) for t in tools)):
            return "list its tools as a list of tool names (letters, digits, - and _), or leave tools out"
    if not isinstance(e.get("server"), dict):
        return "give it a server definition"
    return None


def mcp_grant(name, entry, record):
    """What a valid `mcp` entry lets its stages call, as (allow rules, tools quarantined). record is the factory's
    record of the server's tools, {"baseline": [...], "seen": [...]}, or None before any stage loaded it.
    With `tools`, exactly those. Without, the whole server the first time, whose tools then become its
    baseline, and after that the baseline only: a tool the server adds later is quarantined until the
    operator lists it in `tools`. The CLI shows a stage tool names but no annotations, so every new tool
    counts as one that writes. run and the readiness checklist both ask this."""
    allowed = entry.get("tools")
    if allowed is None and record is None:
        return [f"mcp__{name}"], []
    record = record or {}  # a key missing from a hand-edited record counts as empty
    allowed = record.get("baseline", []) if allowed is None else allowed  # quarantined: added after the baseline, and not listed
    return [f"mcp__{name}__{t}" for t in allowed], sorted(set(record.get("seen", [])) - set(record.get("baseline", [])) - set(allowed))


POLICY_STOP = "pr.rules rule "  # a stopped-checks.json key the PR policy's stop-line owns, then the rule's number
PR_CI_STATES = ("failing", "pending", "passing", "none")  # what a pr.rules `if: ci` may name; factory/bin/policy reads them


def pr_rules_problem(pr):
    """Why the `pr` block of config.json is invalid, or None when it is valid (a missing block is). factory/bin/policy
    and the readiness checklist both ask this, so a policy the operator is shown as valid is the one that runs."""
    if pr is None:
        return None
    if not isinstance(pr, dict):
        return "pr: give it as an object"
    for key in pr:
        if key != "rules" and key not in PR_RESERVED:
            return f"pr: unknown key {key}"
        if key in PR_RESERVED and (why := PR_RESERVED[key](pr[key])):
            return f"pr.{key}: {why}"
    rules = pr.get("rules", [])
    if not isinstance(rules, list):
        return "pr: rules: give them as a list"
    for k, rule in enumerate(rules, 1):
        if not isinstance(rule, dict):
            return f"pr rule {k}: give it as an object"
        then = rule.get("then")
        for key in rule:
            if key not in {"if", "then", "why", "label"} or (key == "label" and then != "label"):
                return f"pr rule {k}: {key}: unknown key"
        if then not in ("notify", "label", "rerun", "round", "stop-line", "update", "merge"):
            return f"pr rule {k}: then: unknown action {then}"
        if not (isinstance(rule.get("why"), str) and rule["why"].strip()):
            return f"pr rule {k}: why: give it a reason"
        if then == "label" and not (isinstance(rule.get("label"), str) and rule["label"].strip()):
            return f"pr rule {k}: label: name the label to add"
        cond = rule.get("if", {})
        if not isinstance(cond, dict):
            return f"pr rule {k}: if: give it as an object"
        for key, value in cond.items():
            if key not in {"draft", "factory", "ci"}:
                return f"pr rule {k}: if: unknown key {key}"
            if key == "ci":
                if not (isinstance(value, str) and value in PR_CI_STATES):
                    return f"pr rule {k}: if: ci must be failing, pending, passing or none"
            elif not isinstance(value, bool):
                return f"pr rule {k}: if: {key} must be true or false"
    return None


def risk_tiers_problem(tiers):
    """Why the `risk_tiers` block of config.json is invalid, or None when it is valid (a missing block is). It maps
    "1", "2" and "3" to path patterns (RM-013). The gate and the readiness checklist both ask this; the gate fails
    closed on an invalid block, so a typo cannot drop a tier 1 path."""
    if tiers is None:
        return None
    if not isinstance(tiers, dict):
        return "risk_tiers: give it as an object"
    for tier, paths in tiers.items():
        if tier not in ("1", "2", "3"):
            return f"risk_tiers: {tier}: use the tiers 1, 2 and 3"
        if not (isinstance(paths, list) and all(isinstance(p, str) and p for p in paths)):
            return f"risk_tiers: {tier}: give it as a list of path patterns"
    return None


def mutation_problem(mutation):
    """Why the `mutation` block of config.json is invalid, or None when it is valid (a missing block is: off). It
    holds `command`, an argv list, and `min_score`, a number from 0 to 100 (RM-090). The gate fails closed on an
    invalid block, so a typo cannot switch the check off."""
    if mutation is None:
        return None
    if not isinstance(mutation, dict) or set(mutation) != {"command", "min_score"}:
        return "mutation: give it as an object with exactly the keys command and min_score"
    command, score = mutation["command"], mutation["min_score"]
    if not (isinstance(command, list) and command and all(isinstance(a, str) and a for a in command)):
        return "mutation: command: give it as a list of non-empty strings"
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 100:
        return "mutation: min_score: give it as a number from 0 to 100"
    return None


# RM-015 run profiles: the blocks a project's config.json may hold beside `pr`, each key with a check that gives why its
# value is invalid, or None. merge.mode (unattended_merge) and schedule.windows (schedule_open) are wired; the rest are
# validated and reserved, and each allows only what the engine already does, so a profile can tighten a control and
# never loosen one.
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CLOCK = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")


def _one_of(*allowed):
    # Compared one by one, not hashed: a list or object value is named as invalid, not a crash.
    return lambda v: None if any(v == a and type(v) is type(a) for a in allowed) else "use " + " or ".join(map(json.dumps, allowed))


def _range(low, high):
    return (f" from {low} to {high}" if low is not None and high is not None else f" of at least {low}"
            if low is not None else f" of at most {high}" if high is not None else "")


def finite_number(value, low=None, high=None):
    """Why a JSON value is not a number within [low, high], or None. bool, NaN, Infinity (1e400 parses as it) and
    strings are refused; an int too big for a float is compared as an int, not converted."""
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or isinstance(value, float)
            and not abs(value) < float("inf") or low is not None and value < low or high is not None and value > high):
        return "give it as a finite number" + _range(low, high)
    return None


def whole_number(value, low, high):
    """Why a JSON value is not a whole number from low to high, or None. bool, floats and digit strings are refused."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return "give it as a whole number" + _range(low, high)
    return None


def _whole(low, high):
    return lambda v: whole_number(v, low, high)


def _windows(windows):
    if not isinstance(windows, list):
        return "give them as a list of windows"
    for k, w in enumerate(windows):
        if not (isinstance(w, dict) and set(w) == {"start_day", "start", "end_day", "end"}):
            return f"[{k}]: give it as an object with exactly start_day, start, end_day and end"
        for key in ("start_day", "end_day"):
            if not (isinstance(w[key], str) and w[key] in WEEKDAYS):
                return f"[{k}].{key}: use one of {', '.join(WEEKDAYS)}"
        for key in ("start", "end"):
            if not (isinstance(w[key], str) and CLOCK.fullmatch(w[key])):
                return f"[{k}].{key}: give it as HH:MM, from 00:00 to 23:59"
        if (w["start_day"], w["start"]) == (w["end_day"], w["end"]):
            return f"[{k}]: it starts when it ends"
    return None


def _merge_mode(mode):
    if mode == "full_auto":
        return "full_auto is not built yet (RM-058, RM-059); use supervised or unattended"
    return _one_of("supervised", "unattended")(mode)


def _health_url(url):  # RM-062 deploy.health_url: the same rules as health.py's check_url, which probes it
    parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
    if parts and parts.scheme in ("http", "https") and "@" not in parts.netloc and parts.hostname:
        return None
    return "give it as an http or https URL with a host and no credentials"


PROFILE = {
    "schedule": {"windows": _windows},
    "deploy": {"health_url": _health_url},
    "tests": {"profile": _one_of("full"), "flaky": _one_of("rerun-once-record-both")},
    "merge": {"mode": _merge_mode, "ceiling": _one_of("LOW", "MEDIUM", "HIGH"), "daily_cap": _whole(0, 100)},
}
def _label_names(v):  # RM-082 pr.route_labels: exact label names, so nothing but a listed label is copied
    if isinstance(v, list) and len(set(map(str, v))) == len(v) and all(
            isinstance(n, str) and n and n == n.strip() and "," not in n for n in v):
        return None
    return "give it as a list of distinct label names, without commas or edge spaces"


# Beside pr.rules. Only route_labels is read (factory/bin/job, RM-082); the rest are validated and reserved.
PR_RESERVED = {"draft": _one_of(True), "one_job_one_pr": _one_of(True), "max_open": _whole(1, 100),
               "route_labels": _label_names}


def profile_problem(project):
    """Why the schedule, tests or merge block of a project's config.json is invalid, naming the setting, or None (a
    missing block is valid). Onboarding, every run and the readiness checklist ask this; `pr` is pr_rules_problem's."""
    for block, keys in PROFILE.items():
        if block not in project:
            continue
        value = project[block]
        if not isinstance(value, dict):
            return f"{block}: give it as an object"
        if unknown := sorted(set(value) - set(keys)):
            return f"{block}.{unknown[0]}: unknown setting; {block} may set {', '.join(keys)}"
        for key, check in keys.items():
            if key in value and (why := check(value[key])):
                return f"{block}.{key}" + ("" if why.startswith("[") else ": ") + why
    return None


def schedule_open(config):
    """Whether a run may start or resume a job now: always without a schedule block, otherwise only inside one of its
    windows, by the host's local clock (no DST shift), from start up to but not at end. A block with no windows, an
    invalid profile or an unreadable FACTORY_NOW is outside every window. FACTORY_NOW ("sat 23:15", or "@file" holding
    it) stands in for the clock in tests. run asks this before each job and each stage, so a run stops cleanly at
    window end, jobs left in their stages."""
    if "schedule" not in config:
        return True
    if profile_problem(config):
        return False
    fake = os.environ.get("FACTORY_NOW")
    if fake and fake.startswith("@"):  # tests: a file holding the fake clock, read at each check
        try:
            fake = Path(fake[1:]).read_text(encoding="utf-8").strip()
        except OSError:
            return False
    if fake is None:
        now = datetime.now()
        day, clock = WEEKDAYS[now.weekday()], now.strftime("%H:%M")
    else:
        day, _, clock = fake.partition(" ")
        if day not in WEEKDAYS or not CLOCK.fullmatch(clock):
            return False

    def minute(d, hm):  # minutes since Monday 00:00
        return WEEKDAYS.index(d) * 1440 + int(hm[:2]) * 60 + int(hm[3:])

    t = minute(day, clock)
    for w in config["schedule"].get("windows", []):
        s, e = minute(w["start_day"], w["start"]), minute(w["end_day"], w["end"])
        if (s <= t < e) if s < e else (t >= s or t < e):  # a window past sun 23:59 wraps into the week
            return True
    return False


def holdouts_on(config):
    """RM-070: whether the project's unseen holdout checks are on. Any value but a missing key, null or false turns
    them on, so a typo tightens. run and gate both ask this."""
    v = config.get("holdouts")
    return v is not None and v is not False  # identity, not ==: 0 == False would turn them off


def property_ledger_on(config):
    """RM-111: whether the gate verdict and always_stop check the job's property ledger. Like holdouts_on: any value but
    a missing key, null or false turns it on, so a typo tightens. factory/bin/gate and factory/bin/job ask this."""
    v = config.get("property_ledger")
    return v is not None and v is not False  # identity, not ==: 0 == False would turn it off


def plan_gate_needs(config, risk):
    """RM-013: whether a person must approve the spec before the build, for a job intake rated `risk`. `plan_gate`
    missing, null or false: never. "high": high; "medium": medium and high, and in both a missing or unknown risk. Any
    other value holds every job, so a typo tightens. run and job both ask this."""
    v = config.get("plan_gate")
    if v is None or v is False:  # identity, not ==: 0 == False would turn it off
        return False
    return risk not in {"high": ("low", "medium"), "medium": ("low",)}.get(v if isinstance(v, str) else "", ())


def evidence_gate_on(config):
    """RM-012: whether always_stop requires a verified evidence bundle for the reviewed head. Like property_ledger_on:
    any value but a missing key, null or false turns it on, so a typo tightens. factory/bin/job asks this."""
    v = config.get("evidence_gate")
    return v is not None and v is not False  # identity, not ==: 0 == False would turn it off


def merge_problem(config, central):
    """Why an approved job may not merge without a person, or None when it may: unattended_merge must be the JSON
    boolean true, a merge block, if the project has one, must set mode "unattended" (a block without mode is
    supervised), the run profile must be valid, the central runner must be "docker" (a missing runner is local) and
    the project's evidence gate must be on. Each check only tightens."""
    merge = config.get("merge")
    if config.get("unattended_merge") is not True or (
            "merge" in config and not (isinstance(merge, dict) and merge.get("mode") == "unattended")):
        return "unattended merge is off in config.json (unattended_merge, merge.mode)"
    if profile_problem(config) is not None:
        return "the run profile is invalid"
    if (central or {}).get("runner") != "docker":
        return "unattended merge needs runner \"docker\" in the central config.json"
    if not evidence_gate_on(config):
        return "unattended merge needs the evidence gate on (evidence_gate in config.json)"
    return None


def unattended_merge(config, central):
    """Whether an approved job may merge without a person: merge_problem finds nothing. job, run and policy ask this."""
    return merge_problem(config, central) is None


def setup():
    # Before the UTF-8 re-exec, so the re-exec'd copy is also killed if this one is stopped.
    if WINDOWS:
        _kill_children_with_this_process()
        if not sys.flags.utf8_mode:  # Windows defaults to cp1252
            sys.exit(subprocess.call([sys.executable, "-X", "utf8", *sys.argv]))
    # A git that needs a sign-in fails at once instead of opening a dialog nobody sees.
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    os.environ["GCM_INTERACTIVE"] = "never"
    # Commits are read as they are: a replace ref or a grafts file in the clone, which an agent can write in local mode,
    # would hide a protected path's change from every diff here. For the rest of its .git see clean_copy(). The
    # grafts path is under a file, so it cannot exist; with os.devnull git prints a hint each time.
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    os.environ["GIT_GRAFT_FILE"] = str(Path(__file__).resolve() / "none")
    # Older git (2.39.5 does) turns replace refs back on when the clone's config says core.useReplaceRefs=true.
    n = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    last = [os.environ.get(f"GIT_CONFIG_{part}_{n - 1}") for part in ("KEY", "VALUE")]
    if last != ["core.useReplaceRefs", "false"]:  # else a parent script's setup() added it
        os.environ.update({"GIT_CONFIG_COUNT": str(n + 1), f"GIT_CONFIG_KEY_{n}": "core.useReplaceRefs",
                           f"GIT_CONFIG_VALUE_{n}": "false"})


def _copy_git(cwd, *args):
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(f"`git {' '.join(map(str, args))}` failed: {(p.stderr or p.stdout).strip()}")
    return p.stdout.strip()


def _new_copy(worktree, commit, *specs, depth=()):
    """A new repository, of the kind (sha1 or sha256) that `commit` is from, no files checked out, in a private temporary folder, HEAD on its branch `change`, with `specs` fetched from the
    worktree. git fetch names every object by its own content and checks that none is missing, so a forged object or
    cache in the worktree's .git fails it."""
    copy = tempfile.TemporaryDirectory(prefix="factory-copy-", ignore_cleanup_errors=True)
    _copy_git(copy.name, "init", "-q", "--template=", f"--object-format=sha{256 if len(commit) == 64 else 1}", "-b", "change")
    if specs:
        _copy_fetch(copy.name, Path(worktree).resolve().as_posix(), *specs, depth=depth)
    return copy


def _copy_fetch(cwd, source, *specs, depth=()):
    if source != "origin":  # git drops setup()'s settings on the side it fetches from, and before 2.42 or so needs this one
        depth = "--upload-pack=git -c core.useReplaceRefs=false upload-pack", *depth
    _copy_git(cwd, "-c", "protocol.version=2", "fetch", "-q", "--no-tags", "--no-auto-maintenance", "--update-head-ok",
              *depth, source, *specs)


def _host_base(config, cwd):
    """The base branch's commit on the project's host, asked by the `repo` that config.json was onboarded from: the
    clone's own origin/<base>, remotes and URL rewrites are the agent's to change. Run in `cwd`, not in the clone."""
    repo, base = config.get("repo") or "", config["base_branch"]
    cmd = ([*shlex.split(os.environ.get("FACTORY_GH", "gh")), "api", "--jq", ".object.sha",
            f"repos/{repo}/git/ref/heads/{urllib.parse.quote(base)}"] if re.fullmatch(r"[\w.-]+/[\w.-]+", repo)
           else ["git", "ls-remote", "--", repo or "(no repo in config.json)", f"refs/heads/{base}"])
    for wait in (1, 3, None):  # a dropped connection is tried again
        with tempfile.TemporaryFile("w+") as said:  # Windows: a pipe would wait for git's own children after the timeout
            try:
                code = subprocess.run(cmd, cwd=cwd, stdout=said, stderr=subprocess.STDOUT, timeout=60).returncode
                said.seek(0)
                why = said.read().strip()
            except (OSError, subprocess.TimeoutExpired) as e:
                code, why = 1, str(e)
        for sha, *name in map(str.split, filter(str.strip, why.splitlines() if code == 0 else ())):
            # ls-remote also lists a branch whose name only ends in this one
            if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha) and name in ([], [f"refs/heads/{base}"]):
                return sha
        if wait:
            time.sleep(wait)
    raise RuntimeError(f"could not read the base branch {base} from the project's host, config.json `repo` {repo!r} "
                       f"(owner/name, a URL or a full path): {why}")


def clean_copy(worktree, config):
    """local mode: where the engine reads a job's change. The worktree shares .git with the engine's clone, so its
    config, refs, caches and attributes are the agent's too. This is a new repository (a TemporaryDirectory) that has
    only the worktree's HEAD commit, as HEAD, and the host's base commit, as refs/remotes/origin/<base>. Its one kind
    of checked out file is the base's .gitattributes, so merge=union still counts and a change cannot mark its own files
    binary. Raises RuntimeError when either commit cannot be had. ponytail: copies the whole history each time, and an agent running as this
    user can still reach the engine's own files; docker mode is the boundary."""
    head = _copy_git(worktree, "rev-parse", "--verify", "HEAD^{commit}")
    copy = _new_copy(worktree, head)
    base, source = _host_base(config, copy.name), Path(worktree).resolve().as_posix()
    specs = f"{head}:refs/heads/change", f"{base}:refs/remotes/origin/{config['base_branch']}"
    try:
        _copy_fetch(copy.name, source, *specs)
    except RuntimeError:  # the base moved since the clone's last fetch; `base` names what may come back
        _copy_fetch(worktree, "origin", base)
        _copy_fetch(copy.name, source, *specs)
    one_merge_base(copy.name, head, config["base_branch"])
    sparse = Path(copy.name, ".git", "info", "sparse-checkout")
    sparse.parent.mkdir(exist_ok=True)
    sparse.write_text(".gitattributes\n", encoding="utf-8")
    _copy_git(copy.name, "-c", "core.sparseCheckout=true", "-c", "core.longpaths=true", "read-tree", "-m", "-u", base)
    return copy


class NeedsPerson(RuntimeError):
    """A refusal that no later run gets past. The gate and job then exit with EXIT, and factory/bin/run hands the job to a
    person. An exit code, not the text: a failed gh call prints the comment it was posting, which can quote anything."""
    EXIT = 3


def one_merge_base(repo, ref, base):
    """RuntimeError unless `ref` has one merge base with origin/<base>. A diff is from one: with two, a commit can undo a
    merged change and the diff not show it."""
    p = subprocess.run(["git", "merge-base", "--all", f"refs/remotes/origin/{base}", ref], cwd=repo, capture_output=True, text=True)
    if p.stderr.strip():
        raise RuntimeError(f"could not compare the branch with {base}: {p.stderr.strip()}")
    if (n := len(p.stdout.split())) != 1:
        raise NeedsPerson(f"the branch and {base} have {'more than one merge base' if n else 'no commit in common'}, so no diff "
                          f"shows the whole change. Merge {base} into the branch in the job's working copy, push the branch, "
                          "run `job import <job>` in docker mode, then `job retry <job>`")


def tree_changes(worktree, commit):
    """local mode: `git status --porcelain` of the worktree's files against `commit`, '' when they are the commit's.
    Run from a new repository with a new index, so no setting, exclude file or index flag in the clone hides one. When
    that shows none, what the worktree's own git status shows: a staged file that .gitignore names is a change too."""
    with _new_copy(worktree, commit, f"{commit}:refs/heads/change", depth=["--depth=1"]) as copy:
        _copy_git(copy, "read-tree", commit)
        for args in (["-c", "core.longpaths=true", f"--git-dir={copy}/.git", f"--work-tree={Path(worktree).resolve()}", "status",
                      "--untracked-files=normal", "--ignore-submodules=untracked"], ["status"]):
            p = subprocess.run(["git", *args, "--porcelain"], cwd=worktree, capture_output=True, text=True)
            if p.returncode or p.stdout.strip():
                break
        if p.returncode:
            raise RuntimeError(f"git status of {worktree} failed: {p.stderr.strip()}")
        return p.stdout.rstrip("\n")


# A project's folder name under <home>/projects/ and <home>/work/: onboard refuses any other, and layout() checks it.
PROJECT_NAME = r"[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9_-])?"
PROJECT_NAME_RULE = 'use ASCII letters, digits, ".", "_" and "-", start with a letter or digit, and do not end with "."'


def github_repo(repo):
    """owner/name for a config.json `repo` that is one or is an address of one on GitHub (or on GH_HOST, the host gh asks
    then), else None. `gh api` takes only these two from an address and asks its own host, whatever host the address has."""
    host = re.escape(os.environ.get("GH_HOST") or "github.com")
    host = r"((www|ssh)\.)?github\.com" if host == r"github\.com" else host
    m = re.fullmatch(rf"((https?|ssh|git)://([\w.~%-]+(:[^/@?#\s]*)?@)?{host}(:\d+)?/|([\w.-]+@)?{host}:/?|{host}/)?"
                     r"(?P<owner>[\w-]+)/(?P<name>[\w.-]+?)(\.git)?/?", repo, re.IGNORECASE | re.ASCII)
    return f"{m['owner']}/{m['name']}" if m and m["name"] not in (".", "..") else None


def use_repo(conf):
    """Every gh call from here on asks the repository that config.json names, not the clone's remotes, which a job's agent
    can change in local mode. gh refuses the value for a project that is not on GitHub: it has no owner/name in it."""
    try:
        repo = str(json_object(conf / "config.json").get("repo") or "")
    except ValueError:  # the caller reads the file too, and says what is wrong with it
        repo = ""
    name = github_repo(repo)
    if name and not re.fullmatch(r"[\w-]+/[\w.-]+/?", repo):  # an address: else gh may take another host from its login file
        os.environ["GH_HOST"] = os.environ.get("GH_HOST") or "github.com"
    os.environ["GH_REPO"] = name or "config.json repo is not on GitHub"


def layout():
    """Where the factory's files are.

    FACTORY_HOME and FACTORY_PROJECT must both be set. The engine stays where it
    is installed. A project's config is in <home>/projects/<project>/, and its
    clone, worktrees and jobs are in <home>/work/<project>/, so nothing of the
    factory's is inside the project's repo.
    When either is unset or empty, FACTORY_PROJECT is not a plain folder name, or
    the project has no config.json, this says so and exits 1, before reading or
    writing anything else.
    """
    home, project = os.environ.get("FACTORY_HOME"), os.environ.get("FACTORY_PROJECT")
    if not (home and project):
        print("factory: set FACTORY_HOME and FACTORY_PROJECT first.\n"
              "  FACTORY_HOME is the factory home, the folder with projects/ and work/.\n"
              "  FACTORY_PROJECT is the project's folder name under <home>/projects/.\n"
              "`factory run <project>` sets both. To run a job command by hand, use\n"
              "`factory job <project> <command>`, or set both yourself:\n"
              "  FACTORY_HOME=<home> FACTORY_PROJECT=<project> python factory/bin/job feedback <id>",
              file=sys.stderr)
        sys.exit(1)
    if not re.fullmatch(PROJECT_NAME, project):  # so it cannot point outside <home>/projects/
        print(f'factory: FACTORY_PROJECT "{project}" is not a plain folder name: {PROJECT_NAME_RULE}',
              file=sys.stderr)
        sys.exit(1)
    conf, work = Path(home) / "projects" / project, Path(home) / "work" / project
    if not (conf / "config.json").is_file():
        print(f"factory: project {project!r} has no {conf / 'config.json'}; onboard it first:\n"
              f"  python factory/bin/factory onboard <owner/repo> --name {project}", file=sys.stderr)
        sys.exit(1)
    use_repo(conf)
    return {"repo": work / "repo", "jobs": work / "jobs", "worktrees": work / "worktrees",
            "config": conf / "config.json", "checks": conf / "checks.sh", "setup": conf / "setup.sh"}


ROLES = ("agent", "checks", "setup", "git")
# docker mode: the launcher roles a checks.sh, setup.sh or git run may take. setup-base is setup.sh on a clean copy of
# a commit already on the base branch, the only run that writes the project's trusted package cache. setup-gate is the
# gate's setup.sh on its clean checkout of the candidate commit. bundle, sync, head and archive are the fixed git
# commands (git_command) that run in a job's clone, so the engine never runs git there.
SCRIPT_STAGES = {"checks": ("checks",), "setup": ("setup", "setup-base", "setup-gate"),
                 "git": ("bundle", "sync", "head", "archive")}
RUNNERS = ("local", "docker")
# The only environment names a job container gets, with the caller's values. Neither GitHub tokens nor the model
# login ever enter a job container: egress-model injects the model login outside it.
JOB_ENV = ("BASH_MAX_TIMEOUT_MS", "BASH_DEFAULT_TIMEOUT_MS")
# Where Claude Code sends model requests and proxy traffic in docker mode. Pinned in --settings so project settings on
# the branch under build cannot redirect inference. The proxy values match factory/bin/launcher (a test keeps them equal).
_JOB_PROXY = "http://egress-jobs:3128"
MODEL_HOST = "egress-model"
MODEL_PROXY = f"http://{MODEL_HOST}:3129"
# Synthetic value set by the launcher inside agent job containers so Claude Code emits OAuth request headers;
# egress-model strips it and injects the real CLAUDE_CODE_OAUTH_TOKEN before forwarding to api.anthropic.com.
MODEL_PLACEHOLDER = "factory-proxy-placeholder"
LOGIN_ROUTE = {
    "ANTHROPIC_BASE_URL": MODEL_PROXY,
    "ANTHROPIC_BEDROCK_BASE_URL": "", "ANTHROPIC_VERTEX_BASE_URL": "", "ANTHROPIC_FOUNDRY_BASE_URL": "",
    "CLAUDE_CODE_USE_BEDROCK": "", "CLAUDE_CODE_USE_VERTEX": "", "CLAUDE_CODE_USE_FOUNDRY": "",
    "HTTPS_PROXY": _JOB_PROXY, "HTTP_PROXY": _JOB_PROXY, "https_proxy": _JOB_PROXY, "http_proxy": _JOB_PROXY,
    "NO_PROXY": f"localhost,127.0.0.1,::1,{MODEL_HOST}", "no_proxy": f"localhost,127.0.0.1,::1,{MODEL_HOST}",
    "NODE_USE_ENV_PROXY": "1",
    "NODE_TLS_REJECT_UNAUTHORIZED": "1",
}
# never copied into a stage's inputs; holdouts.sh and its holdouts/ logs (RM-070) so no builder or reviewer ever
# sees the holdout checks or their output
ENGINE_RECORDS = {"job.json", "usage.jsonl", "isolation.md", "evidence-bundle.json", "holdouts.sh", "holdouts"}
ENGINE_RECORDS |= {"archive", "archive.lock", "archive.swept"}  # RM-109: a job's archive of unmerged work never reaches a stage
ENGINE_RECORDS |= {"properties.jsonl", "properties.lock"}  # RM-111: only the engine writes the property ledger
ENGINE_RECORDS |= {"council"}  # RM-066: a job's council record is the engine's, never a stage's input
OUTPUT_LIMIT = 1_000_000  # bytes: a larger file in a stage's output folder is not copied in


# The factory's base image for job containers: the first permitted image when the central configuration lists none.
BASE_IMAGE = os.environ.get("FACTORY_JOB_IMAGE", "software-factory:local")
# The most one job container may use when the central configuration sets no limit, and what a project that sets none
# gets, or the central limit when that is lower.
DEFAULT_LIMITS = {"cpus": 2, "memory_mb": 4096, "pids": 512}
CENTRAL_LISTS = ("images", "hosts", "service_images")
HOST = re.compile(r"\.?[a-z0-9-]+(\.[a-z0-9-]+)+")  # as in deploy/allow: ".example.com" means its subdomains
# docker mode: the runs that get the project's test services, each started fresh on a network private to that run;
# the page reviewers also get the project's dev server there, under the name DEV_SERVER. A job's page reviewers
# share that network, its services and its one dev server.
SERVICE_ROLES = {"builder", "setup", "setup-base", "setup-gate", "checks", "reviewer-ux", "reviewer-ui"}
DEV_SERVER_ROLES = {"reviewer-ux", "reviewer-ui"}
DEV_SERVER = "dev-server"
# A service's name is one DNS label, so it cannot stand for a host outside the run, and none of the engine's own.
SERVICE_NAME = re.compile(r"[a-z]([a-z0-9-]{0,61}[a-z0-9])?")
RESERVED_NAMES = {DEV_SERVER, "localhost", "egress", "egress-jobs", MODEL_HOST, "launcher", "control"}
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
LOCAL_HOSTS = "localhost,127.0.0.1,::1"  # NO_PROXY of every job container, before the names on its private network
# The numeric limits of a project's config.json that the central configuration may cap: lower is tighter. A project
# must set each one the centre sets, at or below it (run_limits_problem).
RUN_LIMITS = ("job_budget_usd", "daily_budget_usd", "stage_budget_usd", "stage_max_turns", "stage_timeout_minutes",
              "stage_command_timeout_minutes", "stage_stall_minutes", "quota_5h_pct", "quota_7d_pct")
# quota_5h_pct, quota_7d_pct (RM-101): the share of a subscription window at which the run holds, so lower is tighter.
# In the factory home: one row per change to the central or a project's config.json, appended and never rewritten.
POLICY_REVISIONS = "policy-revisions.jsonl"


def json_object(path):
    """The JSON object in the file at path, or {} when there is no file. Raises ValueError, naming the file, for
    one it cannot read as a JSON object."""
    path = Path(path)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"{path} is not valid JSON ({e}); fix or remove it")
    if not isinstance(data, dict):
        raise ValueError(f"{path} must be a JSON object")
    return data


def central_config(home=None):
    """<home>/config.json, the factory-wide configuration (home defaults to FACTORY_HOME), or {} when it is missing.
    Raises ValueError for a file that is not a JSON object."""
    return json_object(Path(home or os.environ["FACTORY_HOME"]) / "config.json")


def runner(conf=None):
    """The mode from `runner` in <FACTORY_HOME>/config.json, the factory-wide configuration: "local" when the
    file or the key is missing, or "docker". Any other value, or a file it cannot read as a JSON object, exits 1."""
    path = Path(os.environ["FACTORY_HOME"]) / "config.json"
    if conf is None:
        try:
            conf = central_config()
        except ValueError as e:
            sys.exit(f"factory: {e}")
    mode = conf.get("runner", "local")
    if mode not in RUNNERS:
        sys.exit(f"factory: runner {json.dumps(mode)} in {path} is not supported; use \"local\" or \"docker\"")
    return mode


def _limit(value, key):
    """Whether value is a valid resource limit: a positive number of CPUs, or a positive whole number otherwise."""
    number = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < float("inf")
    return number and (key == "cpus" or isinstance(value, int))


def containers(central, project):
    """The job container settings for a project, from the `containers` block of the central configuration (the most
    any project may do) and of the project's config.json (its choice at or below that), as (settings, None); or
    (None, why), naming the setting, when either block is invalid or the project's is outside a central limit.
    settings has image, hosts, services, cpus, memory_mb and pids. A project that sets nothing gets the first permitted
    image (the factory's base image unless the centre lists others), no hosts beyond the base ones, no services, and
    DEFAULT_LIMITS, or the central limit when that is lower. onboard, every run and the launcher ask this."""
    top = central.get("containers", {})
    if not isinstance(top, dict):
        return None, "central containers: give it as an object"
    if unknown := sorted(set(top) - {*CENTRAL_LISTS, *DEFAULT_LIMITS}):
        return None, f"central containers.{unknown[0]}: unknown setting"
    most = {}
    for key in CENTRAL_LISTS:
        value = top.get(key, [BASE_IMAGE] if key == "images" else [])
        if not (isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)) or (key == "images" and not value):
            return None, f"central containers.{key}: give it as a list of names" + (", at least one" if key == "images" else "")
        if key == "hosts" and (bad := [h for h in value if not HOST.fullmatch(h)]):
            return None, f"central containers.hosts: {bad[0]!r} is not a host name"
        most[key] = value
    for key, default in DEFAULT_LIMITS.items():
        most[key] = top.get(key, default)
        if not _limit(most[key], key):
            return None, f"central containers.{key}: give it as a positive {'number' if key == 'cpus' else 'whole number'}"

    mine = project.get("containers", {})
    if not isinstance(mine, dict):
        return None, "containers: give it as an object"
    if unknown := sorted(set(mine) - {"image", "hosts", "services", *DEFAULT_LIMITS}):
        return None, (f"containers.{unknown[0]}: unknown setting; a project may set image, hosts, services, "
                      + ", ".join(DEFAULT_LIMITS))
    image = mine.get("image", most["images"][0])
    if image not in most["images"]:
        return None, f"containers.image: {json.dumps(image)} is not a permitted image; the central list has {', '.join(most['images'])}"
    hosts = mine.get("hosts", [])
    if not (isinstance(hosts, list) and all(isinstance(h, str) for h in hosts)):
        return None, "containers.hosts: give it as a list of host names"
    if outside := [h for h in hosts if h not in most["hosts"]]:
        return None, (f"containers.hosts: {outside[0]} is not a permitted host; the central list has "
                      + (", ".join(most["hosts"]) or "none"))
    services, why = _services(mine.get("services", []), most["service_images"])
    if why:
        return None, why
    settings = {"image": image, "hosts": hosts, "services": services}
    for key, default in DEFAULT_LIMITS.items():
        settings[key] = mine.get(key, min(default, most[key]))
        if not _limit(settings[key], key):
            return None, f"containers.{key}: give it as a positive {'number' if key == 'cpus' else 'whole number'}"
        if settings[key] > most[key]:
            return None, f"containers.{key}: {settings[key]} is above the central limit of {most[key]}"
    return settings, None


def _services(services, permitted):
    """A project's test services, each {name, image, env}, as (services, None), or (None, why) naming the setting.
    Each image must be on the central `service_images` list."""
    if not isinstance(services, list):
        return None, "containers.services: give it as a list of services"
    found, names = [], set()
    for k, s in enumerate(services):
        at = f"containers.services[{k}]"
        if not isinstance(s, dict):
            return None, f"{at}: give it as an object with name, image and env"
        if unknown := sorted(set(s) - {"name", "image", "env"}):
            return None, f"{at}.{unknown[0]}: unknown setting; a service has name, image and env"
        name, image, env = s.get("name"), s.get("image"), s.get("env", {})
        if (not (isinstance(name, str) and SERVICE_NAME.fullmatch(name)) or name in RESERVED_NAMES
                or name.startswith(f"{MODEL_HOST}-")):  # RM-088: egress-model-<lab> is a lab's model proxy
            return None, (f"{at}.name: {json.dumps(name)} is not a service name; use lowercase letters, digits and -, "
                          f"and none of {', '.join(sorted(RESERVED_NAMES))} or {MODEL_HOST}-<lab>")
        if name in names:
            return None, f"{at}.name: {name} is already the name of another service"
        if image not in permitted:
            return None, (f"{at}.image: {json.dumps(image)} is not a permitted service image; the central "
                          f"containers.service_images has {', '.join(permitted) or 'none'}")
        if not (isinstance(env, dict) and all(isinstance(n, str) and ENV_NAME.fullmatch(n) and isinstance(v, str)
                                              for n, v in env.items())):
            return None, f"{at}.env: give it as an object from environment names to strings"
        names.add(name)
        found.append({"name": name, "image": image, "env": env})
    return found, None


def run_hosts(role, settings, config):
    """docker mode: the names a run of `role` reaches on its private network: the project's test services (settings
    from containers()), and for a page reviewer the dev server when the project's config.json has a dev_server.
    Empty for every other run, which gets no private network."""
    if role not in SERVICE_ROLES:
        return []
    return [*(s["name"] for s in settings["services"]),
            *([DEV_SERVER] if role in DEV_SERVER_ROLES and config.get("dev_server") else [])]


def no_proxy(names):
    """The NO_PROXY value of a job container that reaches `names` directly, on its private network."""
    # ponytail: tools read a bare entry as a domain suffix, so a service named "com" sends .com hosts around the proxy.
    # That fails closed (both job networks are --internal, so a direct connection has no route) and only breaks the
    # project's own calls; refuse names that are a label of an allowed host if a project ever trips on it.
    return ",".join([LOCAL_HOSTS, *names])


def login_route(names=()):
    """LOGIN_ROUTE for an agent stage that reaches `egress-model` and `names` on its private network (run_hosts):
    only NO_PROXY grows, to the launcher's value for that run, so its commands reach egress-model and the services
    directly and nothing else changes."""
    return {**LOGIN_ROUTE, "NO_PROXY": no_proxy([MODEL_HOST, *names]), "no_proxy": no_proxy([MODEL_HOST, *names])}


def port(config, job_id, offset):
    """Job job_id's port from the `ports` block of a project's config.json: offset 0 for the builder, 1 for the
    reviewers' dev server. Raises ValueError for a job id that does not start with its number."""
    if not (job_id[:3].isascii() and job_id[:3].isdigit()):
        raise ValueError(f"job {job_id!r} does not start with its number")
    return config["ports"]["base"] + config["ports"]["step"] * int(job_id[:3]) + offset


def run_limits_problem(central, project):
    """Why a project's config.json is looser than a RUN_LIMITS value the central configuration sets, naming the
    setting, or None. A project must set each limit the centre sets, at or below it: the rule containers() applies to
    the container limits. A limit the centre leaves out is the project's own choice."""
    for key in RUN_LIMITS:
        if key not in central:
            continue
        most, mine = central[key], project.get(key)
        pct = key.startswith("quota_")  # a percentage, as factory/bin/run reads it
        kind = "a percentage from 1 to 100" if pct else "a positive number"
        valid = lambda v: _limit(v, "cpus") and (not pct or 1 <= v <= 100)  # "cpus": any positive number
        if not valid(most):
            return f"central {key}: give it as {kind}"
        if key not in project:
            return f"{key}: not set; set it at or below the central limit of {most}"
        if not valid(mine):
            return f"{key}: give it as {kind}, at or below the central limit of {most}"
        if mine > most:
            return f"{key}: {mine} is above the central limit of {most}"
    return None


# RM-088 (multi-lab design slice 3): the central `labs` block, which CLIs a run may use, checked before anything uses
# it. A lab name never starts with a digit, so it cannot collide with a job id, and stays a valid network/service name.
LAB_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
# The container route of each lab: the model proxy host a job container's NO_PROXY names, and the environment that
# points the lab's CLI at it with a placeholder login. A lab without one is refused by the launcher (RM-088 slice 4a).
# `home` is the absolute config folder the lab's CLI reads in the job container, where the launcher mounts the job's
# session folder for that lab (slice 4b); the launcher refuses any other lab's that is not a plain path under
# /home/factory/ outside Claude's.
LAB_ROUTES = {"claude": {"host": MODEL_HOST,
                         "env": {"ANTHROPIC_BASE_URL": MODEL_PROXY, "CLAUDE_CODE_OAUTH_TOKEN": MODEL_PLACEHOLDER},
                         "home": "/home/factory/.claude"}}
LAB_ADAPTERS = {"claude"}  # the labs this HSF version can run a stage on; a ref to any other lab is refused
LAB_STAGES = ("max_stages_5h", "max_stages_7d", "max_stages_per_job")  # a non-Claude lab's measurable limits
LAB_DEFAULTS = {"max_wait_hours": 24, "quota_5h_pct": 95, "quota_7d_pct": 95}  # what an unset limit means, as run reads it
LAB_PROJECT_KEYS = {"roles", *LAB_STAGES, *LAB_DEFAULTS}  # all a project's labs.<lab> may set: it only tightens
LAB_KEYS = {"family", "models", "roles", "ladder", "projects", "credential", *LAB_PROJECT_KEYS}


def parse_model(ref):
    """A model ref as (lab, model): "lab:model", split on the first ":", or a bare name, which is ("claude", name).
    Raises ValueError for a ref that is not a string, a lab part that is not a lab name, or an empty model."""
    if not isinstance(ref, str):
        raise ValueError(f"model ref {json.dumps(ref)} is not a string")
    lab, colon, model = ref.partition(":")
    if not colon:
        lab, model = "claude", ref
    if not (LAB_NAME.fullmatch(lab) and model):
        raise ValueError(f"model ref {json.dumps(ref)} is not \"<lab>:<model>\" or a bare model name")
    return lab, model


def effective_labs(central, project):
    """The labs a project may use: the central `labs` block, overlaid by the project's. A lab the project does not
    name is inherited, `"<lab>": false` drops it, and an object replaces only the keys it sets. Valid only for
    configs labs_problem() accepts."""
    labs = {name: dict(lab) for name, lab in central.get("labs", {}).items()}
    for name, mine in project.get("labs", {}).items():
        if mine is False:
            labs.pop(name, None)
        else:
            labs[name] = {**labs[name], **mine}
    return labs


def lab_serves(central, project, project_name, lab, role):
    """Why `lab` may not run `role` for the project, naming the setting, or None when it may (design 6.1): the labs
    config must be valid (labs_problem), the lab in the central labs, listing the role and (a lab other than claude)
    the project, and the project's config must not drop the lab or the role. The launcher asks it of every request
    for a lab other than claude, from the configs it reads itself."""
    if why := labs_problem(central, project, project_name):
        return why
    top = central.get("labs", {})
    if lab not in top:
        return f"lab {lab} is not in the central labs"
    if top[lab]["roles"] != "*" and role not in top[lab]["roles"]:
        return f"central labs.{lab}.roles: lab {lab} does not list the role {role}"
    if lab != "claude" and project_name not in top[lab]["projects"]:
        return f"central labs.{lab}.projects: lab {lab} does not list the project {project_name}"
    eff = effective_labs(central, project)
    if lab not in eff:
        return f"labs.{lab}: the project's config has dropped lab {lab}"
    if eff[lab]["roles"] != "*" and role not in eff[lab]["roles"]:
        return f"labs.{lab}.roles: the project's config drops the role {role} from lab {lab}"
    return None


def _lab_value(key, value):
    """Why value is not valid for a lab's limit key, or None: max_stages_* and max_wait_hours are positive whole
    numbers, quota_*_pct a percentage from 1 to 100."""
    if key.startswith("quota_"):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 1 <= value <= 100
        return None if ok else "give it as a percentage from 1 to 100"
    ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
    return None if ok else "give it as a positive whole number"


def _roles_problem(where, roles, star):
    """Why a lab's roles is not "*" (when star allows it) or a list of agent names, naming where, or None."""
    if roles == "*":
        return None if star else f"{where}.roles: list the roles; only claude may use \"*\""
    if not (isinstance(roles, list) and all(isinstance(r, str) for r in roles)):
        return f"{where}.roles: give it as \"*\" or a list of agent names"
    # Exact stems, not a file lookup: "../x" or "BUILDER" must not pass on a case-insensitive Windows disk.
    names = {p.stem for p in AGENTS.glob("*.md")}
    unknown = [r for r in roles if r not in names]
    return f"{where}.roles: unknown agent {', '.join(unknown)}" if unknown else None


SEPARATION = ("off", "shadow", "required")  # ranked: a project may only raise it
COUNCIL_BUDGETS = ("daily_budget_usd", "seat_budget_usd", "decision_days")  # each a positive number


def _council_problem(council, central):
    """Why a central council with mode shadow cannot be run, naming the setting, or None (RM-066): `seats` a non-empty
    object of seat name to a bare Claude model name, one `labs.claude.models` lists when the central config has a
    `labs` block; `max_jobs_per_day` a positive whole number; and each of COUNCIL_BUDGETS a positive number. A `labs`
    block it cannot read skips the model check; labs_problem() refuses that block next."""
    seats = council.get("seats")
    if not (isinstance(seats, dict) and seats):
        return "central council.seats: give it as a non-empty object of seat name to model ref"
    try:
        listed = central["labs"]["claude"]["models"] if "labs" in central else None
    except (KeyError, TypeError, IndexError):
        listed = None
    for seat, ref in seats.items():
        if not (isinstance(seat, str) and LAB_NAME.fullmatch(seat)):
            return (f"central council.seats: {json.dumps(seat)} is not a seat name; use a lowercase letter, then up "
                    "to 30 lowercase letters, digits or -")
        where = f"central council.seats.{seat}"
        try:
            lab, model = parse_model(ref)
        except ValueError as e:
            return f"{where}: {e}"
        if lab != "claude":
            return f"{where}: {json.dumps(ref)} is on lab {lab}; seats are claude-only for now"
        if ":" in ref:
            return f"{where}: write bare model names for claude ({json.dumps(ref)})"
        if isinstance(listed, dict) and model not in listed:
            return f"{where}: {model} is not a model claude lists in the central labs.claude.models"
    if not _limit(council.get("max_jobs_per_day"), "max_jobs_per_day"):
        return "central council.max_jobs_per_day: give it as a positive whole number"
    for key in COUNCIL_BUDGETS:
        if not _limit(council.get(key), "cpus"):  # "cpus": any positive number
            return f"central council.{key}: give it as a positive number"
    return None


def _modes_problem(central, project):
    """Why the lab modes `separation`, `council.mode` or `overflow.mode` in either file cannot be run, naming the
    setting, or None (design 5.3). Tighten-only: nothing reads these keys yet, so a loose mode is refused at load,
    never left to wait for its first reader. A central council with mode shadow must also carry valid seats and
    numbers (_council_problem), whatever the project's council says. The rest of separation `required` (a
    cross-family code reviewer, red-team reviewer and holdout) is route's check, per job (separate())."""
    top = central.get("separation", "off")
    if not (isinstance(top, str) and top in SEPARATION):
        return "central separation: give it as off, shadow or required"
    mine = project.get("separation", top)
    if not (isinstance(mine, str) and mine in SEPARATION) or SEPARATION.index(mine) < SEPARATION.index(top):
        return f"separation: give it as off, shadow or required, at or above the central {top}"
    if mine == "required":
        routing = project.get("routing")
        if not (isinstance(routing, dict) and routing):
            return "routing: separation required needs a code reviewer in every routing tier"
        for tier, kinds in routing.items():
            if not (isinstance(kinds, dict) and isinstance(kinds.get("code"), str) and kinds["code"]):
                return f"routing.{tier}: separation required needs a code reviewer in every routing tier"
    if "council" in central:
        council = central["council"]
        if not (isinstance(council, dict) and council.get("mode") in ("off", "shadow")):
            return "central council.mode: give it as off or shadow; config cannot switch on a deciding council"
        if council["mode"] == "shadow" and (why := _council_problem(council, central)):
            return why
    council = project.get("council")
    # a project council without mode leaves the central mode as it is (council_mode); only a mode is checked
    if isinstance(council, dict) and "mode" in council and council["mode"] != "off":
        return "council.mode: a project may only set off"
    for where, cfg in (("central ", central), ("", project)):
        if "overflow" in cfg:
            overflow = cfg["overflow"]
            if not (isinstance(overflow, dict) and overflow.get("mode") == "off"):
                return f"{where}overflow.mode: give it as off; overflow waits for RM-092"
    return None


def council_mode(central, project):
    """The effective council mode, "shadow" or "off" (RM-066, design 5.6): "shadow" only when the central
    `council.mode` is shadow and the project has no `council` key or a `council` object whose mode is not off.
    Tighten-only and fail-closed: a `council` that is not an object in either file gives "off"."""
    council = central.get("council")
    if not (isinstance(council, dict) and council.get("mode") == "shadow"):
        return "off"
    if "council" not in project:
        return "shadow"
    council = project["council"]
    return "shadow" if isinstance(council, dict) and council.get("mode") != "off" else "off"


def effective_separation(central, project):
    """The higher of the central and project `separation` (off < shadow < required). Valid only for configs
    labs_problem() accepts."""
    top = central.get("separation", "off")
    return max(top, project.get("separation", top), key=SEPARATION.index)


def ref_family(ref, eff):
    """The family of a model ref in the effective labs; no ref is claude's, as run runs a stage without one."""
    lab, model = parse_model(ref) if ref else ("claude", None)
    return eff[lab]["models"][model] if model else eff[lab]["family"]


def pick_ref(role, builder_family, central, project, project_name, prefer=None, labs=None):
    """A ref for `role` (RM-089, design 5.6): the first served model whose family is neither the builder's nor
    `unverified`, trying `prefer` first, then central labs order, each lab's ladder, then its models. Below required,
    when none is independent, the first served model at all (`prefer` first). `labs` limits the labs tried. Raises
    ValueError with the reason when nothing qualifies."""
    eff, required = effective_labs(central, project), effective_separation(central, project) == "required"
    why = {}

    def served(lab, model):
        why[lab] = lab_serves(central, project, project_name, lab, role) or (
            None if lab in LAB_ADAPTERS else f"no adapter for lab {lab} in this HSF version")
        return why[lab] is None and model in eff[lab]["models"]

    def independent(lab, model):
        return eff[lab]["models"][model] not in (builder_family, "unverified")

    order = ([parse_model(prefer)] if prefer is not None else []) + [
        (lab, m) for lab in central.get("labs", {}) if lab in eff
        for m in dict.fromkeys([*eff[lab].get("ladder", []), *eff[lab]["models"]])]
    candidates = [c for c in dict.fromkeys(order) if (labs is None or c[0] in labs) and served(*c)]
    for lab, m in [c for c in candidates if independent(*c)] or ([] if required else candidates):
        return m if lab == "claude" else f"{lab}:{m}"
    reasons = "; ".join(w for w in why.values() if w)
    scope = f" outside the builder's family {builder_family}" if required else ""
    raise ValueError(f"no lab serves {role}{scope}" + (f" ({reasons})" if reasons else ""))


def separation_result(sep, builder_family, checked):
    """("pass" | "refuse", reason) for a list of (what, family) (RM-089, design 5.6): under required, the first whose
    family is the builder's, `unverified` or unknown (None) refuses, naming it. Any other mode passes. route's
    separate() and the evidence bundle's separation entry both ask this, so the check has one copy."""
    if sep != "required":
        return "pass", f"separation {sep} refuses nothing"
    for what, family in checked:
        if family in (builder_family, "unverified", None):
            return "refuse", f"the {what} is {family}, not a family other than the builder's {builder_family}"
    return "pass", f"no counted family is the builder's {builder_family}, unverified or unknown"


def separate(agents, risk, central, project, project_name, holdouts):
    """`agents` with separation applied, as route saves them (RM-089, design 5.6), or raises ValueError naming the
    setting. Off: unchanged. Required: the code reviewer and (with holdouts on) the holdout must not be the builder's
    family or `unverified`, and a cross-family `redteam` reviewer is added at every risk. Shadow: a `redteam`
    reviewer at medium and high risk, when any lab serves it; nothing is refused. A version 1 job builds on claude
    and saves only claude's models. Required with no `labs` block (today's single lab) is refused."""
    sep = effective_separation(central, project)
    if sep == "off" or (sep == "shadow" and "labs" not in central):  # ponytail: no labs block is today's single lab
        return agents
    if "labs" not in central:
        raise ValueError("separation required needs the central labs block with a lab of another family")
    eff = effective_labs(central, project)
    builder = ref_family(agents.get("builder"), eff)
    reviewers = dict(agents["reviewers"])
    if sep == "required":
        refs = [("code reviewer", reviewers.get("code"))] + [("holdout", agents.get("holdout"))] * bool(holdouts)
        result, reason = separation_result(sep, builder, [(f"{what} {ref or 'claude'}", ref_family(ref, eff))
                                                          for what, ref in refs])
        if result == "refuse":
            raise ValueError(f"separation required: {reason}")
    if sep == "required" or risk in ("medium", "high"):
        try:  # ponytail: the code reviewer's model first, when independent or nothing else is
            reviewers["redteam"] = pick_ref("reviewer-redteam", builder, central, project, project_name,
                                            reviewers.get("code"), None if "version" in agents else ("claude",))
        except ValueError as e:
            if sep == "required":
                raise ValueError(f"separation required: {e}") from None
    return {**agents, "reviewers": reviewers}


def labs_problem(central, project, project_name):
    """Why the central `labs` block, or a project's tightening of it, cannot be run, naming the setting, or None.
    Also checks `separation`, `council.mode` and `overflow.mode` in both files (_modes_problem), even with no `labs`
    block. With those fine, no `labs` in either file is today's single lab, claude, and returns None. Fail closed: a
    shape it cannot read is a reason, never an exception. Does not call runner(), which exits; run checks the runner
    first."""
    if why := _modes_problem(central, project):
        return why
    if "labs" not in central:
        if "grades" in central or "grades" in project:
            return "grades: needs the central labs block; add labs or remove grades"
        return "labs: the central config has no labs to tighten; remove it" if "labs" in project else None
    labs = central["labs"]
    if not isinstance(labs, dict):
        return "central labs: give it as an object"
    if "claude" not in labs:
        return "central labs: add claude; the Claude subscription is mandatory"
    for name, lab in labs.items():
        where = f"central labs.{name}"
        if not LAB_NAME.fullmatch(name):
            return f"{where}: a lab name is a lowercase letter, then up to 30 lowercase letters, digits or -"
        if not isinstance(lab, dict):
            return f"{where}: give it as an object"
        if unknown := sorted(set(lab) - LAB_KEYS):
            return f"{where}.{unknown[0]}: unknown setting"
        family, models = lab.get("family"), lab.get("models")
        if not (isinstance(family, str) and family.strip()):
            return f"{where}.family: give it as a non-empty string"
        if name == "claude" and family != "anthropic":
            return f"{where}.family: claude's family is anthropic"
        if not (isinstance(models, dict) and models
                and all(isinstance(m, str) and m and isinstance(f, str) and f.strip() for m, f in models.items())):
            return f"{where}.models: give it as a non-empty object mapping each model name to its family"
        if why := _roles_problem(where, lab.get("roles"), name == "claude"):
            return why
        for key in sorted(set(lab) & {*LAB_STAGES, *LAB_DEFAULTS}):
            if why := _lab_value(key, lab[key]):
                return f"{where}.{key}: {why}"
        if name == "claude":
            # a ladder step never crosses families (design 5.3); model_ladder can only name claude's models
            if other := [m for m, f in models.items() if f != "anthropic"]:
                return f"{where}.models: {other[0]} is not anthropic; claude's models are all anthropic"
            # run enforces the top-level quota_*_pct for claude: its lab entry may not sit above it
            for key in sorted(set(lab) & set(LAB_DEFAULTS) & set(central)):
                if isinstance(central[key], (int, float)) and lab[key] > central[key]:
                    return f"{where}.{key}: {lab[key]} is above the central top-level {key} of {central[key]}"
            for key, why in (("ladder", "claude's ladder is model_ladder"), ("projects", "claude serves every project"),
                             ("credential", "claude signs in with the subscription")):
                if key in lab:
                    return f"{where}.{key}: remove it; {why}"
            continue
        if "ladder" in lab:
            ladder = lab["ladder"]
            if not (isinstance(ladder, list) and all(isinstance(m, str) for m in ladder)):
                return f"{where}.ladder: give it as a list of model names"
            for m in ladder:
                if ":" in m:
                    return f"{where}.ladder: {m} is another lab's model; ladder crosses labs"
                if m not in models:
                    return f"{where}.ladder: {m} is not a model {name} lists; ladder crosses labs"
                if models[m] != family:
                    return f"{where}.ladder: {m} is not a {family} model {name} lists; ladder crosses families"
        if missing := [k for k in LAB_STAGES if k not in lab]:
            return f"{where}.{missing[0]}: a non-Claude lab must set it, as a positive whole number"
        projects = lab.get("projects")
        if not (isinstance(projects, list)
                and all(isinstance(p, str) and re.fullmatch(PROJECT_NAME, p) for p in projects)):
            return f"{where}.projects: give it as a list of project names"
        if lab.get("credential") != "static":
            return f"{where}.credential: a non-Claude lab must set \"static\""
        if central.get("runner", "local") != "docker":
            return f"{where}: a non-Claude lab needs runner \"docker\"; local mode is Claude-only"

    mine = project.get("labs", {})
    if not isinstance(mine, dict):
        return "labs: give it as an object; a project may only tighten the central labs"
    for name, lab in mine.items():
        where = f"labs.{name}"
        if name not in labs:
            return f"{where}: the central config has no lab {name}; a project may only tighten"
        if lab is False:
            if name == "claude":
                return f"{where}: claude cannot be dropped; the Claude subscription is mandatory"
            continue
        if not isinstance(lab, dict):
            return f"{where}: give it as an object, or false to drop the lab"
        if unknown := sorted(set(lab) - LAB_PROJECT_KEYS):
            return f"{where}.{unknown[0]}: a project may not set it; a project may only tighten"
        most = labs[name]
        if "roles" in lab:
            if lab["roles"] == "*" and most["roles"] != "*":
                return f"{where}.roles: \"*\" is more than the central roles; list a subset"
            if why := _roles_problem(where, lab["roles"], True):
                return why
            if most["roles"] != "*" and (extra := [r for r in lab["roles"] if r not in most["roles"]]):
                return f"{where}.roles: {', '.join(extra)} is not a role the central lab lists"
        for key in sorted(set(lab) & {*LAB_STAGES, *LAB_DEFAULTS}):
            if why := _lab_value(key, lab[key]):
                return f"{where}.{key}: {why}"
            top = most.get(key, LAB_DEFAULTS.get(key))
            if name == "claude" and key in LAB_DEFAULTS and key not in most and isinstance(central.get(key), (int, float)):
                top = central[key]  # what run actually enforces for claude, not the lab default
            if top is not None and lab[key] > top:
                return f"{where}.{key}: {lab[key]} is above the central {top}; a project may only set a lower value"

    eff = effective_labs(central, project)
    claude = eff["claude"]
    ladder = project.get("model_ladder", [])
    if not isinstance(ladder, list):
        return "model_ladder: give it as a list of model names"
    for m in ladder:
        if not isinstance(m, str) or ":" in m:
            return f"model_ladder: write bare model names for claude ({json.dumps(m)})"
        if m not in claude["models"]:
            return f"model_ladder: {m} is not a model claude lists"
    refs = []  # (setting, reviewer kind, ref)
    for key, nested in (("routing", True), ("surface_reviewers", True), ("sensitive_reviewers", False)):
        block = project.get(key, {})
        if not isinstance(block, dict):
            return f"{key}: give it as an object"
        groups = block.items() if nested else [(None, block)]
        for group, kinds in groups:
            setting = key if group is None else f"{key}.{group}"
            if not isinstance(kinds, dict):
                return f"{setting}: give it as an object mapping each reviewer to a model"
            refs += [(f"{setting}.{kind}", kind, ref) for kind, ref in kinds.items()]
    for setting, kind, ref in refs:
        try:
            lab, model = parse_model(ref)
        except ValueError as e:
            return f"{setting}: unknown model ref; {e}"
        if lab not in eff:
            return f"{setting}: unknown model ref {ref}; lab {lab} is not enabled"
        if model not in eff[lab]["models"]:
            return f"{setting}: unknown model ref {ref}; lab {lab} does not list {model}"
        roles = eff[lab]["roles"]
        if roles != "*" and f"reviewer-{kind}" not in roles:
            return f"{setting}: unknown model ref {ref}; lab {lab} does not list the role reviewer-{kind}"
        if lab != "claude" and project_name not in eff[lab]["projects"]:
            return f"{setting}: unknown model ref {ref}; lab {lab} does not list the project {project_name}"
        if lab == "claude" and ":" in ref:
            return f"{setting}: write bare model names for claude ({ref})"
        if lab not in LAB_ADAPTERS:
            return f"{setting}: no adapter for lab {lab} in this HSF version ({ref})"
    return _grades_problem(central, project, project_name, eff)


def _grades_problem(central, project, project_name, eff):
    """Why `grades` (RM-074: the builder, and optional holdout, per grade) cannot be run, naming the setting, or None.
    The central one is checked against the central labs, the one route will use against the project's labs. A
    project's may only name, per grade and role, the central model or a stronger one of the same lab (ladder order)."""
    if "grades" not in central:
        return "grades: the central config has no grades to tighten; remove it" if "grades" in project else None
    top, top_labs = central["grades"], central["labs"]
    for where, conf, labs in (("central grades", top, central["labs"]),
                              ("grades" if "grades" in project else "central grades", project.get("grades", top), eff)):
        if not (isinstance(conf, dict) and set(conf) == set(GRADES)):
            return f"{where}: give it as an object with exactly the keys easy, medium and hard"
        for grade in GRADES:
            g = conf[grade]
            if not (isinstance(g, dict) and "builder" in g and set(g) <= {"builder", "holdout"}):
                return f"{where}.{grade}: give it as {{\"builder\": ref}}, optionally with \"holdout\": ref"
            if conf is not top and set(g) != set(top[grade]):
                return f"{where}.{grade}: set the same roles as the central grades.{grade}; a project may only tighten"
            for role, ref in g.items():
                setting = f"{where}.{grade}.{role}"
                try:
                    lab, model = parse_model(ref)
                except ValueError as e:
                    return f"{setting}: {e}"
                if lab not in labs:
                    return f"{setting}: lab {lab} is not enabled"
                if model not in labs[lab]["models"]:
                    return f"{setting}: lab {lab} does not list {model}"
                if labs[lab]["roles"] != "*" and role not in labs[lab]["roles"]:
                    return f"{setting}: lab {lab} does not list the role {role}"
                if lab != "claude" and project_name not in labs[lab]["projects"]:
                    return f"{setting}: lab {lab} does not list the project {project_name}"
                if lab not in LAB_ADAPTERS:
                    return f"{setting}: no adapter for lab {lab} in this HSF version ({ref})"
                if conf is top:
                    continue
                their_lab, theirs = parse_model(top[grade][role])
                # the order comes from the engine or the central lab, never the project, which could reorder it
                # ponytail: claude's order is fixed; a claude model off it is only ever equal to itself
                ladder = CLAUDE_ORDER if lab == "claude" else top_labs[lab].get("ladder", [])
                if lab != their_lab or model != theirs and not (
                        model in ladder and theirs in ladder and ladder.index(model) < ladder.index(theirs)):
                    return (f"{setting}: {ref} is not {top[grade][role]} or a stronger {their_lab} model in ladder "
                            "order; a project may only tighten")
    return None


AGENTS_V2 = ("version", "builder", "holdout", "reviewers", "grade", "grade_source")
GRADES = ("easy", "medium", "hard")
CLAUDE_ORDER = ("fable", "opus", "sonnet", "haiku")  # strongest first: what "stronger" means in grades
GRADE_SOURCES = ("intake", "default", "bounded")


def agents_problem(agents, central, project, project_name):
    """Why a job's `agents` object may not be saved, naming the first bad field, or None (RM-074, design slice 7c).
    Without a `version` key it is version 1: only `reviewers`, each a bare model name claude lists. With one it is
    version 2: `builder`, `holdout` (or null) and each of `reviewers` a ref to a lab that serves that role for the
    project, lists the model and has an adapter, plus `grade` and `grade_source`. Fail closed: never raises."""
    if not isinstance(agents, dict):
        return "agents: give it as a JSON object"
    if "labs" in central and (why := labs_problem(central, project, project_name)):
        return why
    if "version" not in agents:
        if extra := sorted(set(agents) - {"reviewers"}):
            return f"{extra[0]}: version 1 agents hold only reviewers"
        if "reviewers" not in agents:
            return "reviewers: missing"
        if not isinstance(agents["reviewers"], dict):
            return "reviewers: give it as an object"
        models = central["labs"]["claude"]["models"] if "labs" in central else None
        for name, model in agents["reviewers"].items():
            bare = isinstance(model, str) and model and ":" not in model
            if not bare or (models is not None and model not in models):
                return f"reviewers.{name}: {json.dumps(model, default=str)} is not a model claude lists"
        return None
    version = agents["version"]
    if not (isinstance(version, int) and not isinstance(version, bool) and version == 2):
        return f"version: {json.dumps(version, default=str)} is not 2"
    if missing := [k for k in AGENTS_V2 if k not in agents]:
        return f"{missing[0]}: missing"
    if extra := sorted(set(agents) - set(AGENTS_V2)):
        return f"{extra[0]}: not a version 2 key"
    if not isinstance(agents["reviewers"], dict):
        return "reviewers: give it as an object of model refs"
    refs = [("builder", "builder", agents["builder"])]
    if agents["holdout"] is not None:
        refs.append(("holdout", "holdout", agents["holdout"]))
    refs += [(f"reviewers.{name}", f"reviewer-{name}", ref) for name, ref in agents["reviewers"].items()]
    for field, role, ref in refs:
        try:
            lab, model = parse_model(ref)
        except ValueError as e:
            return f"{field}: {e}"
        if why := lab_serves(central, project, project_name, lab, role):
            return f"{field}: {why}"
        if model not in effective_labs(central, project)[lab]["models"]:
            return f"{field}: lab {lab} does not list {model}"
        if lab not in LAB_ADAPTERS:
            return f"{field}: no adapter for lab {lab} in this HSF version ({ref})"
    if agents["grade"] not in GRADES:
        return f"grade: {json.dumps(agents['grade'], default=str)} is not easy, medium or hard"
    if agents["grade_source"] not in GRADE_SOURCES:
        return f"grade_source: {json.dumps(agents['grade_source'], default=str)} is not intake, default or bounded"
    return None


# RM-108: the config.json schema this engine reads. A newer or unknown schema_version is refused (fail closed); a
# missing one is read as 1, the schema of homes made before the field, and `factory check` reports it.
CONFIG_SCHEMA = 1


def schema_problem(config, which=""):
    """Why a config.json's schema_version is not one this engine reads, naming it (which: "central " for the
    central file), or None. A missing schema_version is read as 1."""
    if "schema_version" not in config:
        return None
    v = config["schema_version"]
    if not isinstance(v, int) or isinstance(v, bool):
        return f"{which}schema_version: give it as a whole number; this engine reads {CONFIG_SCHEMA}"
    if v != CONFIG_SCHEMA:
        return (f"{which}schema_version: {v} is not a schema this engine reads (it reads {CONFIG_SCHEMA}); "
                "update HSF or fix the file")
    return None


def file_sha256(path):
    """The sha256 of the file at path, or None when it cannot be read."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def containers_problem(home, project, central=None):
    """Why a project's or the central config.json has a schema_version this engine cannot read (schema_problem), or
    the project's is outside a central limit in <home>/config.json, a container limit or a run limit
    (run_limits_problem), or has an invalid run profile (profile_problem), or None."""
    try:
        central = central_config(home) if central is None else central
        return (schema_problem(central, "central ") or schema_problem(project) or containers(central, project)[1]
                or run_limits_problem(central, project) or profile_problem(project))
    except ValueError as e:
        return str(e)


_hsf = None
FOOTER = re.compile(r"\s*^HSF \S+ · policy \S+\s*\Z", re.M)  # the last line footer() adds


def hsf():
    """The build identity (factory/bin/version.py, RM-108), worked out once per process: the "hsf" field on every
    row HSF writes. A VERSION that is not SemVer raises ValueError: nothing is stamped with a wrong version."""
    global _hsf
    if _hsf is None:
        import version  # here, not at the top: a copy of proc.py loaded on its own still imports
        _hsf = version.identity()
    return _hsf


def footer(body, policy):
    """body with the line every PR body and comment the engine posts ends with: HSF <identity> · policy <id>."""
    return f"{body.rstrip()}\n\nHSF {hsf()} · policy {policy}"


class PublishRefused(Exception):
    """publish_guard found a denylist term. The message names the term's line and length, never the term."""


def publish_guard(text, home=None):
    """Refuse to publish text that holds a term from <home>/denylist.txt (RM-011): one literal per line, any case,
    `#` starts a comment line. A refusal is a row in <home>/publish-guard.jsonl and raises PublishRefused. With no
    denylist the text goes out: the operator opts in, and the first such call is logged as a warning row."""
    home = Path(home or os.environ.get("FACTORY_HOME") or Path.home() / "factory-home")
    try:
        # utf-8-sig: a BOM (Notepad, PowerShell 5.1 -Encoding utf8) must not hide the first term
        lines = (home / "denylist.txt").read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        log = home / "publish-guard.jsonl"
        if home.is_dir() and '"no-denylist"' not in (log.read_text(encoding="utf-8") if log.exists() else ""):
            _guard_row(home, {"publish_guard": "no-denylist"})
            print(f"factory: no {home / 'denylist.txt'}, so nothing published to GitHub is checked", file=sys.stderr)
        return
    except (OSError, UnicodeDecodeError) as e:  # a folder, no permission, bad UTF-8: fail closed, as a refusal
        _guard_row(home, {"publish_guard": "unreadable"})
        raise PublishRefused(f"publish refused: {home / 'denylist.txt'} cannot be read ({type(e).__name__}); "
                             "fix or remove it and run again") from None
    low = text.casefold()
    for n, line in enumerate(lines, 1):
        term = line.strip()
        if term and not term.startswith("#") and term.casefold() in low:
            _guard_row(home, {"publish_guard": "refused", "line": n, "length": len(term)})
            raise PublishRefused(f"publish refused: the text holds the term on line {n} of the denylist "
                                 f"({len(term)} characters); take it out and run again")


def _guard_row(home, row):
    # ponytail: an unlocked append; rows are rare and short, and a lost one loses a log line, not the refusal
    with (home / "publish-guard.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **row}) + "\n")


PUBLISH = {(k, v) for k in ("pr", "issue") for v in ("create", "comment", "edit", "review")}


def guard_gh(args, data=None, home=None, cwd=None):
    """publish_guard on a gh call (its arguments after `gh`) that puts text on GitHub: a PR or issue create,
    comment, edit or review, or an `api` call that writes. The text is every argument but the --repo value,
    data (the call's standard input), and every file the call sends: --body-file/-F <path>, api --input <path>
    and api -F/--field key=@path, read from cwd. A file that cannot be read is refused."""
    args = [str(a) for a in args]
    writes = args[:1] == ["api"] and any(a.split("=")[0] in {"-f", "-F", "--field", "--raw-field", "--input"} or
                                         a.upper() in {"POST", "PATCH", "PUT"} for a in args)
    if tuple(args[:2]) not in PUBLISH and not writes:
        return
    shown = [a for i, a in enumerate(args) if a not in {"--repo", "-R"} and args[i - 1:i] not in (["--repo"], ["-R"])]
    files = []
    for i, a in enumerate(args):
        flag, eq, val = a.partition("=") if a.startswith("--") else (a, "", "")
        val = val if eq else (args[i + 1] if i + 1 < len(args) else "")
        if args[0] == "api" and flag in {"-F", "--field"} and "=@" in val:
            files.append(val.split("=@", 1)[1])
        elif flag in ({"--input"} if args[0] == "api" else {"--body-file", "-F"}):
            files.append(val)
    sent = []
    for f in files:
        if f in {"", "-"}:  # standard input: that is data
            continue
        try:
            sent.append((Path(cwd or ".") / f).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as e:
            raise PublishRefused(f"publish refused: {f} cannot be read to check it ({type(e).__name__})") from None
    publish_guard("\n".join(shown + [data or ""] + sent), home)


def without_footer(body):
    return FOOTER.sub("", body)


def policy_hash(data):
    """The sha256 of a config object, whatever its key order and whitespace."""
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def policy_revisions(home):
    """Every row of <home>/policy-revisions.jsonl, oldest first."""
    path = Path(home) / POLICY_REVISIONS
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append_revision(home, file, after, **extra):
    """Append a revision row for file (relative to home) while the caller holds policy-revisions.lock."""
    digest = policy_hash(after)
    rows = policy_revisions(home)
    last = next((r for r in reversed(rows) if r["file"] == file), None)
    if last and last["hash"] == digest and not extra:
        return digest
    before = last["after"] if last else None
    changed = sorted(k for k in {*(before or {}), *after} if (before or {}).get(k, ...) != after.get(k, ...))
    row = {"rev": len(rows) + 1, "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "file": file,
           "hash": digest, "changed": changed, "before": before, "after": after, "hsf": hsf(), **extra}
    with (Path(home) / POLICY_REVISIONS).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    return digest


def _revise(home, file, after, **extra):
    """Append a revision row for file (relative to home), whose content is now after, unless its last row has the
    same hash and this is no rollback. A row has rev, time, file, hash, the changed top-level keys, and the content
    before and after. Returns the hash."""
    with (Path(home) / "policy-revisions.lock").open("w") as held:  # two runs can start at once
        lock(held)
        return _append_revision(home, file, after, **extra)


def record_policy(home, project, central=None, config=None):
    """Record the central config.json and the project's as policy revisions when either changed since its last row.
    Returns the policy id, "<central>.<project>" with the first 12 characters of each hash, which a job's rows carry.
    Reads and appends only: the factory never edits either file. Raises ValueError for a file that is not a JSON
    object."""
    items = (("config.json", central), (f"projects/{project}/config.json", config))
    return ".".join(_revise(home, f, json_object(Path(home) / f) if data is None else data)[:12] for f, data in items)


def project_policy(conf):
    """RM-060: the project's optional <conf>/policy.md (conf is <home>/projects/<project>), plain-language rules the
    reviewers cite, as (bytes, sha256), or None when there is none. It lives beside config.json, outside the repo,
    so the branch under review cannot change it. Raises ValueError for a policy.md that is a link or not a file:
    a rule file the engine cannot read whole stops the review instead of being skipped."""
    path = Path(conf) / "policy.md"
    if not path.exists() and not path.is_symlink():
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path} is a link or not a regular file")
    data = path.read_bytes()
    return data, hashlib.sha256(data).hexdigest()


def round_policy(conf, rd):
    """The policy.md the reviewers of round folder rd read: copied there once, so every reviewer in the round reads
    the same bytes. Returns the project file's sha256, or None when the project has none, and then removes any copy
    (a page reviewer's node can write one). Raises ValueError as above, and for a copy that is a link, not a file,
    or differs from the project's file (edited by a reviewer, or the rules changed mid-round): never trusted."""
    copy, found = Path(rd) / "policy.md", project_policy(conf)
    if copy.is_symlink() or (copy.exists() and not copy.is_file()):
        raise ValueError(f"{copy} is a link or not a regular file")
    if not found:
        copy.unlink(missing_ok=True)
        return None
    if not copy.exists():
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(found[0])
    elif hashlib.sha256(copy.read_bytes()).hexdigest() != found[1]:
        raise ValueError(f"{copy} differs from the project's policy.md")
    return found[1]


def rollback_policy(home, rev):
    """The operator's rollback: write revision rev's content back to its file and record that as a new revision with
    `rollback` set to rev, so history is never rewritten. A change made by hand since the file's last row is recorded
    first. Returns the file and its new hash. Raises ValueError when there is no such revision, or its file is
    not config.json or a project's."""
    if not (Path(home) / POLICY_REVISIONS).exists():
        raise ValueError(f"no policy revision {rev} in {Path(home) / POLICY_REVISIONS}")
    with (Path(home) / "policy-revisions.lock").open("w") as held:  # serialise capture, file replace and append
        lock(held)
        row = next((r for r in policy_revisions(home) if r["rev"] == rev), None)
        if row is None:
            raise ValueError(f"no policy revision {rev} in {Path(home) / POLICY_REVISIONS}")
        if not re.fullmatch(r"config\.json|projects/(?!\.\.?/)[^/\\]+/config\.json", row["file"]):
            raise ValueError(f"policy revision {rev} names {row['file']!r}, not config.json or a project's")
        path = Path(home) / row["file"]
        _append_revision(home, row["file"], json_object(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(row["after"], indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        return row["file"], _append_revision(home, row["file"], row["after"], rollback=rev)


def run_command(role, job_id, cmd, cwd, env=None, stage=None, values=None, **popen_kwargs):
    """Start an agent stage, checks.sh or setup.sh for job_id and return its Popen; the caller waits and reads.
    In local mode it is subprocess.Popen with the arguments unchanged. In docker mode it goes to the launcher through
    this file's `launch` client, which the caller kills to stop it: an agent stage as `stage`, its agent name; and
    checks.sh or setup.sh (cmd is [bash, script]) as `stage` or else `role`, with only the script as input and
    `values` set in the container. In local mode `values` is not used: env carries them."""
    if role not in ROLES:
        sys.exit(f"factory: unknown role {role!r} for run_command; the roles are {', '.join(ROLES)}")
    if role != "agent" and stage not in (None, *SCRIPT_STAGES[role]):
        sys.exit(f"factory: {role} cannot run as {stage!r}; it runs as {' or '.join(SCRIPT_STAGES[role])}")
    if runner() == "docker":
        if role == "agent" and not stage:
            sys.exit("factory: run_command needs the stage name for an agent in docker mode")
        if role == "git":
            stage = stage or "bundle"
        elif role != "agent":
            stage = stage or role
            cmd = script_run(stage, job_id, Path(cmd[-1]), values)
        return subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "launch", stage, job_id, json.dumps(cmd)],
                                cwd=cwd, env=env, **popen_kwargs)
    return subprocess.Popen(cmd, cwd=cwd, env=env, **popen_kwargs)


def communicate(p, **kwargs):
    """p.communicate(**kwargs) for a process run_command started. If waiting fails in any way (Ctrl+C, a timeout,
    an error reading its output), stop the process and everything it started before raising, so nothing is left
    running without the script that waits for it."""
    try:
        return p.communicate(**kwargs)
    except BaseException:
        kill_tree(p.pid)
        p.kill()  # ponytail: on POSIX kill_tree needs p in its own session; without one, only p itself is stopped
        raise


def wait_tail(p, timeout=None, keep=262144):
    """Wait for a process run_command started with stdout=PIPE and return the last `keep` or so bytes it printed.
    Unlike communicate, output that never ends costs at most `keep` bytes of memory. Stops the process on failure."""
    tail = collections.deque(maxlen=max(1, keep // 65536))
    reader = threading.Thread(target=lambda: tail.extend(iter(lambda: p.stdout.read(65536), b"")), daemon=True)
    reader.start()
    try:
        p.wait(timeout=timeout)
    except BaseException:
        kill_tree(p.pid)
        p.kill()
        raise
    reader.join(10)
    return b"".join(tail)


def launch_request(stage, job_id, cmd, lab="claude"):
    """The launcher request for one run. An agent stage carries the JOB_ENV values that are set in this
    environment; a checks.sh, setup.sh or git run carries none, so project and branch code never gets the model login.
    A lab other than claude is named in the request; claude's is left out, so today's requests are unchanged."""
    scripts = {s for stages in SCRIPT_STAGES.values() for s in stages}
    env = {} if stage in scripts else {k: os.environ[k] for k in JOB_ENV if k in os.environ}
    req = {"project": os.environ.get("FACTORY_PROJECT", ""), "job": job_id, "role": stage, "command": cmd, "env": env}
    return req if lab == "claude" else {**req, "lab": lab}


def launch(stage, job_id, cmd):
    """docker mode's client: send launch_request's request to the launcher, write the container's output to stdout
    as it comes, and return its exit code."""
    request = launch_request(stage, job_id, cmd)
    path = os.environ.get("FACTORY_LAUNCHER", "/run/launcher/launcher.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(path)
            s.sendall(json.dumps(request).encode() + b"\n")
            f, out = s.makefile("rb"), sys.stdout.buffer
            while True:
                head = f.read(4)
                if len(head) < 4:
                    raise OSError("the launcher hung up")
                (n,) = struct.unpack(">I", head)
                if n == 0:
                    return struct.unpack(">i", f.read(4))[0]
                out.write(f.read(n))
                out.flush()
    except (OSError, AttributeError, struct.error) as e:  # AttributeError: no AF_UNIX on this system
        print(f"factory: the launcher at {path}: {e}", file=sys.stderr)
        return 1


def stage_folders(job_folder, role, checks=None, lab="claude"):
    """docker mode: make a stage run's folders fresh and return (inputs, output). The inputs are a copy of the job
    folder without the engine records; the output folder is empty. They are <work>/<project>/runs/<job>/<role>/in
    and /out, where the launcher mounts them from. Also makes the job's Claude session folders and its working
    copy's folder, for a job whose clone `job create` could not make. For the builder it also copies `checks`, the
    project's checks.sh, alone into the run's checks/ folder, and makes the job's private cache. For a `lab` other
    than claude it also makes that lab's session folders, sessions/<lab>/<job> and holdout-<lab>-sessions/<job>
    (RM-088 slice 4b). Raises ValueError, before touching anything, for a `lab` that is not a lab name."""
    if not (isinstance(lab, str) and LAB_NAME.fullmatch(lab)):
        raise ValueError(f"lab must be a lab name, not {lab!r}")
    job_folder = Path(job_folder)
    work, job_id = job_folder.parents[1], job_folder.name
    run = work / "runs" / job_id / role
    shutil.rmtree(run, ignore_errors=True)
    shutil.copytree(job_folder, run / "in",
                    ignore=lambda d, names: ENGINE_RECORDS & set(names) if Path(d) == job_folder else ())
    (run / "out").mkdir()
    for folder in (work / "sessions" / job_id, work / "holdout-sessions" / job_id, work / "worktrees" / job_id):
        folder.mkdir(parents=True, exist_ok=True)
    if lab != "claude":
        for folder in (work / "sessions" / lab / job_id, work / f"holdout-{lab}-sessions" / job_id):
            folder.mkdir(parents=True, exist_ok=True)
    if role == "builder":  # its own checks command: the project's checks.sh alone, and the job's private cache
        (run / "checks").mkdir()
        if checks and Path(checks).exists():
            shutil.copyfile(checks, run / "checks" / "checks.sh")
        private_cache(work, job_id)
    return run / "in", run / "out"


def exempt_manifest(repo, commit, patterns):
    """docker mode: {path: blob hash} for the regular files (mode 100644 or 100755) of `commit` in `repo`, the
    engine's own clone, that are at most 1,000,000 bytes and match one of `patterns` (bytes regexes), the files
    verify.py may exempt from its token scan (RM-087). Paths are POSIX and relative to the repo root. Runs git only
    in `repo`; raises subprocess.CalledProcessError when git fails. Holds no file content, only names and hashes."""
    listing = subprocess.run(["git", "ls-tree", "-r", "-z", "-l", commit], cwd=repo, capture_output=True, check=True)
    candidates = []
    for entry in listing.stdout.split(b"\0"):
        meta, _, path = entry.partition(b"\t")
        fields = meta.split()
        if (len(fields) == 4 and fields[0] in (b"100644", b"100755") and fields[1] == b"blob"
                and int(fields[3]) <= 1_000_000):
            candidates.append((os.fsdecode(path), fields[2]))
    if not candidates:
        return {}
    found = {}
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as batch:
        for path, blob in candidates:  # one at a time, so one blob is held: "<blob> blob <size>\n<content>\n"
            batch.stdin.write(blob + b"\n")
            batch.stdin.flush()  # git flushes each object without --buffer, so this cannot deadlock
            size = int(batch.stdout.readline().split()[2])
            data = batch.stdout.read(size)
            batch.stdout.read(1)
            if any(p.search(data) for p in patterns):
                found[path] = blob.decode()
        batch.stdin.close()
    if batch.returncode:
        raise subprocess.CalledProcessError(batch.returncode, batch.args)
    return found


def script_run(role, job_id, script, values=None):
    """docker mode: make a checks.sh or setup.sh run's input and output folders fresh, the input holding only a copy
    of the script, make the cache the launcher mounts, and return the command the container runs: the script with
    `values` set. For setup-base the engine has already put the clean copy of the base commit in the run's work/, and
    for setup-gate and checks the gate has put its clean checkout in runs/<job>/gate/work."""
    work = layout()["jobs"].parent
    run = work / "runs" / job_id / role
    for folder in (run / "in", run / "out"):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    shutil.copyfile(script, run / "in" / script.name)
    if role == "setup":  # the job's setup starts from the trusted cache, whatever was in its private one
        private_cache(work, job_id, fresh=True)
    elif role == "setup-gate":  # the gate's setup too, in a copy of its own that nothing of the job's reaches
        private_cache(work, job_id, fresh=True, kind="gate")
    else:  # setup-base writes the trusted cache, checks reads it
        (work / "caches" / "trusted").mkdir(parents=True, exist_ok=True)
    return ["env", *(f"{k}={v}" for k, v in (values or {}).items()), "bash", f"/job/{script.name}"]


def git_run(role, job_id):
    """docker mode: make a bundle, sync, head or archive run's input and output folders fresh,
    <work>/runs/<job>/<role>/in and /out, and return them. The engine puts sync's bundle in the input folder; bundle
    writes job.bundle, head writes head and archive its five files (git_command) to the output one."""
    run = layout()["jobs"].parent / "runs" / job_id / role
    for folder in (run / "in", run / "out"):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
    return run / "in", run / "out"


# The bundle run's exit code when the job's working copy has uncommitted changes.
UNCOMMITTED = 3
BUNDLE_LIMIT = 500_000_000  # ponytail: bytes; the bundle carries the branch's whole history and is read into memory


def check_bundle(data, ref, repo, name="job.bundle"):
    """The commit a bundle a job container wrote carries, after checking it as data: a version 2 bundle with no
    prerequisites, of `ref` alone at a full SHA, whose objects pass git's checks (index-pack --strict, which also
    stores them in `repo`, the engine's clone) and whose SHA is a commit there. Raises ValueError naming `name`."""
    cut = data.find(b"\n\n")
    top, pack = data[:max(cut, 0)], memoryview(data)[cut + 2:]  # a view, not a second copy of up to 500 MB
    lines = top.decode("utf-8", "replace").split("\n")
    if cut < 0 or lines[0] != "# v2 git bundle":
        raise ValueError(f"{name} is not a version 2 git bundle")
    if any(line.startswith("-") for line in lines[1:]):
        raise ValueError(f"{name} needs commits it does not carry")
    refs = [line.split(" ", 1) for line in lines[1:]]
    if [r[-1] for r in refs] != [ref] or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", refs[0][0]):
        raise ValueError(f"{name} carries {', '.join(r[-1] for r in refs) or 'no ref'}, not only {ref}")
    # Object checks done here, not left to fetch.fsckObjects: before git 2.46, fetch from a bundle skipped them.
    checked = subprocess.run(["git", "index-pack", "--stdin", "--strict"], cwd=repo, input=pack, capture_output=True)
    if checked.returncode != 0:
        raise ValueError(f"git's object checks refused {name}: "
                         + checked.stderr.decode("utf-8", "replace").strip()[-2000:])
    commit = refs[0][0]
    kind = subprocess.run(["git", "cat-file", "-t", commit], cwd=repo, capture_output=True, text=True)
    if kind.stdout.strip() != "commit":
        raise ValueError(f"{name}'s {ref} is not a commit")
    return commit


def git_command(role, job_id, base="", merge=""):
    """docker mode: the one command a bundle, sync or head run's container may run, in the job's clone at /work. The
    launcher refuses any other. bundle writes the job's branch, factory/<job>, with its whole history, to
    /out/job.bundle, and exits UNCOMMITTED when the working copy has uncommitted changes. sync fetches origin/<base>
    from /job/sync.bundle, which the engine wrote from its own clone, and with `merge` "yes" merges it into the job's
    branch. head verifies HEAD matches factory/<job> and writes the commit SHA to /out/head. archive writes what the
    engine archives before it deletes the clone (RM-109): bundle.bundle (factory/<job>, whole history), changes.patch
    (the uncommitted changes), status, untracked.tar (the untracked files, links stored as links, a nested repository
    refused) and head (HEAD's SHA), and fails if HEAD does not resolve or any step fails. Values go to sh as
    arguments, never into the script."""
    if role == "bundle":
        return ["sh", "-c", 'test -z "$(git --no-optional-locks status --porcelain)" || '
                f'{{ echo "the working copy has uncommitted changes"; exit {UNCOMMITTED}; }}; '
                'git bundle create -q /out/job.bundle "$1"', "bundle", f"refs/heads/factory/{job_id}"]
    if role == "sync":
        return ["sh", "-c", 'git fetch -q --no-tags /job/sync.bundle "+refs/remotes/origin/$1:refs/remotes/origin/$1" '
                '&& if [ -n "$2" ]; then git merge -q --no-edit "origin/$1" || { git merge --abort; exit 1; }; fi',
                "sync", base, merge]
    if role == "head":
        return ["sh", "-c",
                'h=$(git --no-optional-locks rev-parse --verify -q HEAD) || exit 1; '
                'b=$(git --no-optional-locks rev-parse --verify -q "$1") || exit 1; '
                '[ "$h" = "$b" ] || { echo "HEAD ($h) does not match $1 ($b)"; exit 1; }; '
                'printf "%s\\n" "$h" > "/out/head"',
                "head", f"refs/heads/factory/{job_id}"]
    if role == "archive":  # ponytail: dash has no pipefail, so the untracked list goes through a file
        return ["sh", "-c",
                'set -e; h=$(git --no-optional-locks rev-parse --verify -q HEAD) || exit 1; '
                'git --no-optional-locks bundle create -q /out/bundle.bundle "$1"; '
                'git --no-optional-locks diff --binary HEAD > /out/changes.patch; '
                'git --no-optional-locks status --porcelain --untracked-files=all > /out/status; '
                'l=$(mktemp); git --no-optional-locks ls-files -z --others --exclude-standard > "$l" || exit 1; '
                'if tr "\\0" "\\n" < "$l" | grep -q "/$"; then echo "a nested repository is not archived"; exit 1; fi; '
                'tar --null --no-recursion -T "$l" -cf - > /out/untracked.tar; rm -f "$l"; '
                'printf "%s\\n" "$h" > /out/head',
                "archive", f"refs/heads/factory/{job_id}"]
    sys.exit(f"factory: no git command for {role!r}")


def private_cache(work, job_id, fresh=False, kind="jobs"):
    """docker mode: the job's private package cache, <work>/caches/jobs/<job>, or with `kind` "gate" the gate's,
    <work>/caches/gate/<job>. The first call, and every call with `fresh`, makes it a copy of the project's trusted
    cache, <work>/caches/trusted, which it makes when missing; other calls keep what the job wrote. factory/bin/job
    deletes the job's when the job ends, and factory/bin/gate the gate's when the gate ends."""
    trusted, private = Path(work) / "caches" / "trusted", Path(work) / "caches" / kind / job_id
    trusted.mkdir(parents=True, exist_ok=True)
    if fresh:
        shutil.rmtree(private, ignore_errors=True)
    if not private.exists():
        partial = private.with_name(private.name + ".partial")
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(trusted, partial, symlinks=True)  # a link is copied as a link, never followed
        partial.rename(private)
    return private


def remove_tree(path):
    """Delete a folder a job container wrote, such as a job's clone or the gate's clean checkout. Safe to repeat, and
    it never raises. A link in it is deleted, never followed, and nothing is chmod-ed through one."""
    path = Path(path)
    if path.is_symlink():
        return
    if WINDOWS and not str(path).startswith("\\\\"):  # else Windows deletes no path over 260 characters, and git makes them
        path = Path("\\\\?\\" + os.path.abspath(path))
    if path.exists() and not WINDOWS:
        for top, names, _ in os.walk(path):  # it follows no link; a read-only folder keeps what is in it
            for name in (top, *(os.path.join(top, n) for n in names)):
                with contextlib.suppress(OSError):
                    if not os.path.islink(name):
                        os.chmod(name, 0o700)
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists():  # Windows: a clone's git objects are read-only files, which Windows will not delete as they are
        def writable(func, name, _):
            link = os.path.islink(name) or getattr(os.path, "isjunction", lambda _: False)(name)
            try:
                if not link:  # a link's target may be anything outside the folder: never chmod through it
                    os.chmod(name, stat.S_IWRITE)
                    func(name)
            except OSError:
                pass
        shutil.rmtree(path, **({"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}))


def collect(output, job_folder, names, limit=OUTPUT_LIMIT):
    """Copy the named files, the only ones this stage may write, from its output folder into the job folder, and
    return the names copied. A missing file, one reached through a link, or one over the limit is left out."""
    copied = []
    for name in names:
        data = _read_no_links(Path(output), name, limit)
        if data is None:
            continue
        dest = Path(job_folder) / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        copied.append(name)
    return copied


def read_output(output, name, limit=OUTPUT_LIMIT):
    """The bytes of the file `name` in a run's output folder, or None when it is missing, over the limit or reached
    through a link."""
    return _read_no_links(Path(output), name, limit)


def _read_no_links(root, name, limit):
    """The bytes of the regular file root/name, or None when it is missing, over the limit, or any part of the path
    under root is a link. A stalled stage's container can still be running while this reads, so nothing is checked
    and then opened again: each part is opened without following a link, and the file is read from what was opened."""
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    if not (hasattr(os, "O_NOFOLLOW") and os.open in os.supports_dir_fd):
        # Windows has neither; docker mode's control always runs on Linux, so this path is for tests only.
        src = root / name
        if any((root / "/".join(parts[:i])).is_symlink() for i in range(1, len(parts) + 1)) or not src.is_file():
            return None
        data = src.read_bytes()
        return data if len(data) <= limit else None
    fds = []
    try:
        fds.append(os.open(root, os.O_RDONLY | os.O_DIRECTORY))
        for part in parts[:-1]:
            fds.append(os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fds[-1]))
        # O_NONBLOCK: opening a pipe the stage left there must not wait for a writer.
        fds.append(os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fds[-1]))
        if not stat.S_ISREG(os.fstat(fds[-1]).st_mode):
            return None
        with os.fdopen(os.dup(fds[-1]), "rb") as f:
            data = f.read(limit + 1)
        return data if len(data) <= limit else None
    except OSError:  # missing, or a link (ELOOP), or not a folder
        return None
    finally:
        for fd in fds:
            os.close(fd)


def approver_answer(job_folder):
    """docker mode: the bytes of the answer in the approver's output folder, or None when there is none or it is an
    APPROVE. One that cannot be read (too large, a link, a folder) is an ESCALATE that says so."""
    out = Path(job_folder).parents[1] / "runs" / Path(job_folder).name / "approver" / "out"
    names = ("decision.md", "job/decision.md")  # the two places `run` copies it from
    for name in names:
        data = read_output(out, name)
        if data is not None:  # the first line as `job` and `run` read it, where a bare CR ends a line too
            line = data.decode("utf-8", "replace").replace("\r", "\n").split("\n", 1)[0].strip()
            return None if line == "APPROVE" else data
    if any(os.path.lexists(out / name) for name in names):
        return b"ESCALATE\n\n## Why\nThe approver's decision.md could not be read: it is too large, or not a plain file.\n"
    return None


def rescue_decision(job_folder):
    """Copy what the approver wrote before its run was killed, as `run` would have. An APPROVE is asked for again."""
    data = approver_answer(job_folder)
    if data is not None:
        (Path(job_folder) / "decision.md").write_bytes(data)


def bash():  # Windows: outside Git Bash, "bash" on PATH is WSL, which can't read E:/ paths
    git = shutil.which("git") if WINDOWS else None
    for root in (Path(git).resolve().parents[1:3] if git else ()):
        if (root / "bin" / "bash.exe").exists():
            return str(root / "bin" / "bash.exe")
    return shutil.which("bash") or "bash"


def _kill_children_with_this_process():
    """Put this process in a Windows job object that kills every process in it
    when the last handle closes, which is when this process ends, however it ends.
    Children join the job automatically; spawn_detached breaks away from it."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_ulonglong * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kill_on_close, breakaway_ok, extended_limits = 0x2000, 0x800, 9
    job = kernel32.CreateJobObjectW(None, None)
    info = Extended()
    info.BasicLimitInformation.LimitFlags = kill_on_close | breakaway_ok
    ok = job and kernel32.SetInformationJobObject(
        wintypes.HANDLE(job), extended_limits, ctypes.byref(info), ctypes.sizeof(info)
    ) and kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(kernel32.GetCurrentProcess()))
    if not ok:
        print(f"factory: warning: child processes won't be stopped with this script "
              f"(Windows error {ctypes.get_last_error()})", file=sys.stderr)
    # The handle is never closed: it closes when this process ends, and the job's processes go with it.


def lock(f, wait=True):
    """Take an exclusive lock on the open file f, blocking until it is free. With wait=False, return at once
    whether it was taken. The OS lets go when the holder dies, so a dead process never keeps the lock."""
    if WINDOWS:
        import msvcrt
        while True:  # msvcrt's own blocking lock gives up after about 10 seconds
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                if not wait:
                    return False
                time.sleep(0.2)
    else:
        import fcntl
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            return True
        except BlockingIOError:
            return False


def try_lock(f):
    """Take an exclusive lock on the open file f if no process holds it, without waiting. True when taken.
    The lock goes when the file is closed or the process ends, however it ends."""
    if WINDOWS:
        import msvcrt
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def approval(action, target, shown):
    """The hash an operator approves: of the action, its target and exactly what they were shown (RM-103)."""
    return hashlib.sha256(json.dumps([action, target, shown], sort_keys=True).encode()).hexdigest()[:16]


def approved(jobs, action, target, shown, given, allowed=True):
    """Whether `given` approves what `shown` is now. Re-hashed at the moment of acting, so an approval of
    something that has since changed is refused. Each check is a row in the jobs folder's events.jsonl.
    allowed: False when the caller refuses it for another reason, so the row does not say ok."""
    ok = allowed and given == approval(action, target, shown)
    jobs.mkdir(parents=True, exist_ok=True)
    with (jobs / "events.lock").open("w") as held:  # as job's log_event: a run may be logging too
        lock(held)
        with (jobs / "events.jsonl").open("a") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "approval": action,
                                "target": target, "hash": given, "ok": ok, "hsf": hsf()}) + "\n")
    return ok


def spawn_detached(cmd, cwd, log_path):
    """Start cmd in the background, outside this script's job object, logging to log_path."""
    flags = 0x01000000 | 0x00000200 | 0x08000000 if WINDOWS else 0  # breakaway, new group, no window
    with open(log_path, "ab") as log:
        p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                             creationflags=flags, start_new_session=not WINDOWS)
    return p.pid


def listening(port):
    if not WINDOWS:
        res = subprocess.run(["lsof", f"-tiTCP:{port}", "-sTCP:LISTEN"], capture_output=True, text=True)
        return {int(p) for p in res.stdout.split()}
    res = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    res += subprocess.run(["netstat", "-ano", "-p", "TCPv6"], capture_output=True, text=True).stdout
    pids = set()
    for line in res.splitlines():
        cols = line.split()
        if len(cols) == 5 and cols[3] == "LISTENING" and cols[1].rsplit(":", 1)[-1] == str(port):
            pids.add(int(cols[4]))
    return pids


def kill_tree(pid):
    """Stop a process and everything it started. On POSIX the process must have
    been started in its own session (start_new_session=True)."""
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.killpg(pid, 9)
        except ProcessLookupError:
            pass


def stop_port(port):
    """Stop every process listening on port and its children. Returns the PIDs stopped."""
    pids = listening(port)
    for pid in pids:
        if WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
        else:
            os.kill(pid, 15)
    return pids


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "launch":
        sys.exit(launch(sys.argv[2], sys.argv[3], json.loads(sys.argv[4])))
    if len(sys.argv) == 3 and sys.argv[1] == "stop-port" and sys.argv[2].isascii() and sys.argv[2].isdigit():
        stopped = stop_port(int(sys.argv[2]))
        print(f"port {sys.argv[2]}: " + (f"stopped {', '.join(map(str, sorted(stopped)))}" if stopped else "nothing listening"))
    else:
        sys.exit(__doc__.strip())
