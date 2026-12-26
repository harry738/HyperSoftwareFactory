"""The durable scheduler's own state (RM-014): one scheduler per factory home, state files that refuse what they cannot
read, and the operator's status and resume commands.

Run from anywhere: python factory/test_scheduler.py
No network, token, gh or claude.
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
loader = importlib.machinery.SourceFileLoader("scheduler", str(BIN / "scheduler"))
scheduler = importlib.util.module_from_spec(importlib.util.spec_from_loader("scheduler", loader))
loader.exec_module(scheduler)

OWNER = "sched-10-0a1b2c3d-1"
WORKER = {"project": "demo", "job": "001-add-a-page", "pid": 10, "started": 1_700_000_000.5,
          "footprint": {"cpus": 8, "memory_mb": 16384}}
PAUSE = {"why": "CI is not running", "until": 1_700_000_600, "kind": "ci"}
BACKOFF = {"stage": "building", "failures": 2, "next_at": 1_700_000_900}


def home():
    """A factory home with two projects and an empty scheduler folder, as (home, work/.scheduler)."""
    top = Path(tempfile.mkdtemp(prefix="factory-scheduler-test-"))
    for name in ("demo", "other"):
        (top / "projects" / name).mkdir(parents=True)
    folder = top / "work" / ".scheduler"
    folder.mkdir(parents=True)
    return top, folder


def put(folder, name, data):
    (folder / name).write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def events(folder):
    path = folder / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def cli(top, *args):
    env = {**os.environ, "FACTORY_HOME": str(top), "PYTHONUTF8": "1"}
    return subprocess.run([sys.executable, str(BIN / "scheduler"), *args], env=env, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=120)


def refused(fn, *args):
    """The message fn refuses with."""
    try:
        fn(*args)
    except scheduler.Refused as e:
        return str(e)
    raise AssertionError(f"{fn.__name__}{args[1:]} was not refused")


def start(top):
    with scheduler.started(top):
        pass


def tree(top):
    return {p.relative_to(top).as_posix(): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in top.rglob("*")}


def test_a_second_scheduler_is_refused():
    top, folder = home()
    with scheduler.started(top) as held:
        assert held == folder
        res = cli(top)
        assert res.returncode == 1 and "a scheduler is already running" in res.stderr, res.stdout + res.stderr
    res = cli(top)  # the lock went with its holder; there is no dispatch loop to run yet
    assert res.returncode == 1 and "already running" not in res.stderr and "slice 5b" in res.stderr, res.stderr


def test_a_stop_file_refuses_the_start_and_stays():
    top, folder = home()
    (folder / "stop").touch()
    assert "work/.scheduler/stop exists; delete it to start the scheduler" in refused(start, top)
    assert (folder / "stop").exists()
    (folder / "stop").unlink()
    start(top)


def test_an_unreadable_state_file_refuses_and_is_named():
    bad = {
        "workers.json": [("{", "not valid JSON"), ([], "must be a JSON object"), ({"../x": WORKER}, "../x"),
                         ({OWNER: {**WORKER, "project": ".."}}, "project"), ({OWNER: {**WORKER, "job": "../1"}}, "job"),
                         ({OWNER: {**WORKER, "pid": 0}}, "pid"), ({OWNER: {**WORKER, "pid": True}}, "pid"),
                         ({OWNER: {**WORKER, "footprint": {"cpus": 8}}}, "footprint"),
                         ({OWNER: {**WORKER, "footprint": {"cpus": -1, "memory_mb": 1}}}, "footprint"),
                         ({OWNER: {k: v for k, v in WORKER.items() if k != "started"}}, "started"), ({OWNER: 1}, OWNER)],
        "pauses.json": [('{"all": {"why": "x", "until": NaN, "kind": "ci"}}', "until"), ({"demo": None}, "demo"),
                        ({"demo": {**PAUSE, "until": "soon"}}, "until"), ({"demo": {**PAUSE, "why": ""}}, "why"),
                        ({"demo": {**PAUSE, "until": 10 ** 400}}, "until"), ({"a/b": PAUSE}, "a/b")],
        "backoff.json": [({"demo": BACKOFF}, "demo"), ({"demo/001-x": {**BACKOFF, "failures": -1}}, "failures"),
                         ({"demo/001-x": {**BACKOFF, "next_at": None}}, "next_at")]}
    for name, cases in bad.items():
        for data, key in cases:
            top, folder = home()
            put(folder, name, data)
            for call in ((start, top), (scheduler.status, folder)):
                why = refused(*call)
                assert name in why and key in why, (name, data, why)
            assert (folder / name).read_text(encoding="utf-8") == (data if isinstance(data, str) else json.dumps(data))
        top, folder = home()
        (folder / name).mkdir()  # there, and not a file
        assert name in refused(start, top)
    top, folder = home()
    put(folder, "pauses.json", "{")
    assert "pauses.json" in refused(scheduler.resume, folder, "demo")
    res = cli(top, "status")
    assert res.returncode == 1 and "pauses.json" in res.stderr and "Traceback" not in res.stderr, res.stderr


def test_good_state_starts():
    top, folder = home()
    put(folder, "workers.json", {OWNER: WORKER})
    put(folder, "pauses.json", {"all": None, "demo": PAUSE, "other": {**PAUSE, "until": None}})
    put(folder, "backoff.json", {"demo/001-add-a-page": BACKOFF})
    start(top)
    assert scheduler.read(folder, "pauses.json") == {"demo": PAUSE, "other": {**PAUSE, "until": None}}


def test_a_project_named_all_refuses_the_start():
    top, _ = home()
    (top / "projects" / "all").mkdir()  # its pauses would be every project's
    assert "'all'" in refused(start, top)


def test_a_change_is_whole_or_not_at_all():
    _, folder = home()
    with scheduler.changed(folder, "pauses.json") as pauses:
        pauses["demo"] = PAUSE
    before = (folder / "pauses.json").read_bytes()
    try:
        with scheduler.changed(folder, "pauses.json") as pauses:
            pauses["other"] = PAUSE
            raise KeyboardInterrupt
    except KeyboardInterrupt:
        pass

    def write_nonsense():
        with scheduler.changed(folder, "pauses.json") as pauses:
            pauses["other"] = {**PAUSE, "until": "soon"}
    assert "until" in refused(write_nonsense)  # what the next start would refuse is never written
    assert (folder / "pauses.json").read_bytes() == before


def test_changes_from_two_processes_are_not_lost():
    top, folder = home()
    code = ("import importlib.machinery as m, importlib.util as u, sys; from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1]); loader = m.SourceFileLoader('scheduler', sys.argv[1] + '/scheduler')\n"
            "s = u.module_from_spec(u.spec_from_loader('scheduler', loader)); loader.exec_module(s)\n"
            "for _ in range(40):\n"
            "    with s.changed(Path(sys.argv[2]), 'backoff.json') as b:\n"
            "        b.setdefault('demo/001-x', {'stage': 'building', 'failures': 0, 'next_at': 0})['failures'] += 1\n")
    both = [subprocess.Popen([sys.executable, "-c", code, str(BIN), str(folder)]) for _ in range(2)]
    assert [p.wait(timeout=120) for p in both] == [0, 0]
    assert scheduler.read(folder, "backoff.json")["demo/001-x"]["failures"] == 80


def test_status_prints_and_writes_nothing():
    top, folder = home()
    folder.rmdir()
    before = tree(top)
    res = cli(top, "status")
    assert res.returncode == 0 and "workers: none" in res.stdout, res.stdout + res.stderr
    assert tree(top) == before, "status wrote to an empty home"
    folder.mkdir()
    put(folder, "workers.json", {OWNER: WORKER})
    put(folder, "pauses.json", {"all": {"why": "isolation\x1b[2J failed", "until": None, "kind": "isolation"},
                                "demo": {**PAUSE, "until": 31_000_000_000}, "other": PAUSE})  # other's is over
    put(folder, "backoff.json", {"demo/001-add-a-page": BACKOFF})
    scheduler.log(folder, "dispatch", project="demo", job="001-add-a-page", owner=OWNER)
    before = tree(top)
    res = cli(top, "status")
    assert res.returncode == 0, res.stderr
    for text in ("workers: 1", OWNER, "demo/001-add-a-page", "8 cpus", "16384 MB", "2023-11-14T22:13:20Z",
                 "all: isolation, until the operator resumes", "demo: ci, until 2952-", "2 failures in building",
                 '"type": "dispatch"'):
        assert text in res.stdout, (text, res.stdout)
    assert "other:" not in res.stdout and "\x1b" not in res.stdout, res.stdout
    assert tree(top) == before, "status wrote"


def test_resume_lifts_one_pause():
    top, folder = home()
    everyone = {"why": "isolation failed", "until": None, "kind": "isolation"}
    put(folder, "pauses.json", {"all": everyone, "demo": PAUSE})
    res = cli(top, "resume", "demo")
    assert res.returncode == 0 and "demo" in res.stdout, res.stdout + res.stderr
    assert scheduler.read(folder, "pauses.json") == {"all": everyone}
    res = cli(top, "resume", "demo")
    assert res.returncode == 1 and "demo is not paused" in res.stderr and "every project" in res.stderr, res.stderr
    assert cli(top, "resume").returncode == 0
    assert scheduler.read(folder, "pauses.json") == {}
    assert cli(top, "resume").returncode == 1
    rows = events(folder)
    assert [(r["type"], r["project"], r["kind"], r["why"]) for r in rows] == [
        ("resume", "demo", "ci", "CI is not running"), ("resume", None, "isolation", "isolation failed")], rows
    assert all(r["at"] and r["hsf"] for r in rows), rows


def test_usage_and_a_missing_home():
    top, _ = home()
    for args in (["go"], ["status", "demo"], ["resume", "demo", "other"], ["resume", "../demo"]):
        res = cli(top, *args)
        assert res.returncode == 1 and "Usage" in res.stderr, (args, res.stderr)
    res = cli(top / "nowhere", "resume")
    assert res.returncode == 1 and "no factory home" in res.stderr and not (top / "nowhere").exists(), res.stderr


# ---- Slice 5a: host capacity ----

HOST = {"max_jobs": 3, "containers_per_job": 4, "host_cpus": 24, "host_memory_mb": 40000}  # validated settings


def test_a_footprint_is_the_most_the_launcher_would_start():
    assert scheduler.footprint({}, {}, HOST) == {"cpus": 8, "memory_mb": 16384}  # the default container limits
    central = {"containers": {"cpus": 3, "memory_mb": 3000}}
    assert scheduler.footprint(central, {}, HOST) == {"cpus": 8, "memory_mb": 12000}  # the tighter of centre, default
    mine = {"containers": {"cpus": 0.5, "memory_mb": 1024, "services": []}}
    assert scheduler.footprint(central, mine, {**HOST, "containers_per_job": 2}) == {"cpus": 1, "memory_mb": 2048}
    # A project outside its central limits has no footprint: it is refused, never guessed at.
    assert "above the central limit" in refused(scheduler.footprint, central, {"containers": {"cpus": 4}}, HOST)


def test_a_job_over_the_host_budget_is_refused_even_under_max_jobs():
    job = {"cpus": 8, "memory_mb": 16384}
    assert scheduler.fits([], job, HOST) == (True, "")
    assert scheduler.fits([job], job, HOST) == (True, "")  # 32768 of 40000 MB
    ok, why = scheduler.fits([job, job], job, HOST)  # the third of max_jobs 3: 24 of 24 cpus, 49152 of 40000 MB
    assert not ok and "host_memory_mb" in why and "49152" in why and "40000" in why, why
    ok, why = scheduler.fits([job], {"cpus": 17, "memory_mb": 1}, HOST)
    assert not ok and "host_cpus" in why, why
    assert not scheduler.fits([], {"cpus": 1, "memory_mb": 40001}, HOST)[0]  # alone, and still too big
    third = {"cpus": 0.1, "memory_mb": 1}  # 0.1 + 0.1 + 0.1 is not above 0.3
    assert scheduler.fits([third, third], third, {**HOST, "host_cpus": 0.3}) == (True, "")


def test_without_host_numbers_only_one_job_runs():
    job = {"cpus": 8, "memory_mb": 16384}
    for settings in ({"max_jobs": 1}, {"max_jobs": 1, "host_cpus": None, "host_memory_mb": 99999}):
        assert scheduler.fits([], job, settings) == (True, "")
        ok, why = scheduler.fits([job], job, settings)
        assert not ok and "host_cpus is not set" in why, why


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
