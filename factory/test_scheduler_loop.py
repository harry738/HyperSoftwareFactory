"""The scheduler's loop (RM-014, RM-049, RM-051): what it starts, what it refuses and what it does with a worker that
ended.

Run from anywhere: python factory/test_scheduler_loop.py
No network, token, gh or claude: factory/bin/run and factory/bin/job are stand-ins that do what a test's plan says.
"""

import json
import os
import shlex
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from test_scheduler import MIDNIGHT, ROOM, T, at, events, held, home, put, refused, scheduler

import claim
import proc

RUN = '''"""A stand-in for factory/bin/run: run --worker <job> | run --preamble | run --room [<job>]"""
import json, os, sys, time
from pathlib import Path
home, project, mode = Path(os.environ["FACTORY_HOME"]), os.environ["FACTORY_PROJECT"], sys.argv[1]
plan = json.loads((home / "plan.json").read_text())[project]
with (home / f"calls-{project}").open("a") as f:
    f.write(" ".join(["run", *sys.argv[1:]]) + "\\n")
with (home / f"policy-{project}").open("a") as f:
    print(os.environ.get("FACTORY_POLICY"), file=f)
if mode == "--room":
    print(json.dumps(plan["room"]))
elif mode == "--preamble":
    (home / f"pid-{project}").write_text(str(os.getpid()))
    time.sleep(plan.get("hang", 0))
    print("the preamble's last line")
    sys.exit(plan.get("preamble", 0))
else:
    job, owner, state = sys.argv[2], os.environ["FACTORY_WORKER_OWNER"], home / "work" / ".scheduler"
    names = ("FACTORY_WORKER_OWNER", "FACTORY_LEASE_SECONDS", "FACTORY_POLICY")
    (home / f"env-{project}").write_text(json.dumps([sys.stdin.read(), *(os.environ.get(n) for n in names)]))
    print("the worker of", job, flush=True)
    did, told, until = plan.get("work", "wait"), home / f"finish-{project}", time.time() + 120
    while did == "wait" and time.time() < until:
        time.sleep(0.05)
        if (state / "drain" / owner).exists():
            did = [6, "drained", None]
        elif told.exists():
            did = json.loads(told.read_text())
    if did in ("die", "wait"):
        sys.exit(9)  # no result file
    if plan.get("moves"):
        path = home / "work" / project / "jobs" / job / "job.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "stage": plan["moves"]}))
    code, kind, until = did
    row = {"owner": owner, "job": job, "code": code, "kind": kind, "until": until, "why": f"exit {code}", "at": "now"}
    part = state / "results" / f"{owner}.part"
    part.write_text(json.dumps(row))
    os.replace(part, state / "results" / f"{owner}.json")
    sys.exit(code)
'''

JOB = '''"""A stand-in for factory/bin/job: job queue --read | create <issue> | stop <job> | advance <job> <stage>
Its writes are fenced by FACTORY_WORKER_OWNER."""
import json, os, sys
from pathlib import Path
home, project, (command, *args) = Path(os.environ["FACTORY_HOME"]), os.environ["FACTORY_PROJECT"], sys.argv[1:]
plan, jobs = json.loads((home / "plan.json").read_text())[project], home / "work" / project / "jobs"
with (home / f"calls-{project}").open("a") as f:
    f.write(" ".join(["job", *sys.argv[1:]]) + "\\n")
with (home / f"policy-{project}").open("a") as f:
    print(os.environ.get("FACTORY_POLICY"), file=f)
if command in plan.get("fails", []):
    sys.exit(f"job: {command} failed")
if command == "queue":
    if "rows" in plan:
        sys.stdout.buffer.write(plan["rows"].encode())
        sys.exit()
    made = {j["issue"]: j for j in (json.loads(p.read_text()) for p in jobs.glob("*/job.json"))}
    for n in plan["issues"]:
        row = ("new", n, "-", "-")
        if j := made.get(n):
            waits = j["stage"] == "needs-human" or j["stage"] == "needs-info" and not plan.get("replied")
            row = ("wait" if waits else "resume", n, j["id"], j["stage"])
        print(*row, "a title", sep="\\t")
    sys.exit()
name = f"{int(args[0]):03d}-page" if command == "create" else args[0]
path = jobs / name / "job.json"
if command == "create":
    if "creating" in plan:
        (home / plan["creating"]).touch()
    path.parent.mkdir(parents=True)
    job = {"id": name, "issue": int(args[0]), "stage": "build"}
else:
    job = {**json.loads(path.read_text()), "by": os.environ["FACTORY_WORKER_OWNER"]}
    job.update({"stage": "needs-human", "why": sys.stdin.read()} if command == "stop" else {"stage": args[1]})
path.write_text(json.dumps(job))
print("making it")
print(name)
'''

PROC = '''"""A stand-in for factory/bin/proc.py: proc.py launch count <job> <json cmd>"""
import json, os, sys
from pathlib import Path
home, project = Path(os.environ["FACTORY_HOME"]), os.environ["FACTORY_PROJECT"]
plan = json.loads((home / "plan.json").read_text())[project]
with (home / f"calls-{project}").open("a") as f:
    f.write(" ".join(["proc.py", *sys.argv[1:]]) + "\\n")
print(plan.get("count", "0"))
sys.exit(2 if "count" in plan.get("fails", []) else 0)
'''

ON = {"enabled": True, "max_jobs": 2, "host_cpus": 24, "host_memory_mb": 49152}  # room for three jobs of 8 and 16384


def central(top, **settings):
    put(top, "config.json", {"runner": "docker", "scheduler": {**ON, **settings}})


@contextmanager
def factory(settings=None, **plans):
    """The loop of a factory home whose projects have these plans, on an engine that is the two stand-ins."""
    top, folder = home()
    central(top, **(settings or {}))
    for project, plan in plans.items():
        conf = top / "projects" / project
        conf.mkdir(exist_ok=True)
        put(conf, "config.json", plan.pop("config", {}))
    put(top, "plan.json", {project: {"issues": [], "room": ROOM, **plan} for project, plan in plans.items()})
    engine = top / "bin"
    engine.mkdir()
    put(engine, "run", RUN)
    put(engine, "job", JOB)
    put(engine, "proc.py", PROC)
    put(engine, "launcher", '"""A stand-in that enforces containers_per_job and answers `count`."""')
    real = scheduler.BIN, scheduler.PYTHON
    scheduler.BIN, scheduler.PYTHON = engine, [*scheduler.PYTHON, "-S"]  # -S: the stand-ins start faster without site
    loop = scheduler.Loop(top, folder)
    try:
        yield loop
    finally:
        scheduler.BIN, scheduler.PYTHON = real
        for child in loop.children.values():
            child.kill()
            child.wait()
        for lock in loop.locks.values():
            lock.close()


def replan(loop, project, **plan):
    plans = json.loads((loop.home / "plan.json").read_text())
    plans[project].update(plan)
    put(loop.home, "plan.json", plans)


def make_job(loop, project, n, stage="build"):
    """A job that has begun, as (its jobs folder, its id)."""
    jobs, job = loop.home / "work" / project / "jobs", f"{n:03d}-page"
    (jobs / job).mkdir(parents=True)
    put(jobs / job, "job.json", {"id": job, "issue": n, "stage": stage})
    return jobs, job


def job_json(loop, project, job="001-page"):
    return json.loads((loop.home / "work" / project / "jobs" / job / "job.json").read_text())


def running(loop):
    return sorted((w["project"], w["job"]) for w in scheduler.read(loop.folder, "workers.json").values())


def ended(loop):
    """Wait until every worker's process has ended. Nothing is reaped."""
    for child in loop.children.values():
        child.wait(90)


def finish(loop, project, code, kind, until=None):
    """Tell a waiting worker how to end, and wait until it has."""
    put(loop.home, f"finish-{project}", [code, kind, until])
    for owner, w in scheduler.read(loop.folder, "workers.json").items():
        if w["project"] == project:
            loop.children[owner].wait(90)
    (loop.home / f"finish-{project}").unlink()


def rows(loop, *types):
    return [r for r in events(loop.folder) if r["type"] in types]


def calls(loop, project):
    path = loop.home / f"calls-{project}"
    return path.read_text().splitlines() if path.exists() else []


def claims(loop, project):
    """job -> owner of a project's claims."""
    folder = loop.home / "work" / project / "jobs" / "claims"
    return {p.stem: json.loads(p.read_text())["owner"] for p in folder.glob("*.json")}


# ---- Slice 5b: dispatch and reap ----


def test_two_projects_two_workers_and_a_held_third():
    with factory(demo={"issues": [1]}, other={"issues": [2]}, third={"issues": [3]}) as loop:
        loop.tick()
        assert running(loop) == [("demo", "001-page"), ("other", "002-page")]
        assert all(child.poll() is None for child in loop.children.values()), "two at once"
        loop.tick()  # the same reason again is not a second row
        assert [(r["project"], r["job"], r["why"]) for r in rows(loop, "refuse")] == [
            ("third", "#3", "max_jobs 2 reached")]
        assert not any(c.startswith("job create") for c in calls(loop, "third"))
        central(loop.home, max_jobs=3, host_memory_mb=49151)  # read again at every tick
        loop.tick()
        assert len(running(loop)) == 2 and "host_memory_mb 49151" in rows(loop, "refuse")[-1]["why"]
        status = json.loads((loop.folder / "status.json").read_text())
        assert status["max_jobs"] == 3 and len(status["running"]) == 2, status
        assert status["capacity"] == {"cpus_used": 16, "cpus": 24, "memory_mb_used": 32768, "memory_mb": 49151}
        assert list(status["waiting"]) == ["third/#3"], status
        finish(loop, "demo", 0, "done")
        loop.tick()
        assert running(loop) == [("other", "002-page"), ("third", "003-page")]
        done = rows(loop, "exit")
        assert [(r["project"], r["job"], r["code"], r["kind"]) for r in done] == [("demo", "001-page", 0, "done")]
        assert claims(loop, "demo") == {} and list(claims(loop, "third")) == ["003-page"]
        assert [r["project"] for r in rows(loop, "dispatch")] == ["demo", "other", "third"]


def test_one_worker_per_project_whatever_concurrency_says():
    with factory(demo={"issues": [1, 2], "config": {"concurrency": 2}}) as loop:
        for _ in range(2):
            loop.tick()
            assert running(loop) == [("demo", "001-page")]


def test_a_failing_job_backs_off_then_goes_to_a_person():
    with factory(demo={"issues": [1], "work": [1, "failed", None]}) as loop:
        started = []
        for after in (0, 299, 300, 899, 900, 2099, 2100, 4499, 4500):
            with at(T + after):
                loop.tick()
                if loop.children:
                    started.append(after)
                    ended(loop)
                    loop.reap()
        assert started == [0, 300, 900, 2100, 4500]  # at most 4 in any hour
        assert scheduler.read(loop.folder, "backoff.json")["demo/001-page"]["failures"] == 5
        with at(T + 4501):
            loop.tick()
            job = job_json(loop, "demo")
            assert job["stage"] == "needs-human" and job["why"] == "the job failed 5 dispatches in build", job
            assert job["by"].startswith("sched-") and claims(loop, "demo") == {}
            assert [(r["project"], r["job"], r["why"]) for r in rows(loop, "fail-limit")] == [
                ("demo", "001-page", job["why"])]
            loop.tick()
            assert not loop.children and scheduler.read(loop.folder, "backoff.json") == {}
            put(loop.home / "work/demo/jobs/001-page", "job.json", {**job, "stage": "build"})  # the operator retries it
            loop.tick()
            assert running(loop) == [("demo", "001-page")]
            ended(loop)


def test_a_new_stage_starts_a_new_count():
    with factory(demo={"issues": [1], "work": [1, "failed", None]}) as loop:
        for after, stage in ((0, "build"), (300, "build"), (301, "gate"), (601, "gate")):
            with at(T + after):
                if stage == "gate":
                    job = {"id": "001-page", "issue": 1, "stage": stage}
                    put(loop.home / "work/demo/jobs/001-page", "job.json", job)
                loop.tick()
                assert loop.children, after
                ended(loop)
                loop.reap()
        entry = scheduler.read(loop.folder, "backoff.json")["demo/001-page"]
        assert (entry["stage"], entry["failures"], entry["next_at"]) == ("gate", 2, T + 601 + 600), entry


def test_a_hung_preamble_pauses_only_its_project():
    real = dict(scheduler.TIMEOUTS)
    with factory(demo={"issues": [1], "hang": 100}, other={"issues": [2]}) as loop:
        scheduler.TIMEOUTS["run --preamble"] = 5
        try:
            with at(T):
                began = time.monotonic()
                loop.tick()
                assert time.monotonic() - began < 60
                assert running(loop) == [("other", "002-page")]
                assert held(loop.folder, "demo") == ("command", T + 600) and held(loop.folder, "other") is None
        finally:
            scheduler.TIMEOUTS.update(real)
        hung, = rows(loop, "timeout")
        assert hung["project"] == "demo" and "run --preamble did not end within 5 seconds" in hung["why"], hung
        pid = (loop.home / "pid-demo").read_text()
        assert claim._gone(f"run-{pid}-0"), "the hung process still runs"
        assert calls(loop, "demo") == ["run --preamble"]
        with at(T + 599):
            loop.tick()
        assert calls(loop, "demo") == ["run --preamble"]


def test_a_failed_preamble_pauses_what_its_exit_says():
    for code, kind, everyone in ((20, "command", False), (21, "command", False), (1, "command", False),
                                 (4, "quota", True), (11, "isolation", True)):
        with factory(demo={"issues": [1], "preamble": code}, other={"issues": [2]}) as loop, at(T):
            loop.tick()
            assert held(loop.folder, "demo")[0] == kind, code
            why = scheduler.paused(loop.folder, "demo")["why"]
            assert "the preamble's last line" in why and (code != 20 or "the checkout failed" in why), why
            assert (held(loop.folder, "other") is not None) == everyone == (running(loop) == []), code


def test_the_preamble_runs_every_five_minutes_and_not_beside_a_worker():
    with factory(demo={"issues": []}) as loop:
        for after, times in ((0, 1), (299, 1), (300, 2)):
            with at(T + after):
                loop.tick()
            assert calls(loop, "demo").count("run --preamble") == times, after
        replan(loop, "demo", issues=[1])
        with at(T + 301):
            loop.tick()
        with at(T + 900):
            loop.tick()
        assert running(loop) and calls(loop, "demo").count("run --preamble") == 2


def test_what_a_worker_gets():
    with factory({"lease_seconds": 200}, demo={"issues": [1], "work": [6, "drained", None]}) as loop:
        lock = loop.home / "work" / "demo" / "run.lock"
        before = time.time()
        loop.tick()
        (owner, worker), = scheduler.read(loop.folder, "workers.json").items()
        assert worker["pid"] == loop.children[owner].pid and worker["footprint"] == {"cpus": 8, "memory_mb": 16384}
        row = json.loads((loop.home / "work/demo/jobs/claims/001-page.json").read_text())
        assert row["owner"] == owner and before + 200 <= row["expires_at"] <= time.time() + 200, row
        with lock.open("w") as other:
            assert not proc.try_lock(other), "`factory run` could start beside the worker"
        ended(loop)
        stdin, *env = json.loads((loop.home / "env-demo").read_text())
        assert stdin == "" and env == [owner, "200", rows(loop, "dispatch")[0]["policy"]], env
        assert (loop.folder / "logs" / f"{owner}.log").read_text().strip() == "the worker of 001-page"
        assert calls(loop, "demo") == ["run --preamble", "job queue --read", "run --room", "job create 1",
                                       "run --worker 001-page"]
        loop.reap()
        loop.unlock()
        with lock.open("w") as other:
            assert proc.try_lock(other), "the run lock was kept"
        assert running(loop) == [] and claims(loop, "demo") == {} and not list((loop.folder / "results").iterdir())


class Ended:
    """A child whose process has ended."""
    pid = 1

    def poll(self):
        return 0

    kill = wait = lambda *_: None


def after_result(loop, result, stage="build"):
    """Reap a demo worker that left this result (None for none), as (its owner, its exit row)."""
    owner = f"sched-1-aaaaaaaa-{len(rows(loop, 'exit')) + 1}"
    jobs = loop.home / "work" / "demo" / "jobs"
    if not (jobs / "001-page").exists():
        make_job(loop, "demo", 1)
    put(jobs / "001-page", "job.json", {"id": "001-page", "issue": 1, "stage": stage})
    (jobs / "claims" / "001-page.json").unlink(missing_ok=True)
    assert claim.claim(jobs, "001-page", owner, 300)[0]
    loop.children[owner] = Ended()
    with scheduler.changed(loop.folder, "workers.json") as workers:
        workers[owner] = {"project": "demo", "job": "001-page", "pid": 1, "started": T,
                          "footprint": {"cpus": 8, "memory_mb": 16384}}
    if isinstance(result, dict):
        result = {"owner": owner, "job": "001-page", "why": "it says why", "until": None, "at": "now", **result}
    if result is not None:
        put(loop.folder / "results", f"{owner}.json", result)
    loop.reap()
    assert running(loop) == [] and not list((loop.folder / "results").iterdir()) and not loop.children
    return owner, rows(loop, "exit")[-1]


def test_what_each_exit_code_does():
    fail = {"stage": "build", "failures": 1, "next_at": T + 300}
    wait = {"stage": "build", "failures": 0, "next_at": T + 600}
    for code, kind, releases, demo, other, backoff in (
            (0, "done", True, None, None, None), (1, "failed", True, None, None, fail),
            (3, "daily", True, ("daily", MIDNIGHT), None, None), (4, "quota", True, *[("quota", T + 99)] * 2, None),
            (5, "lost", False, None, None, None), (6, "drained", True, None, None, None),
            (8, "ci", True, ("ci", T + 600), None, None), (9, "daily-held", True, ("daily-held", MIDNIGHT), None, None),
            (10, "wait", True, None, None, wait), (11, "isolation", True, *[("isolation", None)] * 2, None)):
        with factory(demo={}, other={}) as loop, at(T):
            owner, row = after_result(loop, {"code": code, "kind": kind, "until": T + 99 if code == 4 else None})
            assert (row["project"], row["job"], row["owner"], row["code"], row["kind"], row["stage"], row["why"]) == (
                "demo", "001-page", owner, code, kind, "build", "it says why"), row
            assert claims(loop, "demo") == ({} if releases else {"001-page": owner}), code
            assert (held(loop.folder, "demo"), held(loop.folder, "other")) == (demo, other), code
            entry = scheduler.read(loop.folder, "backoff.json").get("demo/001-page")
            assert (entry and {k: entry[k] for k in fail}) == backoff, (code, entry)


def test_a_job_that_got_on_loses_its_backoff():
    with factory(demo={}) as loop, at(T):
        after_result(loop, {"code": 1, "kind": "failed"})
        after_result(loop, {"code": 6, "kind": "drained"})
        after_result(loop, {"code": 10, "kind": "wait"})
        entry = scheduler.read(loop.folder, "backoff.json")["demo/001-page"]
        assert entry["failures"] == 1 and entry["next_at"] == T + 600, entry  # neither a failure nor a fresh start
        after_result(loop, {"code": 0, "kind": "done"})
        assert scheduler.read(loop.folder, "backoff.json") == {}


def test_a_result_that_cannot_be_trusted_is_a_crash():
    good = {"code": 0, "kind": "done"}
    with factory(demo={}, other={}) as loop, at(T):
        for bad in (None, "{", "[]", "null", {**good, "owner": "sched-2-bbbbbbbb-1"}, {**good, "job": "002-page"},
                    {**good, "code": 2}, {**good, "code": "0"}, {**good, "code": True, "kind": "failed"},
                    {**good, "code": [1]}, {**good, "kind": "failed"}, {**good, "until": "soon"},
                    {**good, "until": True}, "[" * 200_000, {"code": 11, "kind": "done"}):
            owner, row = after_result(loop, bad)
            assert (row["code"], row["kind"]) == (7, "crash"), (str(bad)[:80], row)
            assert claims(loop, "demo") == {"001-page": owner}, "a crash leaves its claim to expire"
        assert held(loop.folder, "demo") is None


def test_a_worker_that_wrote_its_result_and_still_runs_keeps_its_slot():
    with factory(demo={"issues": [1]}) as loop:
        loop.tick()
        owner, = loop.children
        put(loop.folder / "results", f"{owner}.json", {"owner": owner, "job": "001-page", "code": 0, "kind": "done",
                                                       "until": None, "why": "", "at": "now"})
        loop.tick()
        assert running(loop) == [("demo", "001-page")] and rows(loop, "exit") == []


def test_a_queue_that_cannot_be_read_pauses_the_project():
    good = "resume\t1\t001-page\tbuild\tround 1\n"
    bad = ("resume\t1\t../../x\tbuild\tt\n", "resume\tone\t001-page\tbuild\tt\n", "eat\t1\t001-page\tbuild\tt\n",
           "new\t-1\t-\t-\tt\n", "new\t1 2\t-\t-\tt\n", "new\t\u0661\t-\t-\tt\n", "resume\t1\n", "Traceback\n",
           good + "resume\t2\t-\tbuild\tt\n", "resume\t1\t001-page\t\x1b[2J\tt\n")
    with factory(demo={"rows": bad[0]}) as loop:
        make_job(loop, "demo", 1)
        with at(T):
            loop.tick()
            assert held(loop.folder, "demo") == ("command", T + 600) and running(loop) == []
            assert calls(loop, "demo") == ["run --preamble", "job queue --read"]
        for n, text in enumerate(bad, 1):
            replan(loop, "demo", rows=text)
            with at(T + n * 1000):
                assert "a row that is not valid" in refused(loop.queue, "demo"), text
                assert held(loop.folder, "demo") == ("command", T + n * 1000 + 600), text
        replan(loop, "demo", rows=good)
        assert loop.queue("demo") == [["resume", "1", "001-page", "build"]]
    with factory(demo={"fails": ["queue"]}) as loop, at(T):
        loop.tick()
        assert "job: queue failed" in scheduler.paused(loop.folder, "demo")["why"]
    # The title is anyone's text: it is never read, whatever is in it.
    for title in ("a\ttab", "a\x85b\u2028c\x0bd\x1ce", "", "resume\t1\t../x"):
        with factory(demo={"rows": f"new\t1\t-\t-\t{title}\r\nwait\t2\t002-x\tneeds-human\tt\n"}) as loop:
            loop.tick()
            assert running(loop) == [("demo", "001-page")], ascii(title)


def test_a_job_that_cannot_be_created_waits_and_the_next_one_starts():
    with factory(demo={"issues": [1], "fails": ["create"]}) as loop:
        with at(T):
            loop.tick()
            assert running(loop) == [] and held(loop.folder, "demo") is None
            assert [(r["job"], r["why"]) for r in rows(loop, "refuse")] == [("#1", "job create: job: create failed")]
        replan(loop, "demo", fails=[], issues=[1, 2])
        with at(T + 599):
            loop.tick()
            assert running(loop) == [("demo", "002-page")]
        assert calls(loop, "demo").count("job create 1") == 1
        finish(loop, "demo", 0, "done")
        replan(loop, "demo", issues=[1])
        with at(T + 600):
            loop.tick()
            assert running(loop) == [("demo", "001-page")]


def test_no_new_job_past_the_open_pr_limit():
    def gh(code):
        os.environ["FACTORY_GH"] = shlex.join([Path(sys.executable).as_posix(), "-c", code])
    real = os.environ.get("FACTORY_GH")
    try:
        for code, starts in (("raise SystemExit(1)", False), ("print('[]')", True),
                             ("print('[{\"headRefName\": \"factory/009-x\", \"isCrossRepository\": false}]')", False)):
            gh(code)
            with factory(demo={"issues": [1], "config": {"pr": {"max_open": 1}}}) as loop:
                (loop.home / "work/demo/repo").mkdir(parents=True)
                jobs, job = make_job(loop, "demo", 9, "needs-human")
                put(jobs / job, "job.json", {"id": job, "issue": 9, "stage": "needs-human", "branch": "factory/009-x"})
                loop.tick()
                assert running(loop) == ([("demo", "001-page")] if starts else []), code
                assert ("job create 1" in calls(loop, "demo")) == starts, code
                if not starts:
                    assert "pr.max_open is 1" in rows(loop, "refuse")[0]["why"], rows(loop, "refuse")
                replan(loop, "demo", issues=[2])
                make_job(loop, "demo", 2)
                loop.tick()  # a job that has begun carries on
                assert len(running(loop)) == 1
    finally:
        os.environ.pop("FACTORY_GH")
        if real is not None:
            os.environ["FACTORY_GH"] = real


def test_settings_that_turn_bad_or_off_stop_dispatch_and_not_the_reaping():
    with factory(demo={"issues": [1]}, other={"issues": []}) as loop:
        loop.tick()
        replan(loop, "other", issues=[2])
        for text, said in (({"scheduler": {"max_jobs": 11}}, "scheduler.max_jobs"), ("{", "not valid JSON"),
                           ({"scheduler": {**ON, "max_jobs": 1, "enabled": False}}, "scheduler.enabled")):
            put(loop.home, "config.json", text)
            for _ in range(2):
                loop.tick()
            assert running(loop) == [("demo", "001-page")]
            row = rows(loop, "pause")[-1]
            assert row["project"] is None and row["kind"] == "settings" and said in row["why"], row
        assert len(rows(loop, "pause")) == 3, "one row a reason"
        finish(loop, "demo", 0, "done")
        loop.tick()
        assert running(loop) == [] and len(rows(loop, "exit")) == 1
        central(loop.home)
        loop.tick()
        assert ("other", "002-page") in running(loop) and rows(loop, "resume")[-1]["kind"] == "settings"


def test_fewer_jobs_than_run_stops_no_worker():
    with factory(demo={"issues": [1]}, other={"issues": [2]}, third={"issues": [3]}) as loop:
        loop.tick()
        central(loop.home, max_jobs=1)
        loop.tick()
        assert len(running(loop)) == 2 and all(child.poll() is None for child in loop.children.values())
        finish(loop, "demo", 0, "done")
        loop.tick()
        assert running(loop) == [("other", "002-page")]


def test_a_project_a_factory_run_works_on_is_left_alone():
    with factory(demo={"issues": [1]}) as loop:
        (loop.home / "work" / "demo").mkdir(parents=True)
        with (loop.home / "work" / "demo" / "run.lock").open("w") as lock:
            assert proc.try_lock(lock)
            loop.tick()
            assert calls(loop, "demo") == [] and "factory run" in rows(loop, "refuse")[0]["why"]
        loop.tick()
        assert running(loop) == [("demo", "001-page")]


def test_a_claim_another_holds_is_respected():
    with factory(demo={"issues": [1, 2]}) as loop:
        jobs, job = make_job(loop, "demo", 1)
        claim.claim(jobs, job, "run-1-ab", 300)
        make_job(loop, "demo", 2)
        put(jobs / "claims", "002-page.json", "{")  # unreadable: held for good
        loop.tick()
        assert running(loop) == []
        assert [(r["job"], r["why"]) for r in rows(loop, "refuse")] == [
            ("001-page", "held by run-1-ab"), ("002-page", "held by an unreadable claim file")]


def test_a_worker_that_does_not_start_leaves_nothing_behind():
    with factory(demo={"issues": [1]}) as loop:
        (loop.folder / "logs").rmdir()
        (loop.folder / "logs").touch()
        loop.tick()
        assert running(loop) == [] and claims(loop, "demo") == {} and rows(loop, "dispatch") == []
        assert "logs" in rows(loop, "refuse")[0]["why"]
        (loop.folder / "logs").unlink()
        (loop.folder / "logs").mkdir()
        loop.tick()
        assert running(loop) == [("demo", "001-page")]


def test_a_job_whose_author_replied_goes_back_to_intake_first():
    with factory(demo={"issues": [1], "replied": True, "fails": ["advance"]}) as loop:
        make_job(loop, "demo", 1, "needs-info")
        with at(T):
            loop.tick()
            assert running(loop) == [] and claims(loop, "demo") == {}
            assert "job: advance failed" in rows(loop, "refuse")[0]["why"]
        replan(loop, "demo", fails=[])
        with at(T + 599):
            loop.tick()
            assert calls(loop, "demo").count("job advance 001-page intake") == 1, "not again within ten minutes"
        with at(T + 600):
            loop.tick()
        job, (owner,) = job_json(loop, "demo"), loop.children
        assert (job["stage"], job["by"]) == ("intake", owner)  # the owner fences the write
        assert running(loop) == [("demo", "001-page")]


def test_projects_take_turns():
    plan = {"work": [0, "done", None], "moves": "needs-human"}
    with factory({"max_jobs": 1}, demo={"issues": [1, 2], **plan}, other={"issues": [3, 4], **plan},
                 third={"issues": [5], **plan}) as loop:
        for _ in range(5):
            loop.tick()
            ended(loop)
        assert [r["job"][:3] for r in rows(loop, "dispatch")] == ["001", "003", "005", "002", "004"]


def test_a_pause_for_held_room_ends_when_the_room_is_back():
    with factory(demo={"issues": [1], "room": {**ROOM, "held_by_reservations": True}}) as loop, at(T):
        loop.tick()
        assert held(loop.folder, "demo") == ("daily-held", MIDNIGHT) and running(loop) == []
        before = len(calls(loop, "demo"))
        loop.tick()
        assert calls(loop, "demo")[before:] == ["run --room"]  # asked again at each tick, and nothing else
        replan(loop, "demo", room=ROOM)
        loop.tick()
        assert held(loop.folder, "demo") is None and running(loop) == [("demo", "001-page")]


def test_a_job_without_budget_does_not_hold_the_next_one():
    with factory(demo={"issues": [1, 2], "room": {**ROOM, "job_usd": 0}}) as loop:
        make_job(loop, "demo", 1)
        loop.tick()  # it has begun, so its own budget counts; the new one has spent nothing
        assert running(loop) == [("demo", "002-page")]
        assert [(r["job"], r["why"]) for r in rows(loop, "refuse")] == [("001-page", "the job's budget is spent")]
        assert "run --room 001-page" in calls(loop, "demo")
    for room in ({**ROOM, "daily_spent": True}, {**ROOM, "over_quota": True}):
        with factory(demo={"issues": [1, 2], "room": room}) as loop:
            loop.tick()
            assert running(loop) == [] and held(loop.folder, "demo") and rows(loop, "refuse") == []
            assert [c for c in calls(loop, "demo") if "--room" in c] == ["run --room"], "asked again in a pause"


def test_state_that_turns_unreadable_stops_dispatch():
    for name in ("pauses.json", "backoff.json", "workers.json"):
        with factory(demo={"issues": [1]}, other={"issues": []}) as loop:
            loop.tick()
            finish(loop, "demo", 1, "failed")
            replan(loop, "other", issues=[2])
            good = (loop.folder / name).read_text() if (loop.folder / name).exists() else "{}"
            put(loop.folder, name, "{")
            for _ in range(2):
                assert name in refused(loop.tick)
            assert not any("--worker" in c for c in calls(loop, "other")), name
            put(loop.folder, name, good)
            loop.tick()
            assert running(loop) == [("other", "002-page")] and len(rows(loop, "exit")) == 1, name


def test_each_project_has_its_own_policy_id():
    with factory(demo={"issues": [1]}, other={"issues": [2], "config": {"concurrency": 1}}) as loop:
        loop.tick()
        ids = {r["project"]: r["policy"] for r in rows(loop, "dispatch")}
        assert ids["demo"] != ids["other"]
        for project, policy in ids.items():
            wait_for((loop.home / f"env-{project}").exists)
            assert set((loop.home / f"policy-{project}").read_text().splitlines()) == {policy}, project


def test_the_fault_of_one_project_is_its_own():
    with factory(demo={"issues": [1], "config": {"pr": 5}}, other={"issues": [2]}) as loop:
        loop.tick()
        assert running(loop) == [("other", "002-page")]
        why, = [r["why"] for r in rows(loop, "refuse")]
        assert why.startswith("AttributeError"), why  # one nobody foresaw: named, and nothing of its project starts


def test_the_loop_needs_the_modes_it_calls():
    docker, local = {"runner": "docker"}, {}
    with factory(demo={}) as loop:
        assert scheduler.missing(docker) == scheduler.missing(local) == []
        put(scheduler.BIN, "launcher", '"""A launcher."""\ncontainers_per_job = 4')
        assert scheduler.missing(docker) == ["launcher: containers_per_job", "launcher: `count`"]
        assert scheduler.missing(local) == []
        put(scheduler.BIN, "run", '"""run [<issue>]"""')
        put(scheduler.BIN, "job", '"""job queue [<issue>]"""')
        assert scheduler.missing(local) == ["run: --worker", "run: --preamble", "run: --room", "job: queue --read",
                                            "job: FACTORY_WORKER_OWNER"]
        loop.tick()  # the engine was changed while it ran
        assert "run: --worker" in rows(loop, "pause")[-1]["why"]
        (loop.folder / "status.json").unlink()
        assert "run: --worker" in refused(scheduler.serve, loop.home)
        assert not (loop.folder / "status.json").exists() and calls(loop, "demo") == []


# ---- Slice 7a: crashes ----


def expire(loop, project, job="001-page", owner=None):
    """Let the claim of a job run out, as it does when nothing renews it."""
    path = loop.home / "work" / project / "jobs" / "claims" / f"{job}.json"
    row = json.loads(path.read_text())
    path.write_text(json.dumps({**row, "expires_at": time.time() - 1, "owner": owner or row["owner"]}))


def kill(loop):
    for child in loop.children.values():
        child.kill()
        child.wait()


def test_a_killed_worker_is_recovered():
    with factory(demo={"issues": [1], "count": "2"}) as loop:
        loop.tick()
        put(loop.home / "work/demo/jobs/001-page", "job.json", {"id": "001-page", "issue": 1, "stage": "gate"})
        first, = loop.children
        kill(loop)
        loop.tick()
        row, = rows(loop, "exit")
        assert (row["code"], row["kind"], row["stage"], row["owner"]) == (7, "crash", "gate", first), row
        assert claims(loop, "demo") == {"001-page": first} and running(loop) == []
        assert rows(loop, "refuse")[-1]["why"] == f"held by {first}", "it waits for the claim to expire"
        asked = "proc.py launch count 001-page []"
        assert asked not in calls(loop, "demo")
        expire(loop, "demo")
        loop.tick()
        assert running(loop) == [] and claims(loop, "demo") == {"001-page": first}
        assert "containers" in rows(loop, "refuse")[-1]["why"]
        for count in ("", "none", "0\n0", "-0", "00"):  # whatever is not the one word 0 is no proof
            replan(loop, "demo", count=count)
            assert "containers" in loop.leftovers("demo", "001-page", first), count
        replan(loop, "demo", count="0", fails=["count"])  # what today's launcher does: it refuses the role
        loop.tick()
        assert running(loop) == [] and asked in calls(loop, "demo") and rows(loop, "reclaim") == []
        replan(loop, "demo", fails=[])
        loop.tick()
        second, = loop.children
        assert running(loop) == [("demo", "001-page")] and rows(loop, "dispatch")[-1]["stage"] == "gate"
        assert claims(loop, "demo") == {"001-page": second} and second != first
        assert [(r["job"], r["owner"], r["expired_owner"]) for r in rows(loop, "reclaim")] == [
            ("001-page", second, first)]


def test_a_crashed_job_needs_the_proof_though_its_claim_is_gone():
    with factory(demo={"issues": [1], "work": "die", "count": "1"}) as loop:
        loop.tick()
        ended(loop)
        loop.reap()
        (loop.home / "work/demo/jobs/claims/001-page.json").unlink()  # `factory run` drops expired claims at its start
        loop.tick()
        assert running(loop) == [] and "containers" in rows(loop, "refuse")[-1]["why"]


def test_without_containers_no_process_of_the_dead_worker_may_be_left():
    with factory({"max_jobs": 1}, demo={"issues": [1], "work": "die"}) as loop:
        put(loop.home, "config.json", {"runner": "local", "scheduler": {"enabled": True}})
        loop.tick()
        ended(loop)
        owner, = loop.children
        # Windows: what a worker started dies with it, so there is nothing to look for.
        left = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True,
                                env={**os.environ, "FACTORY_WORKER_OWNER": owner})
        try:
            loop.reap()
            expire(loop, "demo")
            loop.tick()
            assert running(loop) == ([("demo", "001-page")] if proc.WINDOWS else [])
            if proc.WINDOWS:
                return
            assert f"process {left.pid}" in rows(loop, "refuse")[-1]["why"]
        finally:
            left.kill()
            left.wait()
        expire(loop, "demo", owner="run-1-ab")  # not one of the scheduler's: nothing marks what it started
        loop.tick()
        assert running(loop) == [] and "cannot be told" in rows(loop, "refuse")[-1]["why"]
        expire(loop, "demo", owner=owner)
        loop.tick()
        assert running(loop) == [("demo", "001-page")]


def test_a_traceback_is_a_crash():
    with factory(demo={}) as loop, at(T):
        for result in ({"code": 7, "kind": "crash", "why": "KeyError: 'x'"}, None):
            owner, row = after_result(loop, result)
            assert (row["code"], row["kind"]) == (7, "crash") and claims(loop, "demo") == {"001-page": owner}
        entry = scheduler.read(loop.folder, "backoff.json")["demo/001-page"]
        assert (entry["failures"], entry["crashes"]) == (0, 2), entry  # never a failed stage
        after_result(loop, {"code": 6, "kind": "drained"})
        assert scheduler.read(loop.folder, "backoff.json")["demo/001-page"]["crashes"] == 2
        after_result(loop, {"code": 7, "kind": "crash"}, stage="gate")
        entry = scheduler.read(loop.folder, "backoff.json")["demo/001-page"]
        assert (entry["stage"], entry["crashes"]) == ("gate", 1), "another stage starts a new count"


def test_a_job_that_keeps_crashing_goes_to_a_person():
    for most, crashes in ((2, 3), (0, 1)):
        with factory({"max_reclaims": most}, demo={"issues": [1], "work": "die", "count": "0"}) as loop:
            for n in range(crashes):
                loop.tick()
                assert len(rows(loop, "dispatch")) == n + 1 and rows(loop, "reclaim-limit") == []
                ended(loop)
                loop.reap()
                expire(loop, "demo")
            replan(loop, "demo", count="1")
            loop.tick()
            assert job_json(loop, "demo")["stage"] == "build", "not while its containers may run"
            replan(loop, "demo", count="0")
            loop.tick()
            job = job_json(loop, "demo")
            assert (job["stage"], job["why"]) == ("needs-human", f"the worker crashed {crashes} times in build"), job
            assert [r["why"] for r in rows(loop, "reclaim-limit")] == [job["why"]] and claims(loop, "demo") == {}
            loop.tick()
            assert len(rows(loop, "dispatch")) == crashes and scheduler.read(loop.folder, "backoff.json") == {}


def test_a_crash_count_that_is_not_valid_refuses():
    entry = {"stage": "build", "failures": 0, "next_at": T}
    with factory(demo={}) as loop:
        for bad in ({"crashes": 0}, {"crashes": "3"}, {"crashes": None}, {"crashed": 7}, {"crashed": "../x"}):
            put(loop.folder, "backoff.json", {"demo/001-page": {**entry, **bad}})
            assert next(iter(bad)) in refused(scheduler.read, loop.folder, "backoff.json"), bad
        for good in ({}, {"crashes": 3, "crashed": "sched-1-ab-1"}):
            put(loop.folder, "backoff.json", {"demo/001-page": {**entry, **good}})
            assert scheduler.read(loop.folder, "backoff.json") == {"demo/001-page": {**entry, **good}}


# ---- Slice 7b: a scheduler that starts again ----

EARLIER = """import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_scheduler import scheduler
scheduler.proc.setup()  # as scheduler's main does
home = Path(sys.argv[2])
scheduler.BIN = home / "bin"
with scheduler.started(home) as folder:
    scheduler.Loop(home, folder).tick()
    print("it ticked", flush=True)
    time.sleep(120)
"""


def wait_for(what, seconds=60):
    until = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < until, "it did not happen in time"
        time.sleep(0.05)


@contextmanager
def after_a_dead_scheduler(settings=None, **plans):
    """The loop of a new scheduler, whose predecessor started what it could and was then killed."""
    with factory(settings, **plans) as loop:
        earlier = subprocess.Popen([sys.executable, "-X", "utf8", "-c", EARLIER, str(Path(__file__).parent),
                                    str(loop.home)], stdout=subprocess.PIPE, start_new_session=not proc.WINDOWS)
        try:
            assert earlier.stdout.readline().strip() == b"it ticked"
            for w in scheduler.read(loop.folder, "workers.json").values():
                wait_for((loop.home / f"env-{w['project']}").exists)
        finally:
            earlier.kill()
            earlier.communicate()
        pids = [w["pid"] for w in scheduler.read(loop.folder, "workers.json").values()]
        try:
            yield loop
        finally:
            for pid in pids:
                if not proc.WINDOWS and not claim._gone(f"run-{pid}-0"):
                    proc.kill_tree(pid)


def test_a_restarted_scheduler_adopts_its_workers():
    if proc.WINDOWS:
        return print("skipped on Windows: its job object kills the workers with their scheduler")
    with after_a_dead_scheduler(demo={"issues": [1]}, other={"issues": [2]}, third={"issues": [3]}) as loop:
        before = scheduler.read(loop.folder, "workers.json")
        with scheduler.started(loop.home):  # the lock went with the process
            loop.begin()
        assert sorted((r["project"], r["job"], r["owner"]) for r in rows(loop, "adopt")) == sorted(
            (w["project"], w["job"], owner) for owner, w in before.items())
        loop.tick()
        assert scheduler.read(loop.folder, "workers.json") == before and len(before) == 2
        assert rows(loop, "exit") == [] and rows(loop, "refuse")[-1]["why"] == "max_jobs 2 reached"
        with (loop.home / "work/demo/run.lock").open("w") as lock:
            assert not proc.try_lock(lock), "a `factory run` could start beside the adopted worker"
        put(loop.home, "finish-demo", [3, "daily", None])
        put(loop.home, "finish-other", [4, "quota", T + 99])
        with at(T):
            for owner, w in before.items():
                wait_for(lambda: not loop.alive(owner, w))
            loop.tick()
            pauses = scheduler.read(loop.folder, "pauses.json")
            assert {k: (p["kind"], p["until"]) for k, p in pauses.items()} == {
                "demo": ("daily", MIDNIGHT), "all": ("quota", T + 99)}, pauses
        assert sorted(r["code"] for r in rows(loop, "exit")) == [3, 4]
        assert running(loop) == [] and claims(loop, "demo") == claims(loop, "other") == {}


def test_a_worker_that_died_with_its_scheduler_crashed():
    with after_a_dead_scheduler(demo={"issues": [1], "work": "wait" if proc.WINDOWS else "die"}) as loop:
        (owner, w), = scheduler.read(loop.folder, "workers.json").items()
        wait_for(lambda: not loop.alive(owner, w))
        loop.begin()
        loop.tick()
        assert rows(loop, "adopt") == [] and running(loop) == []
        assert [(r["owner"], r["kind"]) for r in rows(loop, "exit")] == [(owner, "crash")]
        assert claims(loop, "demo") == {"001-page": owner}


def leave_worker(loop, pid):
    """A demo worker with this pid, as another scheduler left it. Its owner."""
    owner = "sched-1-aaaaaaaa-1"
    jobs, job = make_job(loop, "demo", 1)
    assert claim.claim(jobs, job, owner, 300)[0]
    put(loop.folder, "workers.json", {owner: {"project": "demo", "job": job, "pid": pid, "started": T,
                                              "footprint": {"cpus": 8, "memory_mb": 16384}}})
    return owner


def test_a_pid_that_is_not_the_worker_blocks_its_job_until_the_claim_expires():
    for pid in (os.getpid(), None):  # another program has the number now, or the scheduler died before it wrote it
        with factory({"max_jobs": 1}, demo={"issues": [1]}, other={"issues": [2]}) as loop:
            owner = leave_worker(loop, pid)
            loop.begin()
            loop.tick()
            assert rows(loop, "adopt") == [] and running(loop) == [("demo", "001-page")], "it counts, and it blocks"
            assert rows(loop, "exit") == [] and rows(loop, "refuse")[-1]["project"] == "other"
            expire(loop, "demo")
            loop.tick()
            assert [(r["owner"], r["kind"]) for r in rows(loop, "exit")] == [(owner, "crash")], pid


def test_the_result_of_a_worker_that_cannot_be_confirmed_counts():
    with factory(demo={}) as loop:
        owner = leave_worker(loop, None)
        put(loop.folder / "results", f"{owner}.json", {"owner": owner, "job": "001-page", "code": 0, "kind": "done",
                                                       "until": None, "why": "", "at": "now"})
        loop.begin()
        loop.tick()
        assert [r["kind"] for r in rows(loop, "exit")] == ["done"] and claims(loop, "demo") == {}


def test_a_start_removes_what_no_worker_needs():
    with factory(demo={}) as loop:
        owner = leave_worker(loop, None)
        for name in (owner, "sched-1-bbbbbbbb-1"):
            for path in (f"results/{name}.json", f"drain/{name}", f"logs/{name}.log"):
                put(loop.folder, path, {})
        old = "logs/sched-1-cccccccc-1.log"
        put(loop.folder, old, "x")
        for path, days in ((old, 15), (f"logs/{owner}.log", 15), ("logs/sched-1-bbbbbbbb-1.log", 13)):
            os.utime(loop.folder / path, (time.time() - days * 86400,) * 2)
        loop.begin()
        left = {p.relative_to(loop.folder).as_posix() for d in ("results", "drain", "logs")
                for p in (loop.folder / d).iterdir()}
        assert left == {f"results/{owner}.json", f"drain/{owner}", f"logs/{owner}.log",
                        "logs/sched-1-bbbbbbbb-1.log"}, left


# ---- Slice 8b: windows and stops ----


def drained(loop):
    """The owners with a drain file."""
    return sorted(p.name for p in (loop.folder / "drain").iterdir())


# T is a Tuesday, 22:13:20 UTC.
UNTIL_23 = {"schedule": {"windows": [{"start_day": "tue", "start": "22:00", "end_day": "tue", "end": "23:00"}]}}


def test_a_worker_drains_when_its_window_ends():
    end = T + 2800  # 23:00:00
    with factory(demo={"issues": [1], "config": UNTIL_23}, other={"issues": [2]}) as loop:
        with at(end):
            loop.tick()
            assert running(loop) == [("other", "002-page")] and calls(loop, "demo") == []
            assert "schedule.windows" in rows(loop, "refuse")[0]["why"]
        with at(end - 1):
            loop.tick()
            assert running(loop) == [("demo", "001-page"), ("other", "002-page")] and drained(loop) == []
        owner, = [o for o, w in loop.workers().items() if w["project"] == "demo"]
        with at(end):
            loop.tick()
            assert drained(loop) == [owner], "the other project has no window"
            loop.children[owner].wait(90)
            loop.tick()
            loop.tick()
        assert running(loop) == [("other", "002-page")] and drained(loop) == [] and claims(loop, "demo") == {}
        row, = rows(loop, "drain")
        assert (row["project"], row["job"], row["owner"]) == ("demo", "001-page", owner), row
        done, = rows(loop, "exit")
        assert (done["code"], done["kind"], done["stage"]) == (6, "drained", "build"), done
        assert job_json(loop, "demo")["stage"] == "build" and scheduler.read(loop.folder, "backoff.json") == {}
        with at(end + 7 * 86400 - 1):  # the next window
            loop.tick()
            assert ("demo", "001-page") in running(loop)


def test_a_project_stop_file_drains_its_worker_alone():
    with factory(demo={"issues": [1]}, other={"issues": [2]}) as loop:
        loop.tick()
        stop = loop.home / "work" / "demo" / "stop"
        stop.touch()
        for _ in range(2):
            loop.tick()
        assert [(r["project"], r["why"]) for r in rows(loop, "drain")] == [("demo", "work/demo/stop exists")]
        workers = [loop.children[o] for o, w in loop.workers().items() if w["project"] == "demo"]
        for child in workers:
            child.wait(90)
        loop.tick()
        loop.tick()
        assert running(loop) == [("other", "002-page")] and stop.exists()
        stop.unlink()
        loop.tick()
        assert ("demo", "001-page") in running(loop)


def test_a_project_config_that_cannot_be_read_drains_its_worker():
    with factory(demo={"issues": [1]}, other={"issues": [2]}) as loop:
        loop.tick()
        for text in ("{", {"schedule": {"windows": [{}]}}, {"scheduler": {"max_jobs": 9}}):
            put(loop.home / "projects" / "demo", "config.json", text)
            loop.tick()
        assert [r["project"] for r in rows(loop, "drain")] == ["demo"], "whether it may run now cannot be told"


def test_nothing_starts_once_a_stop_is_asked_for():
    for stop in ("work/.scheduler/stop", "work/demo/stop"):
        with factory(demo={"issues": [1], "creating": stop}) as loop:  # it comes while `job create` runs
            loop.tick()
            assert "job create 1" in calls(loop, "demo") and running(loop) == [] and claims(loop, "demo") == {}, stop
            assert rows(loop, "refuse")[-1]["why"] == f"{stop} exists"
    with factory(demo={"issues": [1]}, other={"issues": [2]}) as loop:
        (loop.folder / "stop").touch()
        loop.tick()
        assert running(loop) == [] and calls(loop, "demo") == calls(loop, "other") == []


def test_a_stop_reaches_the_workers_whatever_cannot_be_read():
    for name in ("pauses.json", "backoff.json", "events.jsonl"):
        with factory(demo={"issues": [1]}, other={"issues": [2]}) as loop:
            loop.tick()
            finish(loop, "other", 1, "failed")
            (loop.folder / name).unlink(missing_ok=True)
            if name == "events.jsonl":
                (loop.folder / name).mkdir()  # no row can be written
            else:
                put(loop.folder, name, "{")
            (loop.folder / "stop").touch()
            try:
                loop.tick()
                raise AssertionError(f"{name} was not refused")
            except (scheduler.Refused, OSError):
                pass
            owner, = [o for o, w in loop.workers().items() if w["project"] == "demo"]
            assert owner in drained(loop), name


def test_the_stop_file_drains_every_worker_and_the_scheduler_ends():
    real = scheduler.TICK
    with factory(demo={"issues": [1]}, other={"issues": [2]}) as loop:
        def stop():
            wait_for(lambda: len(loop.workers()) == 2 and all(w["pid"] for w in loop.workers().values()))
            put(loop.home, "config.json", "{")  # neither bad settings nor a bad state file are in its way
            put(loop.folder, "pauses.json", "{")
            (loop.folder / "stop").touch()
        scheduler.TICK = 0.2
        asked = threading.Thread(target=stop)
        asked.start()
        try:
            scheduler.serve(loop.home)
        finally:
            asked.join()
            scheduler.TICK = real
        assert running(loop) == [] and drained(loop) == [] and (loop.folder / "stop").exists()
        assert sorted((r["project"], r["code"]) for r in rows(loop, "exit")) == [("demo", 6), ("other", 6)]
        assert {r["why"] for r in rows(loop, "drain")} == {"work/.scheduler/stop exists"}
        assert "stop exists" in refused(scheduler.serve, loop.home)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
