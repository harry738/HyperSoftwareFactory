#!/usr/bin/env python
"""Run the real factory/bin/job and factory/bin/run through every order of steps, faults and person acts within the
bounds below, and check that a job handed to a person is never merged before that person answers.

Usage: python .claude/skills/verify-human-hold/explore.py [--seconds N] [--together] [--wide]

Exit codes: 0 clean; 1 a new violation; 2 the search was cut short or the harness broke (no verdict);
3 only the known findings. SKILL.md, beside this file, says how to read the output.
"""
import argparse
import builtins
import contextlib
import fnmatch
import functools
import gc
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
from collections import Counter, deque, namedtuple
from pathlib import Path
from types import SimpleNamespace

BIN = Path(__file__).resolve().parents[3] / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

# The bounds. ROUNDS caps the job's build rounds. Each budget is a start of the search, with totals for one trace: three
# starts, because all of it in one takes far longer. odd_ci: CI can also be lost, never started, or fail in a file the
# change does not touch.
MAX_ROUNDS, ROUNDS, HANDOFFS = 3, 3, 2
BUDGETS = [{"acts": 1, "faults": 1, "conflicts": 1, "policy": 0, "odd_ci": 0},
           {"acts": 1, "faults": 0, "conflicts": 2, "policy": 0, "odd_ci": 0},
           {"acts": 1, "faults": 0, "conflicts": 1, "policy": 1, "odd_ci": 1}]
TOGETHER = [{"acts": 1, "faults": 1, "conflicts": 2, "policy": 1, "odd_ci": 1}]
FAULTY = ("approve", "merging", "needs-human")  # the stages whose steps can fail; `--wide` lets every step fail

# Violations of the code at the skill's sync commit, by signature. Delete an entry when its fix lands, or its return
# would show as known.
KNOWN = {}

ID, PERSON, APPROVER = "001-x", "PERSON-SAID", "APPROVER-SAID"
USAGE = b'{"agent": "builder", "round": 0, "cost_usd": 1}\n'
State = namedtuple("State", "files world")  # files: {name: (bytes, age rank)}; world: GitHub, budgets and the ghosts


class World(SimpleNamespace):
    """head, ci, conflict, comment, merged: the pretend GitHub. owed: unanswered hand-offs as (cause, how it was lost).
    seen: what this trace has been through, for P3."""
    def copy(self):
        return World(**vars(self))


# ---- The jobs folder, in memory ----------------------------------------------
# The engine's own file calls land here for any path in the jobs folder. FILES maps a name in the job folder to (bytes,
# time of the write); a folder ends in "/", and a file beside the job folder starts with "../". Every write is a place
# to be killed. ponytail: a write is whole or not there, so a half-written decision.md is not covered.

FILES = {}
REAL = SimpleNamespace(open=io.open, stat=os.stat, listdir=os.listdir, scandir=os.scandir, mkdir=os.mkdir,
                       replace=os.replace, unlink=os.unlink, exists=os.path.exists, isfile=os.path.isfile,
                       isdir=os.path.isdir, glob=Path.glob, iterdir=Path.iterdir)


def name_of(path):
    """The path's name in FILES, or None when it is outside the jobs folder."""
    if type(path) is not str:
        if not hasattr(path, "__fspath__"):
            return None
        path = os.fspath(path)
    return place(path)


@functools.lru_cache(None)
def place(path):
    if type(path) is not str or not path.startswith(JOBS):
        return None
    path = path[len(JOBS):].replace("\\", "/").strip("/")
    return path[len(ID) + 1:] if (path + "/").startswith(ID + "/") else "../" + path


def have(name):
    return name in ("", "../") or name in FILES or name + "/" in FILES


def history(name):
    """Files the engine only logs to, which `capture` does not keep: usage rows and an agent's instructions."""
    return name == "usage.jsonl" or name.startswith("agent-")


def wrote(name, data):
    if not name.endswith((".tmp", ".lock")) and not name.startswith("../"):
        fault_point(f"the write of {name}")
        S.dirty = S.dirty or not history(name)
    FILES[name] = (data, tick())


class Written(io.BytesIO):
    def close(self):
        if not self.closed:
            wrote(self.name, self.getvalue())
        super().close()


def mem_open(path, mode="r", buffering=-1, encoding=None, errors=None, newline=None, *rest, **more):
    name = name_of(path)
    if name is None:
        return REAL.open(path, mode, buffering, encoding, errors, newline, *rest, **more)
    kind = mode.replace("b", "").replace("t", "")
    if kind not in ("r", "w", "a"):
        raise RuntimeError(f"no stand-in for open mode {mode!r}")
    if kind != "w" and name not in FILES and (kind == "r" or have(name)):
        raise FileNotFoundError(2, "No such file", str(path))
    if kind != "r" and "/" in name.removeprefix("../") and name.rsplit("/", 1)[0] + "/" not in FILES:
        raise FileNotFoundError(2, "No such folder", str(path))
    f = io.BytesIO(FILES[name][0]) if kind == "r" else Written()
    if kind != "r":
        f.name = name
        f.write(FILES[name][0] if kind == "a" and name in FILES else b"")
    if "b" in mode:
        return f
    return io.TextIOWrapper(f, encoding or "utf-8", errors, newline if kind == "r" or newline is not None else "\n")


def mem_stat(path, *a, **k):
    name = name_of(path)
    if name is None:
        return REAL.stat(path, *a, **k)
    if not have(name):
        raise FileNotFoundError(2, "No such file", str(path))
    data, at = FILES.get(name, (b"", 0))
    return os.stat_result((0o100644 if name in FILES else 0o40755, 0, 0, 1, 0, 0, len(data), at, at, at))


def mem_mkdir(path, *a, **k):
    name = name_of(path)
    if name is None:
        return REAL.mkdir(path, *a, **k)
    if have(name):
        raise FileExistsError(17, "File exists", str(path))
    wrote(name + "/", b"")


def mem_replace(src, dst, **k):
    name = name_of(src)
    if name is None:
        return REAL.replace(src, dst, **k)
    if name not in FILES:
        raise FileNotFoundError(2, "No such file", str(src))
    wrote(name_of(dst), FILES[name][0])
    del FILES[name]


def mem_unlink(path, **k):
    name = name_of(path)
    if name is None:
        return REAL.unlink(path, **k)
    if name not in FILES:
        raise FileNotFoundError(2, "No such file", str(path))
    wrote(name, b"")
    del FILES[name]


def children(name):
    head = name + "/" if name not in ("", "..", "../") else "" if name == "" else "../"
    rest = {n[len(head):].rstrip("/") for n in FILES if n.startswith(head) and n != head and (head or n[:3] != "../")}
    return sorted({n for n in rest if "/" not in n} | ({ID} if head == "../" else set()))


def mem_iterdir(self):
    return REAL.iterdir(self) if name_of(self) is None else iter([self / n for n in children(name_of(self))])


def refuse(name):
    raise RuntimeError(f"no stand-in for listing {name!r} other than Path.glob and Path.iterdir")


def mem_glob(self, pattern, **k):
    if name_of(self) is None:
        return REAL.glob(self, pattern, **k)
    if "/" in pattern:
        raise RuntimeError(f"no stand-in for the glob {pattern!r}")
    return iter([self / n for n in children(name_of(self)) if fnmatch.fnmatchcase(n, pattern)])


def use_memory():
    either = lambda real, mine: lambda p=".": real(p) if name_of(p) is None else mine(name_of(p))
    io.open = builtins.open = mem_open
    os.stat, os.mkdir, os.replace, os.rename = mem_stat, mem_mkdir, mem_replace, mem_replace
    os.unlink = os.remove = mem_unlink
    Path.glob, Path.iterdir = mem_glob, mem_iterdir
    os.listdir, os.scandir = either(REAL.listdir, refuse), either(REAL.scandir, refuse)
    os.path.exists = os.path.lexists = either(REAL.exists, have)
    os.path.isfile = either(REAL.isfile, lambda n: n in FILES)
    os.path.isdir = either(REAL.isdir, lambda n: have(n) and n not in FILES)
    proc.lock = lambda f, wait=True: True  # one command at a time here: its lock would hold off the others


# ---- The real modules, with stand-ins at their edges -------------------------

HOME = None  # a temporary factory home, made after proc.setup() has started Python again in UTF-8 mode


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


def prepare():
    global job, run, JOBS, JOB_DIR
    config = json.loads((BIN.parent / "config.json").read_text(encoding="utf-8"))
    config.update(unattended_merge=True, evidence_gate=True, max_rounds=MAX_ROUNDS)
    (HOME / "projects" / "test").mkdir(parents=True)
    (HOME / "projects" / "test" / "config.json").write_text(json.dumps(config))
    (HOME / "config.json").write_text(json.dumps({"runner": "docker"}))
    os.environ.update(FACTORY_HOME=str(HOME), FACTORY_PROJECT="test", FACTORY_GH="gh")
    proc._hsf = "test"
    proc.guard_gh = lambda *a, **k: None
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        job, run = load_script("job"), load_script("run")
    if problem := proc.merge_problem(job.CONFIG, job.CENTRAL):
        raise RuntimeError(f"the harness config does not allow an unattended merge: {problem}")
    JOBS, JOB_DIR = str(job.JOBS), job.JOBS / ID
    use_memory()

    job._operator, job._policy = "op", "policy"
    job.run, job.now = fake_run, lambda: stamp(tick())
    job.append_event = lambda row: None
    job.kaizen = SimpleNamespace(CLOSES=())
    job.always_stop = lambda j: []
    job.write_evidence = lambda j: ("digest", sha())
    job.post_evidence = lambda j, written=None: None
    job.file_flake_issue = lambda: None
    job.held_by_red_base = lambda j: False
    job.stop_the_line = lambda failed: (failed, [])
    job.import_commits = job.tip_of = lambda j: sha()
    job.sync_clone = lambda j, merge=False: (0, "")
    job.merged_faithfully = lambda *a: True
    job.unreviewed_files = lambda j, gated: []
    job.remove_worktree = lambda *a, **k: None
    job.ac_problems = lambda *a: ""
    job.wait_for_ci = fake_ci
    job.merge_when_allowed = fake_merge
    job.subprocess = SimpleNamespace(run=fake_merge_gate, CalledProcessError=job.subprocess.CalledProcessError,
                                     SubprocessError=job.subprocess.SubprocessError)
    run.job, run.script = fake_job, fake_script
    run.build, run.review, run.watch = fake_build, fake_review, fake_watch
    # run_agent and attempts are the real ones. Money, the quota reading and the command line are not looked at.
    definition = functools.cache(run.agent_definition)
    run.agent_definition = lambda name: dict(definition(name))
    run.LADDER, run.RETRY_WAITS = [definition("approver")["model"], "the next model"], [0]
    run.reserve, run.release, run.save = lambda j, agent, wait=False: ("r", 1.0), lambda rid: None, lambda held: None
    run.budget_lock = lambda: contextlib.nullcontext({})
    run.over_quota, run.quota_seen = lambda *a: None, lambda *a: None
    run.quota_clear, run.now_utc = lambda started: False, lambda: stamp(0)
    run.harness.claude_command = lambda *a, **k: []
    proc.stage_folders, proc.collect = lambda *a, **k: (None, None), fake_collect
    proc.read_output = lambda *a, **k: None


W = None  # the world of the step that is running
S = SimpleNamespace(live=False, clock=0)  # the step: script and taken choices, notes, kill snapshots, clock


def sha():
    return f"{W.head:040x}"


def tick():
    S.clock += 1
    return S.clock


def stamp(n):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(n))


def choose(*options):
    """One of the options. The step is run again for each other one."""
    i = S.script[len(S.taken)] if len(S.taken) < len(S.script) else 0
    S.taken.append((i, len(options)))
    return options[i]


def note(text):
    S.notes.append(text)


def fault_point(where):
    """A kill here leaves the disk as it is now: keep that as a state of its own, once per change to the disk."""
    if S.live and S.dirty and S.faults and W.faults:
        S.dirty = False
        S.kills.append((where, capture(), W.copy(), list(S.notes)))


def fake_run(cmd, cwd=None, check=True):
    """job.run: gh and git, answering only what the real ones can."""
    done = lambda out="", code=0, err="": SimpleNamespace(returncode=code, stdout=out, stderr=err)
    if cmd[0] == "git":
        if cmd[1] == "rev-parse":
            return done(sha() + "\n")
        return done({"rev-list": "1\n", "diff": "a.py\0"}.get(cmd[1], ""))
    what = " ".join(cmd[:3])
    fault_point(f"`{what}`")
    if S.faults and W.faults and choose("ok", "error") == "error":
        W.faults -= 1
        S.fault = True
        note(f"GitHub answers `{what}` with an error")
        if check:
            raise job.Refused(f"`{what}` failed: HTTP 502")
        return done(code=1, err="HTTP 502")
    if cmd[1:3] == ["pr", "view"]:
        if "mergeable" in cmd[-1] and W.conflicts and not W.conflict and choose(False, True):
            W.conflict, W.conflicts = True, W.conflicts - 1
            note("the base has moved and the pull request conflicts")
        said = [{"createdAt": W.comment, "body": f"/factory {PERSON}", "author": {"login": "op"}}] if W.comment else []
        return done(json.dumps({
            "state": "MERGED" if W.merged else "OPEN", "isDraft": True, "headRefOid": sha(), "baseRefName": job.BASE,
            "mergeable": "CONFLICTING" if W.conflict else "MERGEABLE", "reviews": [], "files": [],
            "comments": said if "headRefOid" in cmd[-1] else []}))
    if cmd[1:3] == ["pr", "checks"]:
        S.ci = look_at_ci("green", "red", "billing", "lost", "flake")
        return done(json.dumps([{"name": "test", "bucket": {"green": "pass", "lost": "cancel"}.get(S.ci, "fail"),
                                 "link": "" if S.ci in ("green", "red") else "x/actions/runs/1/job/2"}]))
    if cmd[1] == "api" and "/actions/jobs/" in cmd[2]:
        ran = {"runner_name": "r", "steps": [{"conclusion": "failure"}]} if S.ci == "flake" else {"steps": []}
        return done(json.dumps({"conclusion": "failure", **ran}))
    if cmd[1] == "api":  # the PR's inline comments
        return done("[]")
    if cmd[1:3] == ["run", "view"]:  # the failed step's log: a test file the change does not touch
        return done("test\tstep\ttest.sh: FAILED other/test_x.py\n")
    if cmd[1:3] == ["run", "rerun"]:
        note("CI is re-run")
        return done()
    if cmd[1:3] in (["pr", "ready"], ["pr", "comment"], ["issue", "comment"], ["issue", "edit"], ["pr", "edit"]):
        return done()
    if cmd[1:3] == ["issue", "view"]:
        return done(json.dumps({"comments": [], "labels": []}))
    raise RuntimeError(f"the pretend GitHub does not know {cmd}")


def fake_job(*args, stdin=None):
    """run.job in this process: job.main, its output, and its lock let go at the end as when the process exits."""
    out, old, ok = io.StringIO(), sys.stdin, True
    sys.stdin = io.StringIO(stdin or "")
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            job.main(list(args))
    except SystemExit as e:
        ok = not e.code
    finally:
        sys.stdin = old
        for f in job._locks.values():
            f.close()
        job._locks.clear()
    said = out.getvalue().strip()
    if args[0] not in ("start", "sync"):
        note(f"`job {' '.join(a for a in args if a != ID)}` says: {said.splitlines()[-1] if said else '(nothing)'}")
    return ok, said


def fake_merge(j, gated, **_):
    """P1: the one place the factory merges."""
    W.merged = True
    note("the factory merges the pull request")
    if W.owed:
        S.found += [("P1", lost or "it was merged although the hold was in place", cause) for cause, lost in W.owed]


CI_SAYS = {"red": "CI has failed on the pull request", "billing": "GitHub never started CI (billing or quota)",
           "lost": "CI lost its runner, timed out or was cancelled",
           "flake": "CI has failed in a test file the change does not touch"}


def look_at_ci(*kinds):
    """How CI stands; the kinds after the second need odd_ci. A real failure stays with the commit; any other kind can
    be over at the next look, or back."""
    if W.ci != "red":
        kind = choose(*kinds if W.odd_ci else kinds[:2])
        if kind in CI_SAYS:
            note(CI_SAYS[kind])
        if kind != "red":
            return kind
        W.ci = "red"
    return "red"


def fake_ci(j):
    """job.wait_for_ci: None, or each of the three kinds of reason the real one gives."""
    kind = look_at_ci("green", "red", "billing", "lost")
    if kind == "billing":
        return job.CI_NOT_STARTED
    if kind == "lost":  # it was re-run once and failed again
        j["ci_rerun_sha"] = sha()
        return f"CI failed on PR #{j['pr']} for a reason outside the change. It failed again after one re-run."
    return f"CI didn't pass on PR #{j['pr']}" if kind == "red" else None


def fake_merge_gate(cmd, **_):
    (job.round_dir(job.load(ID)) / "merge-checks.md").write_text(f"GATE: PASS\nCOMMIT: {sha()}\n\n")
    return SimpleNamespace(returncode=0, stdout="", stderr="")


# ---- The agents, as choices --------------------------------------------------


def limit(j, who):
    note(f"the {who} hits a limit")
    return run.stop(j, f"LIMIT in {j['stage']}")


def fake_build(j):
    did = choose("READY", "BLOCKED", "LIMIT")
    if did == "LIMIT":
        return limit(j, "builder")
    note(f"round {j['round']}: the builder writes {did}")
    (JOB_DIR / "build.md").write_text(f"STATUS: {did}\n\n## Blocked\nthe builder is stuck\n")
    if did == "BLOCKED":
        return run.advance(j, "needs-human")
    W.head, W.ci, W.conflict = W.head + 1, "green", False
    return run.advance(j, "gate")


def fake_script(name, *args, stdin=None):
    if name != "gate":
        raise RuntimeError(f"no stand-in for the script {name}")
    did = choose("PASS", "FAIL")
    note(f"the gate says {did}")
    (JOB_DIR / f"round-{run.load(ID)['round']}" / "checks.md").write_text(f"GATE: {did}\nCOMMIT: {sha()}\n\n")
    return SimpleNamespace(returncode=int(did == "FAIL"), stdout="", stderr="")


def fake_review(j):
    if run.merge_main(j):
        return True
    did = choose("PASS", "CHANGES", "BLOCKED", "LIMIT")
    if did == "LIMIT":
        return limit(j, "reviewer")
    note(f"the reviewer says {did}")
    (JOB_DIR / f"round-{j['round']}" / "review-code.md").write_text(
        f"VERDICT: {did}\nCOMMIT: {sha()}\n\n## Evidence\n- a.py:1\n\n## Blocked\nthe reviewer is stuck\n")
    ok, why = fake_job("advance", ID, {"PASS": "approve", "CHANGES": "build", "BLOCKED": "needs-human"}[did])
    return ok or ("go to needs-human" in why and run.advance(j, "needs-human"))


# How the CLI's run can end, as the real `watch` reports it. A stall and the turn cap take the same way out as "limit".
ENDS = {"cleanly": ("ok", {"subtype": "success", "result": "done"}),
        "on a limit": ("timeout", {}),
        "with an error": ("failed", {"result": "boom"}),
        "with a passing API error": ("failed", {"result": "API Error: 529 overloaded"}),
        "on the subscription's usage limit": ("failed", {"result": "API Error: 429 the usage limit is reached"}),
        "because its model is unavailable": ("failed", {"result": "There is an issue with the selected model"})}
OK, LIMIT, ERROR, PASSING, QUOTA, NO_MODEL = ENDS
# What the approver can leave behind and how its run ends. ponytail: a later attempt in the same step has fewer: its
# other endings leave the disk as a first attempt in the next step does.
FIRST = [("APPROVE", OK), ("ESCALATE", OK), (None, LIMIT), (None, OK), (None, ERROR), (None, PASSING), (None, NO_MODEL),
         ("ESCALATE", LIMIT), ("ESCALATE", ERROR), ("ESCALATE", PASSING), ("ESCALATE", QUOTA),
         ("APPROVE", LIMIT), ("APPROVE", ERROR), ("APPROVE", PASSING)]
LATER = FIRST[:4]


def fake_watch(job_id, cmd, cwd, env, stage, **_):
    """run.watch: one run of the approver's CLI. What it wrote waits in S.out until the engine collects it."""
    if stage != "approver":
        raise RuntimeError(f"no stand-in for the agent {stage}")
    if not run.load(ID).get("held"):  # a new answer will replace the ESCALATE nobody has seen
        again = ("in the same step, after its ESCALATE" if S.escalated else "before the hand-off finished")
        W.owed = tuple((c, lost or f"the approver was asked again {again}") for c, lost in W.owed)
    S.out, end = choose(*(LATER if S.asked else FIRST))
    S.asked, S.fault = True, S.fault or end != OK
    S.verdict = S.out if end == OK else None
    note(f"the approver writes {S.out or 'nothing'} and its run ends {end}")
    how, result = ENDS[end]
    return how, {"session_id": "s", "total_cost_usd": 0.1, **result}, [], True


def fake_collect(output, folder, names, **_):
    """proc.collect: copy decision.md from the container into the job folder. An ESCALATE is owed from here, whatever
    the factory manages to do about it."""
    if not S.out:
        return []
    (Path(folder) / "decision.md").write_text(f"{S.out}\n\n## Why\n{APPROVER} {S.out}\n")
    if S.out == "ESCALATE":
        W.owed = tuple(dict.fromkeys((*W.owed, (f"{APPROVER} ESCALATE", None))))
        W.handoffs += not S.escalated
        S.escalated = True
    return names


# ---- States ------------------------------------------------------------------


def capture():
    """The job folder, with file times replaced by their order. Only the engine's history is dropped: stage_runs, new
    usage rows and the agents' instructions."""
    files = {n: v for n, v in FILES.items() if not n.startswith("../") and not n.endswith((".tmp", ".lock"))
             and not history(n)}
    files["usage.jsonl"] = (USAGE, 0)
    j = json.loads(files["job.json"][0])
    j.pop("stage_runs", None)
    files["job.json"] = (json.dumps(j, sort_keys=True).encode(), files["job.json"][1])
    rank = {at: i for i, at in enumerate(sorted({at for _, at in files.values()}))}
    return {n: (body, rank[at]) for n, (body, at) in files.items()}


def tidy(files, world):
    """Times of day replaced by their order, so the same situation at another hour is the same state."""
    j = json.loads(files["job.json"][0])
    order = {t: stamp(i + 1) for i, t in enumerate(sorted({t for t in (j["ended"], world.comment) if t}))}
    j["ended"], world.comment = order.get(j["ended"]), order.get(world.comment)
    return State({**files, "job.json": (json.dumps(j, sort_keys=True).encode(), files["job.json"][1])}, world)


LOGGED = ("retried", "budget_usd", "cost_usd", "risk", "review_commits", "reviewed_head", "watch")


def key(state):
    """Two states with one key are explored once, so only what no covered command acts on is left out: LOGGED, finished
    rounds, the words of build.md, decision.md and the feedback, which older commit a round was for, a comment older
    than the hand-off, and the causes of all hand-offs but the last. `--full-key` keeps it all, to check that
    leaving it out changes no finding."""
    if FULL_KEY:
        return hash((frozenset(state.files.items()), tuple(sorted(vars(state.world).items()))))
    w = state.world
    j = json.loads(state.files["job.json"][0])
    now, newest, kept = f"round-{j['round']}/", {}, []
    waits = j["stage"] == "needs-human"
    for name, (body, age) in state.files.items():
        kind = re.match(r"round-\d+/|feedback-|", name)[0] or name
        if kind == now or kind == "decision.md" or kind == "feedback-" and waits:  # the ages the code compares
            newest[kind] = max(age, newest.get(kind, 0))
        if name == "decision.md":
            kept.append((name, body.split(b"\n")[0]))
        elif name == "job.json":
            kept.append((name, json.dumps({f: v for f, v in j.items() if f not in LOGGED + ("gate", "reviews") * waits
                                           and not (f.endswith("_sha") and v != f"{w.head:040x}")}
                                          ).replace(f"{w.head:040x}", "HEAD")))
        elif kind == now and not waits or kind == name and name not in ("build.md", "usage.jsonl", "spec.md"):
            kept.append((name, body.replace(f"{w.head:040x}".encode(), b"HEAD")))
    ages = sorted(set(newest.values()))
    # `job retry` can answer only the last hand-off. Of the others only this counts: that they are there, and whether one
    # was lost in a way not in KNOWN. Which known way it was changes no verdict, only which repeats are printed.
    owed = [(cause, "known" if ("P1", lost) in KNOWN else str(lost)) for cause, lost in w.owed]
    owed = sorted({lost for _, lost in owed[:-1]}), [(w.acts and cause.startswith(STOP), kind_of(cause), lost)
                                                    for cause, lost in owed[-1:]]
    return hash((frozenset(kept), tuple(sorted((k, ages.index(a)) for k, a in newest.items())),
                 tuple(sorted({**vars(w), "owed": str(owed), "head": 0,
                               "comment": bool(w.comment and j["ended"] and w.comment > j["ended"])}.items()))))


STOP = "`job stop`: "  # starts the cause of a hand-off that `job retry` can answer


def kind_of(cause):
    """Findings are reported apart by who stopped the job: a CI stop in the merge is the operator's call."""
    return ("the approver's ESCALATE" if cause.startswith(APPROVER) else
            "a CI stop in the merge" if cause.removeprefix(STOP).startswith("CI ") else "another stop")


# ---- Steps -------------------------------------------------------------------


def moves(state):
    """Everything that can happen next: (name, function). None of it is refused here for being unwise."""
    w, j = state.world, json.loads(state.files["job.json"][0])
    if w.merged or j["round"] > ROUNDS or w.handoffs > HANDOFFS:
        return
    if j["stage"] != "needs-human":
        def step():
            run.DOWN.clear()  # each step can be a new run
            try:
                run.step(run.load(ID))
            except (run.Halt, run.Wait) as e:
                note(f"the run ends: {str(e).splitlines()[0]}")
        yield f"the run takes its {j['stage']} step", step
        if j["stage"] == "approve":
            yield "something calls `job advance merging` directly", lambda: fake_job("advance", ID, "merging")
        return
    yield "the run checks the waiting job's PR", lambda: fake_job("pr-feedback", ID)
    yield "the run checks the waiting job for conflicts", lambda: fake_job("merge-main", ID)
    if w.policy:
        def policy():
            W.policy -= 1
            fake_job("policy-round", ID, stdin="the policy's reason")
        yield "the PR policy asks for a round", policy
    if w.acts:
        def act(do):
            def person():
                W.acts -= 1
                do()
            return person
        yield "a person comments /factory", act(lambda: vars(W).update(comment=job.now()))
        yield "a person runs `job feedback`", act(lambda: fake_job("feedback", ID, stdin=PERSON))
        if j.get("stopped_in"):
            yield "a person approves `job retry`", act(
                lambda: fake_job("retry", ID, fake_job("retry", ID)[1].split()[-1]))


def settle(before, files, w, move):
    """What the step did to the hand-offs, from job.json before and after and the feedback files."""
    was, now = json.loads(before.files["job.json"][0]), json.loads(files["job.json"][0])
    waited, waits = was["stage"] == "needs-human", now["stage"] == "needs-human"
    owed = list(w.owed)
    if waited and not waits:
        new = [body for n, (body, _) in files.items() if n.startswith("feedback-") and n not in before.files]
        if any(PERSON.encode() in body for body in new):
            w.seen |= {"answered"} | ({"answered a held job"} if was.get("held") else set())
            owed = []
        elif "job retry" in move:
            if was["stopped_in"] == "approve":
                w.seen |= {"retried a stop in approve"}
            stops = [i for i, (cause, _) in enumerate(owed) if cause.startswith(STOP)]
            del owed[stops[-1]]  # only the stop it names
    command = {"PR": "pr-feedback", "conflicts": "merge-main", "round": "policy-round"}.get(move.split()[-1], move)
    if now.get("held"):
        owed = [(cause, None) for cause, _ in owed]
    elif was.get("held"):
        owed = [(cause, lost or f"{command} cleared the hold") for cause, lost in owed]
    elif waited and not waits:
        owed = [(cause, lost or f"{command} started a round and recorded no hold") for cause, lost in owed]
    if waits and not waited:
        why = files["decision.md"][0].decode().split("## Why", 1)[1].split("\n")[1].strip()
        if now.get("stopped_in"):
            why = STOP + why
            if not now.get("held"):  # no hand-off was finished, so an ESCALATE owed here is one the limit wrote over
                over = "`job stop` wrote a limit over the approver's ESCALATE"
                owed = [(cause, lost or over) for cause, lost in owed]
        if why != f"{APPROVER} ESCALATE":  # that one is owed since the approver wrote it
            owed.append((why, None))
            w.handoffs += 1
    w.owed = tuple(owed)
    return tidy(files, w)


def progress(before, files):
    """P2: a fault-free approve step whose approver answered leaves approve, and a held job reaches a person."""
    was, now = json.loads(before.files["job.json"][0]), json.loads(files["job.json"][0])
    if was["stage"] != "approve" or not S.verdict or S.fault:
        return
    if now["stage"] == "approve" or (was.get("held") and now["stage"] != "needs-human"):
        said = " ".join(S.notes)
        stuck = was.get("held") and S.verdict == "APPROVE" and "with 'APPROVE', not ESCALATE" in said
        S.found.append(("P2", "a held job was approved and `job advance needs-human` refused APPROVE" if stuck else
                        f"after {S.verdict} the job is in {now['stage']}", "held" if was.get("held") else "not held"))


def successors(state):
    """(steps in words, next state, violations) for every move, every choice in it and every place it can die."""
    global W
    faults = WIDE or json.loads(state.files["job.json"][0])["stage"] in FAULTY
    for name, do in moves(state):
        todo = deque([[]])
        while todo:
            script = todo.popleft()  # fewest choices first, for a short trace
            FILES.clear()
            FILES.update(state.files)
            W = state.world.copy()
            S.__dict__.update(script=script, taken=[], notes=[], kills=[], found=[], clock=1000,
                              dirty=False, faults=faults, fault=False, verdict=None, live=True,
                              asked=False, escalated=False, out=None, ci=None)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    do()
            except SystemExit as e:  # else its code would read as this script's own
                raise RuntimeError(f"factory/bin/run ended the process: {e.code}") from e
            finally:
                S.live = False
            files = capture()
            progress(state, files)
            for where, disk, world, notes in S.kills:
                world.faults -= 1
                yield [name, *notes, f"the process is killed before {where}"], settle(state, disk, world, name), []
            yield [name, *S.notes], settle(state, files, W, name), S.found
            for i in range(len(script), len(S.taken)):
                todo += [[c for c, _ in S.taken[:i]] + [other] for other in range(1, S.taken[i][1])]


def first(budget):
    """A job whose first round passed its gate and its review, with an open PR: the approver is next."""
    j = {"id": ID, "issue": 1, "title": "x", "stage": "approve", "round": 1, "round_limit": MAX_ROUNDS, "pr": 7,
         "pr_url": "u", "branch": "factory/001-x", "worktree": str(HOME / "none"), "started": stamp(0), "ended": None,
         "intake": {"risk": "medium", "surfaces": []}, "agents": {"builder": "sonnet", "reviewers": {"code": "sonnet"}},
         "reviews": {"code": "PASS"}, "gate": "PASS", "always_stop": [], "reviewed_head": f"{1:040x}"}
    text = {"job.json": json.dumps(j), "usage.jsonl": USAGE.decode(), "spec.md": "x\n", "round-1/": "",
            "round-1/checks.md": f"GATE: PASS\nCOMMIT: {1:040x}\n\n",
            "round-1/review-code.md": f"VERDICT: PASS\nCOMMIT: {1:040x}\n\n## Evidence\n- a.py:1\n"}
    return tidy({n: (t.encode(), 0) for n, t in text.items()}, World(
        head=1, ci="green", conflict=False, comment=None, merged=False, owed=(), handoffs=0, seen=frozenset(), **budget))


# P3: each of these must be seen at a merge, or the hold is only safe because nothing merges.
WITNESSES = {
    "a job never handed over is merged": lambda w: not w.handoffs,
    "a job is merged after a person answered": lambda w: "answered" in w.seen,
    "a held job is merged after a person answered": lambda w: "answered a held job" in w.seen,
    "a job stopped in approve is merged after `job retry`": lambda w: "retried a stop in approve" in w.seen,
}


def search(seconds):
    """Breadth first, so the first trace of a violation is a shortest one. Returns what it found, and True if done."""
    queue, began = deque(first(budget) for budget in BUDGETS), time.monotonic()
    depth, found, merged, runs = {key(start): 0 for start in queue}, {}, Counter(), 0
    parent = TRACES
    parent.update(dict.fromkeys(depth))
    while queue:
        if time.monotonic() - began > seconds:
            return found, merged, len(parent), max(depth.values()), runs, False
        state = queue.popleft()
        k = key(state)
        for words, nxt, bad in successors(state):
            runs += 1
            for prop, how, cause in bad:
                found.setdefault((prop, how, kind_of(cause) if prop == "P1" else cause), (k, words, cause))
            if nxt.world.merged and not nxt.world.owed:
                merged.update(w for w, is_it in WITNESSES.items() if is_it(nxt.world))
            n = key(nxt)
            if n not in parent:
                parent[n], depth[n] = (k, words), depth[k] + 1
                queue.append(nxt)
    for w in WITNESSES:
        if not merged[w]:
            found[("P3", f"never happens: {w}", "")] = (None, [], "")
    return found, merged, len(parent), max(depth.values()), runs, True


TRACES = {}


def trace(k, words):
    steps = [words] if words else []
    while k is not None and TRACES.get(k):
        k, before = TRACES[k]
        steps.insert(0, before)
    return steps


def arguments():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seconds", type=float, default=900, help="give up after this long, without a verdict (default 900)")
    p.add_argument("--rounds", type=int, default=ROUNDS)
    p.add_argument("--hand-offs", type=int, default=HANDOFFS)
    p.add_argument("--wide", action="store_true", help="also let build, gate and review steps fail (slower)")
    p.add_argument("--together", action="store_true", help="one search with every budget at its highest (much slower)")
    p.add_argument("--full-key", action="store_true", help="merge no states that differ in any file (much slower)")
    return p.parse_args()


def main(args):
    global FULL_KEY, ROUNDS, HANDOFFS, WIDE, BUDGETS
    BUDGETS = TOGETHER if args.together else BUDGETS
    seconds, ROUNDS, HANDOFFS, FULL_KEY, WIDE = args.seconds, args.rounds, args.hand_offs, args.full_key, args.wide
    prepare()
    gc.freeze()
    gc.set_threshold(200_000, 20, 1000)  # the states are all kept: do not walk them again and again
    began = time.monotonic()
    found, merged, states, deepest, runs, done = search(seconds)
    print(f"{states} states, {runs} steps tried, depth {deepest}, {time.monotonic() - began:.0f} s; "
          f"{'search finished' if done else 'SEARCH CUT SHORT: this is not a pass'}")
    print(f"bounds: 1 job, {ROUNDS} rounds, {HANDOFFS} hand-offs, "
          + " or ".join("(" + ", ".join(f"{n} {what}" for what, n in b.items()) + ")" for b in BUDGETS)
          + f"; faults in {'every step' if WIDE else ', '.join(FAULTY)}")
    new = 0
    for (prop, how, tag), (k, words, cause) in found.items():
        known = KNOWN.get((prop, how))
        new += not known
        print(f"\n{'KNOWN ' + known if known else 'NEW VIOLATION'} | {prop}: {how}"
              + (f" [{tag}]" if tag else "") + (f"\n  hand-off nobody answered: {cause}" if prop == "P1" else ""))
        for i, step in enumerate(trace(k, words), 1):
            print(f"  {i}. {step[0]}" + "".join(f"\n       {s}" for s in step[1:]))
    gone = {name for sign, name in KNOWN.items() if sign not in {(prop, how) for prop, how, _ in found}}
    if done and gone:
        print(f"\nnot seen any more, so delete from KNOWN once the fix is in: {'; '.join(sorted(gone))}")
    if new:
        print(f"\n{new} new violation(s)")
        return 1
    if not done:
        return 2
    print("\nonly the known findings" if found else "\nclean: exhaustively checked within these bounds")
    return 3 if found else 0


if __name__ == "__main__":
    proc.setup()
    args, HOME = arguments(), Path(tempfile.mkdtemp(prefix="verify-hold-"))
    try:
        code = main(args)
    except (Exception, SystemExit):  # SystemExit: the engine refused to load; its code must not read as a verdict
        traceback.print_exc()
        print("HARNESS ERROR: no verdict. A stand-in in this script no longer fits the code; see SKILL.md.")
        code = 2
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
    sys.exit(code)
