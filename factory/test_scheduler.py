"""The durable scheduler (RM-014, RM-049, RM-051): one per factory home, state files that refuse what they cannot read,
the operator's status and resume commands, host capacity, pauses with budget and quota admission, and windows in UTC.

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
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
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


def failed(fn):
    """The message of the OSError fn raises."""
    try:
        fn()
    except OSError as e:
        return str(e)
    raise AssertionError("no error")


def start(top):
    with scheduler.started(top):
        pass


def tree(top):
    return {p.relative_to(top).as_posix(): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in top.rglob("*")}


def dangling(link):
    """Make a link to nothing. Windows: a folder junction, which needs no special right, when a symlink is refused."""
    gone = link.with_name("gone")
    try:
        link.symlink_to(gone)
    except OSError:
        gone.mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(gone)], check=True, capture_output=True, timeout=60)
        gone.rmdir()
    assert os.path.lexists(link) and not link.exists()


def test_a_second_scheduler_is_refused():
    top, folder = home()
    with scheduler.started(top) as held:
        assert held == folder
        res = cli(top)
        assert res.returncode == 1 and "a scheduler is already running" in res.stderr, res.stdout + res.stderr
    res = cli(top)  # the lock went with its holder; the operator has not turned dispatch on
    assert res.returncode == 1 and "already running" not in res.stderr and "scheduler.enabled" in res.stderr, res.stderr


def test_a_stop_file_refuses_the_start_and_stays():
    top, folder = home()
    (folder / "stop").touch()
    assert "work/.scheduler/stop exists; delete it to start the scheduler" in refused(start, top)
    assert (folder / "stop").exists()
    (folder / "stop").unlink()
    start(top)


def test_a_link_to_nothing_still_counts_as_there():
    top, folder = home()
    dangling(folder / "stop")
    assert "stop exists" in refused(start, top)
    top, _ = home()
    dangling(top / "projects" / "all")
    assert "'all'" in refused(start, top)
    for name in scheduler.STATE:  # what it held is lost, which is not the same as nothing
        top, folder = home()
        dangling(folder / name)
        assert name in refused(start, top)


def test_a_state_folder_that_cannot_be_opened_is_not_an_empty_one():
    real, scheduler._patiently = scheduler._patiently, lambda use_file: use_file()  # nothing here gets better
    try:
        for make in (dangling, Path.touch):
            for up in (0, 1):  # work/.scheduler, or work
                top, folder = home()
                folder.rmdir()
                gone = (folder, folder.parent)[up]
                if up:
                    gone.rmdir()
                make(gone)
                for call in ((scheduler.status, folder), (scheduler.paused, folder, "demo")):
                    assert str(gone) in refused(*call), (make, gone)
    finally:
        scheduler._patiently = real
    res = cli(top, "status")
    assert res.returncode == 1 and res.stdout == "" and str(gone) in res.stderr, res.stdout + res.stderr
    assert "Traceback" not in res.stderr, res.stderr


def test_status_says_when_the_events_cannot_be_opened():
    top, folder = home()
    dangling(folder / "events.jsonl")
    res = cli(top, "status")
    assert res.returncode == 1 and "events.jsonl" in res.stderr and "Traceback" not in res.stderr, res.stderr


def test_an_unreadable_state_file_refuses_and_is_named():
    bad = {
        "workers.json": [("{", "not valid JSON"), ([], "must be a JSON object"), ({"../x": WORKER}, "../x"),
                         ({OWNER: {**WORKER, "project": ".."}}, "project"), ({OWNER: {**WORKER, "job": "../1"}}, "job"),
                         ({OWNER: {**WORKER, "pid": 0}}, "pid"), ({OWNER: {**WORKER, "pid": True}}, "pid"),
                         ({OWNER: {**WORKER, "footprint": {"cpus": 8}}}, "footprint"),
                         ({OWNER: {**WORKER, "footprint": {"cpus": -1, "memory_mb": 1}}}, "footprint"),
                         ({OWNER: {**WORKER, "footprint": {"cpus": 10 ** 400, "memory_mb": 1}}}, "footprint"),
                         ({OWNER: {k: v for k, v in WORKER.items() if k != "started"}}, "started"),
                         ({OWNER: 1}, OWNER)],
        "pauses.json": [('{"all": {"why": "x", "until": NaN, "kind": "ci"}}', "until"), ({"demo": None}, "demo"),
                        ({"demo": {**PAUSE, "until": "soon"}}, "until"), ({"demo": {**PAUSE, "why": ""}}, "why"),
                        ({"demo": {**PAUSE, "until": 10 ** 400}}, "until"), ({"a/b": PAUSE}, "a/b"),
                        ({"demo/daily": PAUSE}, "demo/daily"), ({"demo": {**PAUSE, "kind": "rest"}}, "kind"),
                        ({"demo": {**PAUSE, "kind": "isolation"}}, "kind"),  # it holds every project or none
                        ({"all": {**PAUSE, "kind": "daily-held"}}, "kind"),
                        # One key twice: json keeps the last, and the first may be a pause that is in force.
                        ('{"demo": {"why": "x", "until": null, "kind": "daily"}, "demo": ' + json.dumps(PAUSE) + "}",
                         "'demo' is there twice"),
                        ('{"all": {"why": "x", "until": null, "kind": "isolation"}, "all": null}',
                         "'all' is there twice"),
                        ('{"demo": {"why": "x", "until": null, "until": 5, "kind": "ci"}}', "'until' is there twice")],
        "backoff.json": [({"demo": BACKOFF}, "demo"), ({"demo/001-x": {**BACKOFF, "failures": -1}}, "failures"),
                         ({"demo/001-x": {**BACKOFF, "next_at": None}}, "next_at")]}
    for name, cases in bad.items():
        for data, key in [*cases, ("[" * 200_000, name)]:  # the last is nested deeper than Python can read
            top, folder = home()
            put(folder, name, data)
            for call in ((start, top), (scheduler.status, folder)):
                why = refused(*call)
                assert name in why and key in why, (name, data, why)
            assert (folder / name).read_text() == (data if isinstance(data, str) else json.dumps(data))
        top, folder = home()
        (folder / name).mkdir()  # there, and not a file
        assert name in refused(start, top)
    for data in ("{", "[" * 200_000):
        top, folder = home()
        put(folder, "pauses.json", data)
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


def test_the_pause_on_every_project_needs_no_kind():
    top, folder = home()  # the design's schema for it has none: only a failed isolation check has no end
    put(folder, "pauses.json", {"all": {"why": "isolation failed", "until": None}})
    start(top)
    assert held(folder, "demo") == ("isolation", None)
    assert cli(top, "resume").returncode == 0 and held(folder, "demo") is None
    put(folder, "pauses.json", {"all": {"why": "full", "until": T + 1}})
    with at(T):
        assert held(folder, "demo") == ("quota", T + 1)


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


def test_a_change_replaces_the_file():
    _, folder = home()
    put(folder, "pauses.json", {"demo": PAUSE})
    before = (folder / "pauses.json").read_bytes()
    os.link(folder / "pauses.json", folder / "old")
    with scheduler.changed(folder, "pauses.json") as pauses:
        pauses["other"] = PAUSE
    assert (folder / "old").read_bytes() == before, "the live file was written over in place"
    assert scheduler.read(folder, "pauses.json") == {"demo": PAUSE, "other": PAUSE}


def test_a_state_file_open_elsewhere_is_waited_for():
    _, folder = home()
    put(folder, "backoff.json", {"demo/001-x": BACKOFF})
    reader = (folder / "backoff.json").open()  # Windows: a file that is open cannot be replaced
    threading.Timer(0.5, reader.close).start()
    with scheduler.changed(folder, "backoff.json") as backoff:
        backoff.clear()
    assert scheduler.read(folder, "backoff.json") == {}


def test_a_state_file_being_replaced_is_not_an_empty_one():
    _, folder = home()
    put(folder, "backoff.part", {"demo/001-x": BACKOFF})
    real, scheduler.proc.WINDOWS = scheduler.proc.WINDOWS, True  # there, only the .part has a name for a moment
    try:
        threading.Timer(0.5, os.replace, (folder / "backoff.part", folder / "backoff.json")).start()
        assert scheduler.read(folder, "backoff.json") == {"demo/001-x": BACKOFF}
        put(folder, "pauses.part", {})  # and nothing replaces this one
        assert "pauses.part" in refused(scheduler.read, folder, "pauses.json")
        assert scheduler.read(folder, "workers.json") == {}
    finally:
        scheduler.proc.WINDOWS = real


def test_a_part_that_a_killed_writer_left_is_not_a_state_file():
    for name in scheduler.STATE:  # it was killed before the replace, the first time this file was written
        top, folder = home()
        part = (folder / name).with_suffix(".part")
        part.write_text("{")
        start(top)  # it holds the lock of every writer, so nothing is replaced now
        assert not part.exists(), name
        part.write_text("{")
        assert refused(scheduler.resume, folder, "demo") == "demo is not paused" and not part.exists(), name
        part.write_text("{")
        os.utime(part, (time.time() - 60,) * 2)
        real, scheduler.proc.WINDOWS = scheduler.proc.WINDOWS, True
        try:
            scheduler.status(folder)  # without the lock: no replace takes a minute
        finally:
            scheduler.proc.WINDOWS = real
        assert part.exists(), "status writes nothing"


def test_a_state_file_one_listing_missed_is_not_an_empty_one():
    _, folder = home()
    put(folder, "pauses.part", {"demo": {**PAUSE, "until": None}})
    real = os.listdir

    def misses(path):  # as Windows does now and then for a file that is renamed while its folder is listed
        if (folder / "pauses.part").exists():
            os.replace(folder / "pauses.part", folder / "pauses.json")
            return []
        return real(path)
    os.listdir = misses
    try:
        assert held(folder, "demo") == ("ci", None)
    finally:
        os.listdir = real


def test_a_change_and_a_row_wait_for_their_lock():
    _, folder = home()
    put(folder, "backoff.json", {})
    scheduler.log(folder, "dispatch")

    def change():
        with scheduler.changed(folder, "backoff.json") as backoff:
            backoff["demo/001-x"] = BACKOFF

    def row():
        scheduler.log(folder, "exit")
    for name, file, write in (("workers.lock", "backoff.json", change), ("events.lock", "events.jsonl", row)):
        before = (folder / file).read_bytes()
        with (folder / name).open("w") as lock:
            scheduler.proc.lock(lock)
            writer = threading.Thread(target=write)
            writer.start()
            writer.join(1)
            assert (folder / file).read_bytes() == before, f"{file} was written without {name}"
        writer.join(60)
        assert (folder / file).read_bytes() != before, file


def test_no_lock_is_waited_for_without_a_limit():
    top, folder = home()
    real, scheduler.LOCK_WAIT = scheduler.LOCK_WAIT, 0.5
    try:
        for name, wait in (("workers.lock", lambda: scheduler.drop_expired(folder)),
                           ("events.lock", lambda: scheduler.log(folder, "exit")),
                           ("policy-revisions.lock", lambda: scheduler.proc.record_policy(top, "demo", {}, {}))):
            with ((folder if name != "policy-revisions.lock" else top) / name).open("w") as lock:
                assert scheduler.proc.try_lock(lock)
                said = []
                waiter = threading.Thread(target=lambda: said.append(failed(wait)), daemon=True)
                waiter.start()
                waiter.join(30)
                assert said and name in said[0] and "does not let go" in said[0], (name, said)
            wait()
    finally:
        scheduler.LOCK_WAIT = real


def test_a_row_is_whole_or_not_there():
    if scheduler.proc.WINDOWS:
        return print("skipped on Windows: it has no limit on a file's size, which stands for a full disk")
    import resource
    _, folder = home()
    scheduler.log(folder, "exit")
    before = (folder / "events.jsonl").read_bytes()
    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (len(before) + 20, limits[1]))
    try:
        failed(lambda: scheduler.log(folder, "exit"))
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    assert (folder / "events.jsonl").read_bytes() == before, "the next row would follow half a one"


def test_changes_from_two_processes_are_not_lost_and_a_reader_sees_each_whole():
    top, folder = home()
    code = ("import importlib.machinery as m, importlib.util as u, sys; from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1]); loader = m.SourceFileLoader('scheduler', sys.argv[1] + '/scheduler')\n"
            "s = u.module_from_spec(u.spec_from_loader('scheduler', loader)); loader.exec_module(s)\n"
            "for _ in range(40):\n"
            "    with s.changed(Path(sys.argv[2]), 'backoff.json') as b:\n"
            "        b.setdefault('demo/001-x', {'stage': 'building', 'failures': 0, 'next_at': 0})['failures'] += 1\n")
    both = [subprocess.Popen([sys.executable, "-c", code, str(BIN), str(folder)]) for _ in range(2)]
    seen, deadline = [0], time.monotonic() + 120
    while any(p.poll() is None for p in both) and time.monotonic() < deadline:  # as `status` does: without the lock
        seen.append(scheduler.read(folder, "backoff.json").get("demo/001-x", {"failures": 0})["failures"])
    assert [p.returncode for p in both] == [0, 0]
    assert seen == sorted(seen), "a reader saw the file go back"
    assert scheduler.read(folder, "backoff.json")["demo/001-x"]["failures"] == 80


def test_status_prints_and_writes_nothing():
    top, folder = home()
    for gone in (folder, folder.parent):  # a new home has no work folder either
        gone.rmdir()
        before = tree(top)
        res = cli(top, "status")
        assert res.returncode == 0 and "workers: none" in res.stdout, res.stdout + res.stderr
        assert tree(top) == before, "status wrote to an empty home"
    folder.mkdir(parents=True)
    put(folder, "workers.json", {OWNER: WORKER})
    put(folder, "pauses.json", {"all": {"why": "isolation\x1b[2J failed", "until": None, "kind": "isolation"},
                                "demo": {**PAUSE, "until": 31_000_000_000}, "other": PAUSE})  # other's is over
    put(folder, "backoff.json", {"demo/001-add-a-page": {**BACKOFF, "crashes": 3, "crashed": OWNER,
                                                         "stage": "building\x1b[2J\x9b"}})
    scheduler.log(folder, "dispatch", project="demo", job="001-add-a-page", owner=OWNER)
    with (folder / "events.jsonl").open("ab") as f:  # a row something else wrote
        f.write(b'{"type": "x", "why": "\x1b[2J\x07\x08\x7f\xc2\x9b"}\n')
    before = tree(top)
    res = cli(top, "status")
    assert res.returncode == 0, res.stderr
    for text in ("workers: 1", OWNER, "demo/001-add-a-page", "8 cpus", "16384 MB", "2023-11-14T22:13:20Z",
                 "all: isolation, until the operator resumes", "demo: ci, until 2952-",
                 "2 failures in building\\u001b[2J\\u009b, 3 crashes,", '"type": "dispatch"'):
        assert text in res.stdout, (text, res.stdout)
    assert "other:" not in res.stdout, res.stdout
    assert '"why": "\\x1b[2J\\x07\\x08\\x7f\\xc2\\x9b"' in res.stdout, res.stdout
    assert all(c == "\n" or " " <= c <= "~" for c in res.stdout), ascii(res.stdout)
    assert tree(top) == before, "status wrote"


def test_resume_lifts_one_pause():
    top, folder = home()
    everyone = {"why": "isolation failed", "until": None, "kind": "isolation"}
    put(folder, "pauses.json", {"all": everyone, "demo": {**PAUSE, "until": 31_000_000_000}})
    res = cli(top, "resume", "demo")
    assert res.returncode == 0, res.stderr
    assert res.stdout == "demo: the ci pause is lifted; still paused: isolation, until the operator resumes\n"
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
    put(folder, "pauses.json", {"all": everyone})
    assert cli(top, "resume", "all").returncode == 0  # as status names it: the same pause, the same row
    assert {**events(folder)[-1], "at": 0} == {**rows[-1], "at": 0}


def test_a_pause_that_ended_is_not_lifted():
    top, folder = home()
    put(folder, "pauses.json", {"demo": PAUSE, "all": {**PAUSE, "kind": "quota"}})  # both ended in 2023
    for args, who in ((["resume", "demo"], "demo"), (["resume"], "every project")):
        res = cli(top, *args)
        assert res.returncode == 1 and res.stderr == f"scheduler: {who} is not paused\n", res.stdout + res.stderr
    assert events(folder) == [], "a resume row for a pause that ended by itself"
    ends = {"why": "held", "until": 31_000_000_000, "kind": "daily-held"}  # it counts last of those in force
    put(folder, "pauses.json", {"demo": PAUSE, "demo/daily-held": ends})
    res = cli(top, "resume", "demo")
    assert res.returncode == 0 and res.stdout == "demo: the daily-held pause is lifted\n", res.stdout + res.stderr
    _, folder = after_exit(9)
    with at(MIDNIGHT + 5):
        assert scheduler.admission(folder, "demo", ROOM, False) is None
    assert [r["type"] for r in events(folder)] == ["pause"], "nothing settled: the pause ran out"


def test_a_lift_and_its_row_go_together():
    _, folder = after_exit(9)
    with at(T):
        scheduler.pause_for_exit(folder, "demo", 8, "ci")

    def full(*_):
        raise OSError(28, "No space left on device")
    lifts = (lambda: scheduler.resume(folder, "demo"), lambda: scheduler.admission(folder, "demo", ROOM, False))
    before, rows = (folder / "pauses.json").read_bytes(), events(folder)
    real, os.replace = os.replace, full
    try:
        for lift in lifts:
            with at(T + 1):
                assert "No space" in failed(lift)
    finally:
        os.replace = real
    assert (folder / "pauses.json").read_bytes() == before and events(folder) == rows, "a row for what did not happen"
    assert not list(folder.glob("*.part")), "Windows: a .part beside a missing file makes every read refuse"
    (folder / "events.jsonl").unlink()
    (folder / "events.jsonl").mkdir()
    for lift in lifts:
        with at(T + 1):
            assert "events.jsonl" in failed(lift)
    assert (folder / "pauses.json").read_bytes() == before, "a pause was lifted without a row"


def test_a_pause_and_its_row_go_together():
    _, folder = home()
    with (folder / "events.lock").open("w") as lock:
        scheduler.proc.lock(lock)
        writer = threading.Thread(target=scheduler.pause_for_exit, args=(folder, "demo", 11, "isolation failed"))
        writer.start()
        deadline = time.monotonic() + 60
        while not (folder / "pauses.json").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.5)
        assert held(folder, "demo") == ("isolation", None) and events(folder) == []
        with (folder / "workers.lock").open("w") as other:  # which a lift needs, so its row comes after the pause's
            assert not scheduler.proc.try_lock(other), "a lift could come between a pause and its row"
    writer.join(60)
    assert [r["type"] for r in events(folder)] == ["pause"]


def test_a_pause_stands_even_when_its_row_cannot_be_written():
    _, folder = home()
    (folder / "events.jsonl").mkdir()
    assert "events.jsonl" in failed(lambda: scheduler.pause_for_exit(folder, "demo", 11, "isolation failed"))
    assert held(folder, "other") == ("isolation", None)


def test_usage_and_a_missing_home():
    top, _ = home()
    for args in (["go"], ["status", "demo"], ["resume", "demo", "other"], ["resume", "../demo"]):
        res = cli(top, *args)
        assert res.returncode == 1 and "Usage" in res.stderr, (args, res.stderr)
    res = cli(top / "nowhere", "resume")
    assert res.returncode == 1 and "no factory home" in res.stderr and not (top / "nowhere").exists(), res.stderr


# ---- Slice 4a: the central settings ----

DEFAULTS = {"enabled": False, "max_jobs": 1, "max_jobs_per_project": 1, "lease_seconds": 300, "host_cpus": None,
            "host_memory_mb": None, "containers_per_job": 4, "max_reclaims": 2, "max_failed_dispatches": 5}


def test_the_settings_and_their_defaults():
    assert scheduler.scheduler_settings({}) == scheduler.scheduler_settings({"scheduler": {}}) == DEFAULTS
    three = {"enabled": True, "max_jobs": 3, "host_cpus": 24.5, "host_memory_mb": 49152, "max_reclaims": 0}
    assert scheduler.scheduler_settings({"runner": "docker", "scheduler": three}) == {**DEFAULTS, **three}


def test_an_invalid_scheduler_block_refuses_and_names_the_key():
    nan = float("nan")
    for block in ([], "on", None, 1, True):
        assert "central scheduler" in refused(scheduler.scheduler_settings, {"scheduler": block}), block
    for key, values in {
            "enabled": (1, "true", None), "max_jobs": (0, 11, -1, "2", 1.0, True, None, nan),
            "max_jobs_per_project": (0, 2, 3, "1", True, None),
            "lease_seconds": (0, 59, 3601, "300", -5, 1e9, 300.0, nan),
            "host_cpus": (0, -1, "8", None, nan, float("inf"), True, 10 ** 400),
            "host_memory_mb": (0, -1, "8", None, nan, True), "containers_per_job": (0, 17, "4", 4.0, None),
            "max_reclaims": (-1, 6, "2", None, True), "max_failed_dispatches": (0, 21, "5", None),
            "max_job": (1,)}.items():
        for value in values:
            central = {"runner": "docker", "scheduler": {key: value}}
            assert f"central scheduler.{key}:" in refused(scheduler.scheduler_settings, central), (key, value)


def test_more_than_one_job_needs_docker_and_the_host_numbers():
    two = {"max_jobs": 2, "host_cpus": 16, "host_memory_mb": 32768}
    assert scheduler.scheduler_settings({"runner": "docker", "scheduler": two})["max_jobs"] == 2
    for central in ({"scheduler": two}, {"runner": "local", "scheduler": two}):
        why = refused(scheduler.scheduler_settings, central)
        assert "central scheduler.max_jobs" in why and "docker" in why, why
    for gone in ("host_cpus", "host_memory_mb"):
        block = {k: v for k, v in two.items() if k != gone}
        said = refused(scheduler.scheduler_settings, {"runner": "docker", "scheduler": block})
        assert f"central scheduler.{gone}" in said, said
    assert "runner" in refused(scheduler.scheduler_settings, {"runner": "podman"})  # every script would exit on it


def test_a_project_cannot_set_the_scheduler_block():
    top, _ = home()
    path = top / "projects" / "demo" / "config.json"
    path.write_text("{}")
    assert scheduler.project_config(top, "demo") == {}
    for text, said in (('{"scheduler": {"max_jobs": 1}}', "a project's config.json cannot set it"),
                       ("{", "not valid JSON"),
                       ('{"scheduler": null}', "cannot set it"), ("[]", "must be a JSON object"),
                       ('{"schedule": {"windows": [{}]}}', "schedule.windows"), ("[" * 200_000, "demo")):
        path.write_text(text)
        assert said in refused(scheduler.project_config, top, "demo"), text[:40]


def test_no_job_container_sees_the_scheduler_or_the_claims():
    top, _ = home()
    loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
    launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
    real = os.environ.get("FACTORY_HOME")
    os.environ["FACTORY_HOME"] = str(top)
    try:
        loader.exec_module(launcher)
        for role in launcher.ROLES:
            command = launcher.proc.git_command(role, "001-x", "main", "") if role in launcher.GIT else ["true"]
            req = {"project": "demo", "job": "001-x", "role": role, "command": command, "env": {}}
            args, _, companions = launcher.plan(req)
            found = [a.partition("volume-subpath=")[2].partition(",")[0].split("/")
                     for a in sum(companions, args) if a.startswith("type=")]
            assert found and all(f[0] == "demo" and f[1] not in ("jobs", ".scheduler") for f in found), (role, found)
            for name in ({"project": ".scheduler"}, {"job": "../jobs/claims"}):
                try:
                    launcher.plan({**req, **name})
                    raise AssertionError(f"{role}: {name} was not refused")
                except launcher.Refused:
                    pass
    finally:
        os.environ.pop("FACTORY_HOME")
        if real is not None:
            os.environ["FACTORY_HOME"] = real


def test_nothing_starts_until_the_operator_turns_it_on():
    top, folder = home()
    for central in (None, {}, {"scheduler": {"enabled": False}}, {"scheduler": {"max_jobs": 1}}):
        if central is not None:
            put(top, "config.json", central)
        res = cli(top)
        assert res.returncode == 1 and "scheduler.enabled" in res.stderr, res.stdout + res.stderr
    put(top, "config.json", {"scheduler": {"enabled": True, "max_jobs": 11}})
    assert "scheduler.max_jobs" in cli(top).stderr
    for text in ("{", "[" * 100_000, '{"a":' * 100_000):
        put(top, "config.json", text)
        res = cli(top)
        assert res.returncode == 1 and "config.json" in res.stderr and "Traceback" not in res.stderr, res.stderr[-300:]
        assert res.stderr.startswith("scheduler: ") and len(res.stderr.splitlines()) == 1, res.stderr[-300:]
    assert sorted(p.name for p in folder.iterdir()) == ["scheduler.lock"], "a refused start left something behind"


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


def test_what_cannot_be_added_up_does_not_fit():
    job, nan = {"cpus": 8, "memory_mb": 16384}, float("nan")
    for host in ({"host_cpus": nan, "host_memory_mb": 40000}, {"host_cpus": 24, "host_memory_mb": nan}):
        ok, why = scheduler.fits([], job, host)
        assert not ok and "nan" in why, (host, why)
    for bad in ({**job, "cpus": nan}, {**job, "cpus": 10 ** 400}, {**job, "memory_mb": -1}, {"cpus": 8}, None):
        for running, candidate in (([job], bad), ([bad], {"cpus": 0.5, "memory_mb": 1})):
            for host in (HOST, {"max_jobs": 1}):
                ok, why = scheduler.fits(running, candidate, host)
                assert not ok and why, (bad, host)


def test_without_host_numbers_only_one_job_runs():
    job = {"cpus": 8, "memory_mb": 16384}
    for settings in ({"max_jobs": 1}, {"max_jobs": 1, "host_cpus": None, "host_memory_mb": 99999}):
        assert scheduler.fits([], job, settings) == (True, "")
        ok, why = scheduler.fits([job], job, settings)
        assert not ok and "host_cpus is not set" in why, why


# ---- Slice 6: budget and quota admission, and pauses ----

T, MIDNIGHT = 1_700_000_000, 1_700_006_400  # 2023-11-14T22:13:20Z, and the 00:00 UTC after it
ROOM = {"today_usd": 20, "job_usd": None, "stage_usd": 5, "daily_spent": False, "held_by_reservations": False,
        "over_quota": False, "quota_until": None}  # what `run --room` prints


@contextmanager
def at(t):
    real, scheduler.now = scheduler.now, lambda: t
    try:
        yield
    finally:
        scheduler.now = real


def held(folder, project):
    """(kind, until) of the pause that holds a project, or None."""
    p = scheduler.paused(folder, project)
    return p and (p["kind"], p["until"])


def after_exit(code, until=None):
    """A fresh home whose demo worker exited with a code at T, as (home, folder)."""
    top, folder = home()
    with at(T):
        scheduler.pause_for_exit(folder, "demo", code, f"exit {code}", until)
    return top, folder


def test_a_spent_daily_budget_pauses_one_project_until_midnight_utc():
    _, folder = after_exit(3)
    with at(MIDNIGHT - 1):
        assert held(folder, "demo") == ("daily", MIDNIGHT) and held(folder, "other") is None
    with at(MIDNIGHT):
        assert held(folder, "demo") is None
        scheduler.pause_for_exit(folder, "demo", 3, "spent again")
        assert held(folder, "demo") == ("daily", MIDNIGHT + 86400)
    assert [(r["type"], r["project"], r["kind"], r["until"], r["why"]) for r in events(folder)] == [
        ("pause", "demo", "daily", MIDNIGHT, "exit 3"), ("pause", "demo", "daily", MIDNIGHT + 86400, "spent again")]


def test_room_held_by_running_stages_pauses_only_until_it_is_settled():
    _, folder = after_exit(9)
    with at(T + 15):
        assert held(folder, "demo") == ("daily-held", MIDNIGHT) and held(folder, "other") is None
        assert "exit 9" in scheduler.admission(folder, "demo", {**ROOM, "held_by_reservations": True}, False)
        assert held(folder, "demo") == ("daily-held", MIDNIGHT)
        assert scheduler.admission(folder, "demo", ROOM, False) is None  # settled
        assert held(folder, "demo") is None
    assert [(r["type"], r["kind"], r["why"]) for r in events(folder)] == [
        ("pause", "daily-held", "exit 9"), ("resume", "daily-held", "the running stages have settled")]
    _, folder = after_exit(9)
    with at(MIDNIGHT):  # never later than the next day
        assert held(folder, "demo") is None


def test_a_quota_halt_pauses_every_project_until_the_reset():
    _, folder = after_exit(4, until=T + 9000)
    with at(T + 8999):
        assert held(folder, "demo") == held(folder, "other") == ("quota", T + 9000)
        assert "exit 4" in scheduler.admission(folder, "other", ROOM, False)
    with at(T + 9000):
        assert held(folder, "demo") is None and held(folder, "other") is None
    for unknown in (None, T, T - 5, float("nan"), "2023-11-15T00:00:00Z", True, 10 ** 400):  # no reset time: 30 minutes
        _, folder = after_exit(4, until=unknown)
        with at(T + 1799):
            assert held(folder, "other") == ("quota", T + 1800), unknown


def test_ci_down_pauses_one_project_for_ten_minutes():
    _, folder = after_exit(8)
    with at(T + 599):
        assert held(folder, "demo") == ("ci", T + 600) and held(folder, "other") is None
    with at(T + 600):
        assert held(folder, "demo") is None


def test_two_projects_wait_for_the_same_reason():
    for code in (3, 8):
        _, folder = after_exit(code)
        with at(T + 1):
            demo = held(folder, "demo")
            scheduler.pause_for_exit(folder, "other", code, "other's own")
            assert demo and held(folder, "demo") == demo and held(folder, "other"), code
            assert [r["project"] for r in events(folder)] == ["demo", "other"]


def test_a_failed_isolation_check_holds_every_project_until_resume():
    _, folder = after_exit(11)
    with at(T + 10 * 365 * 86400):
        assert held(folder, "demo") == held(folder, "other") == ("isolation", None)
        scheduler.drop_expired(folder)
        scheduler.pause_for_exit(folder, "demo", 4, "quota", T + 11 * 365 * 86400)  # never replaced by one that ends
        assert held(folder, "other") == ("isolation", None)
        assert "still paused: quota" in scheduler.resume(folder)
        assert held(folder, "demo") == held(folder, "other") == ("quota", T + 11 * 365 * 86400)
        assert "still" not in scheduler.resume(folder)
        assert held(folder, "demo") is None and held(folder, "other") is None


def test_a_pause_of_one_kind_never_hides_another():
    for codes in ((11, 4), (4, 11)):
        top, folder = home()
        with at(T):
            for code in codes:
                scheduler.pause_for_exit(folder, "demo", code, f"exit {code}", T + 9000)
            assert held(folder, "other") == ("isolation", None)
            assert [(r["type"], r["project"], r["why"]) for r in events(folder)] == [
                ("pause", None, f"exit {code}") for code in codes]
            assert "isolation" in cli(top, "status").stdout
            scheduler.resume(folder)
            assert held(folder, "other") == ("quota", T + 9000)
            assert "exit 4" in scheduler.admission(folder, "demo", ROOM, False)
            scheduler.pause_for_exit(folder, "demo", 11, "exit 11")
        with at(T + 9000):
            scheduler.drop_expired(folder)
            assert held(folder, "other") == ("isolation", None)
            scheduler.resume(folder)
            assert scheduler.read(folder, "pauses.json") == {}
    _, folder = after_exit(8)
    with at(T):
        for code in (3, 9, 4):
            scheduler.pause_for_exit(folder, "demo", code, f"exit {code}", T + 900)
        assert "exit 4" in scheduler.admission(folder, "demo", ROOM, False)  # lifts the daily-held one, and only that
    with at(T + 900):
        assert held(folder, "demo") == ("daily", MIDNIGHT)
    with at(T + 1):
        scheduler.resume(folder, "demo")
        scheduler.resume(folder)
        assert held(folder, "demo") == ("ci", T + 600)


def test_a_pause_does_not_depend_on_its_reason():
    for why in (123, ["x"], {"a": 1}, b"x", "", None):
        for code, kind in ((11, "isolation"), (4, "quota")):
            _, folder = home()
            with at(T):
                scheduler.pause_for_exit(folder, "demo", code, why)
                assert held(folder, "other")[0] == kind and f"exited with {code}" in events(folder)[0]["why"], why


def test_other_exits_pause_nothing():
    for code in (0, 1, 2, 5, 6, 7, 10, -9):
        _, folder = after_exit(code)
        assert not (folder / "pauses.json").exists() and events(folder) == [], code


def test_every_pause_survives_a_restart():
    top, folder = home()
    with at(T):
        scheduler.pause_for_exit(folder, "demo", 3, "spent")
        scheduler.pause_for_exit(folder, "other", 8, "ci")
        scheduler.pause_for_exit(folder, "other", 11, "")  # a worker that gave no reason still pauses
    kept = json.loads((folder / "pauses.json").read_text(encoding="utf-8"))
    assert {k: p["kind"] for k, p in kept.items()} == {"demo": "daily", "other": "ci", "all": "isolation"}
    with scheduler.started(top) as again, at(T + 1):
        assert scheduler.read(again, "pauses.json") == kept
        assert held(again, "demo") == ("isolation", None)


def test_a_pause_is_never_shortened():
    _, folder = after_exit(3)
    with at(T + 1):
        scheduler.pause_for_exit(folder, "demo", 8, "ci")  # ten minutes inside a pause until midnight
        assert held(folder, "demo") == ("daily", MIDNIGHT)
    _, folder = after_exit(8)
    with at(T + 1):  # daily-held lifts as soon as the room is back, so it never stands in for a pause that does not
        scheduler.pause_for_exit(folder, "demo", 9, "held")
        assert held(folder, "demo") == ("ci", T + 600)
        assert "exit 8" in scheduler.admission(folder, "demo", ROOM, False)
    with at(T + 600):  # that pause is over: the new one counts
        scheduler.pause_for_exit(folder, "demo", 9, "held")
        assert held(folder, "demo") == ("daily-held", MIDNIGHT)
        scheduler.pause_for_exit(folder, "demo", 8, "ci")
        assert held(folder, "demo") == ("ci", T + 1200)
    _, folder = after_exit(4, until=T + 9000)
    with at(T + 1):
        scheduler.pause_for_exit(folder, "other", 4, "no reading")  # 30 minutes, inside the one until the reset
        assert held(folder, "demo") == ("quota", T + 9000) and len(events(folder)) == 1
        scheduler.pause_for_exit(folder, "other", 4, "a later reset", T + 9001)
        assert held(folder, "demo") == ("quota", T + 9001) and len(events(folder)) == 2
        assert len(scheduler.read(folder, "pauses.json")) == 1
    for code in (11, 3):  # the same exit again ends no later: one pause, one row, the first reason
        _, folder = after_exit(code)
        with at(T + 1):
            scheduler.pause_for_exit(folder, "demo", code, "again")
            assert scheduler.paused(folder, "demo")["why"] == f"exit {code}" and len(events(folder)) == 1


def test_expired_pauses_are_dropped():
    _, folder = after_exit(8)
    with at(T):
        scheduler.pause_for_exit(folder, "other", 3, "spent")
    with at(T + 600):
        scheduler.drop_expired(folder)
    assert list(scheduler.read(folder, "pauses.json")) == ["other"]


def test_a_project_without_room_for_a_stage_is_not_dispatched_and_others_are():
    _, folder = home()
    with at(T):
        why = scheduler.admission(folder, "demo", {**ROOM, "today_usd": 4.99}, False)
        assert "$4.99" in why and "$5.00" in why, why
        assert scheduler.admission(folder, "demo", {**ROOM, "today_usd": 5}, False) is None
        assert scheduler.admission(folder, "other", ROOM, False) is None
        assert scheduler.admission(folder, "other", {**ROOM, "today_usd": None}, False) is None  # no daily budget
        # The job's own room counts for a job that has begun; above 0 is enough.
        assert "job" in scheduler.admission(folder, "other", {**ROOM, "job_usd": 0}, True)
        assert scheduler.admission(folder, "other", {**ROOM, "job_usd": 0.01}, True) is None
        assert scheduler.admission(folder, "other", {**ROOM, "job_usd": 0}, False) is None
        assert scheduler.admission(folder, "other", ROOM, True) is None  # no job budget
    assert not (folder / "pauses.json").exists(), "too little room for one stage is not a pause"


def test_admission_pauses_as_the_exit_would():
    for flag, project, want in (("daily_spent", "demo", ("daily", MIDNIGHT)),
                                ("held_by_reservations", "demo", ("daily-held", MIDNIGHT)),
                                ("over_quota", "all", ("quota", T + 900))):
        _, folder = home()
        with at(T):
            assert scheduler.admission(folder, "demo", {**ROOM, flag: True, "quota_until": T + 900}, False), flag
            assert held(folder, "demo") == want
            assert held(folder, "other") == (want if project == "all" else None)
    _, folder = home()
    with at(T):  # the widest one wins
        scheduler.admission(folder, "demo", {**ROOM, "daily_spent": True, "over_quota": True}, False)
        assert held(folder, "other") == ("quota", T + 1800)


def test_an_answer_admission_cannot_read_refuses():
    _, folder = home()
    cases = [None, [], {}, *({k: v for k, v in ROOM.items() if k != gone} for gone in ROOM),
             {**ROOM, "today_usd": float("nan")}, {**ROOM, "today_usd": "20"}, {**ROOM, "stage_usd": 0},
             {**ROOM, "stage_usd": None}, {**ROOM, "job_usd": True}, {**ROOM, "daily_spent": 0},
             {**ROOM, "over_quota": None}, {**ROOM, "quota_until": "soon"}]
    with at(T):
        for room in cases:
            assert "run --room" in scheduler.admission(folder, "demo", room, False), room
    assert not (folder / "pauses.json").exists() and events(folder) == []


RESERVER = """
import importlib.machinery as m, importlib.util as u, json, sys, time
from pathlib import Path
bin, job_id, daily, ready = sys.argv[1], sys.argv[2], float(sys.argv[3]), Path(sys.argv[4])
sys.path.insert(0, bin)
loader = m.SourceFileLoader("run", bin + "/run")
run = u.module_from_spec(u.spec_from_loader("run", loader)); loader.exec_module(run)
run.STAGE_BUDGET, run.DAILY_BUDGET, run.CENTRAL_JOB_BUDGET, run.today = 0.7, daily, None, lambda: "2026-01-01"
ready.touch()
end = time.time() + 120
while not (ready.parent / "go").exists() and time.time() < end: time.sleep(0.001)
granted, why = [], "room left"
try:
    while (got := run.reserve({"id": job_id, "budget_usd": 10}, "builder"))[0]:
        granted.append(got[1])
        if len(granted) % 2:  # every other attempt ends, at its whole cap: its reservation becomes a usage row
            with run.budget_lock() as held:
                with (run.JOBS / job_id / "usage.jsonl").open("a") as f:
                    f.write(json.dumps({"agent": "builder", "cost_usd": got[1], "day": run.today()}) + "\\n")
                del held[got[0]]
                run.save(held)
        time.sleep(0.02)
    why = got[1]
except run.Halt as e:
    why = str(e)
print(json.dumps([round(sum(granted), 2), why]))
"""


def reserve_at_once(job_ids, daily):
    """Three workers reserving in a loop until each is refused: the dollars each was granted. Nothing is given back,
    so their sum is also the most that was ever spent and held."""
    top, _ = home()
    (top / "projects" / "demo" / "config.json").write_bytes((BIN.parent / "config.json").read_bytes())
    jobs = top / "work" / "demo" / "jobs"
    for job_id in job_ids:
        (jobs / job_id).mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "FACTORY_HOME": str(top), "FACTORY_PROJECT": "demo"}
    ready = [top / f"ready-{k}" for k in range(len(job_ids))]
    workers = [subprocess.Popen([sys.executable, "-X", "utf8", "-c", RESERVER, str(BIN), job_id, str(daily), str(r)],
                                env=env, stdout=subprocess.PIPE, text=True) for job_id, r in zip(job_ids, ready)]
    deadline = time.monotonic() + 90
    while not all(r.exists() for r in ready) and time.monotonic() < deadline:
        time.sleep(0.05)
    (top / "go").touch()
    out = [w.communicate(timeout=90)[0] for w in workers]
    assert [w.returncode for w in workers] == [0, 0, 0], out
    said = [json.loads(o) for o in out]
    assert all("budget" in why for _, why in said), said  # each stopped because a budget was full
    return [usd for usd, _ in said]


def test_concurrent_reservations_never_pass_the_budget():
    three = reserve_at_once(["001-a", "002-b", "003-c"], 20)
    assert round(sum(three), 2) == 20 and max(three) <= 10, three  # the daily budget, exactly full
    same = reserve_at_once(["001-a"] * 3, 20)
    assert round(sum(same), 2) == 10, same  # the job's own


# ---- Slice 8a: schedule windows, in UTC ----


def window(start, end):
    (start_day, start), (end_day, end) = start.split(), end.split()
    return {"start_day": start_day, "start": start, "end_day": end_day, "end": end}


def utc(day, clock, tz=timezone.utc):
    """That weekday and time in the week of Monday 2026-12-21."""
    k = ("mon", "tue", "wed", "thu", "fri", "sat", "sun").index(day)
    return datetime.fromisoformat(f"2026-12-{21 + k}T{clock}").replace(tzinfo=tz)


def open_at(windows, *times):
    return [scheduler.in_window(windows, utc(*t.split())) for t in times]


def test_a_window_runs_from_its_start_up_to_its_end():
    day = [window("tue 01:00", "tue 06:30")]
    assert open_at(day, "tue 01:00", "tue 06:29:59") == [True, True]
    assert open_at(day, "tue 00:59:59", "tue 06:30", "wed 02:00", "mon 02:00") == [False] * 4


def test_a_window_across_midnight():
    night = [window("wed 22:00", "thu 05:00")]
    assert open_at(night, "wed 22:00", "wed 23:59:59", "thu 00:00", "thu 04:59") == [True] * 4
    assert open_at(night, "wed 21:59", "thu 05:00", "thu 22:00", "wed 04:00") == [False] * 4


def test_a_window_across_the_week_end():
    weekend = [window("fri 22:00", "mon 05:00")]
    assert open_at(weekend, "fri 22:00", "sat 12:00", "sun 23:59:59", "mon 00:00", "mon 04:59") == [True] * 5
    assert open_at(weekend, "fri 21:59", "mon 05:00", "wed 12:00") == [False] * 3
    most = [window("tue 09:00", "tue 08:00")]  # all week but one hour
    assert open_at(most, "tue 07:59", "tue 08:00", "tue 08:59", "tue 09:00", "sun 12:00") == [
        True, False, False, True, True]


def test_any_window_opens_and_none_never_does():
    two = [window("mon 01:00", "mon 02:00"), window("sat 00:00", "sun 23:59")]
    assert open_at(two, "mon 01:30", "sat 12:00", "tue 12:00", "sun 23:59") == [True, True, False, False]
    # As proc.schedule_open: an empty list, or one that is not valid, is never open.
    assert open_at([], "sat 12:00") == [False]
    for bad in (None, {}, [{}], [window("sat 25:00", "sun 05:00")], [window("sat 01:00", "sat 01:00")]):
        assert open_at(bad, "sat 02:00") == [False], bad


def test_the_time_zone_of_the_clock_does_not_matter():
    weekend = [window("fri 22:00", "mon 05:00")]
    east, west = timezone(timedelta(hours=5, minutes=30)), timezone(timedelta(hours=-8))
    assert scheduler.in_window(weekend, utc("sat", "03:30", east))  # fri 22:00 UTC
    assert not scheduler.in_window(weekend, utc("sat", "03:29", east))
    assert not scheduler.in_window(weekend, utc("sun", "21:00", west))  # mon 05:00 UTC


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
