"""Check scripts/test.sh's overall time limit, FACTORY_TEST_TIMEOUT_MINUTES (RM-004): past it the running test file
and every process it started are killed, the last stderr line names the limit and the file, and the script exits
124; a run inside the limit gives the same output and exit code as before; a value that is not a whole number of
minutes is refused with exit 2 before any test runs. On POSIX, a SIGKILL of the script's process group (how the gate
stops a local run) takes the running test files with it. Runs copies of the real scripts/test.sh against stand-in test
files in a temporary tree. The two timeout cases wait a real minute each, side by side.

Run from anywhere: python scripts/test_test_timeout.py
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory" / "bin"))
import proc  # noqa: E402

TIMEOUT_LINE = "test.sh: TIMEOUT after 1 min (FACTORY_TEST_TIMEOUT_MINUTES) while running {}"
# Starts two children that keep appending to a file, one Python and one through bash, then sleeps far past the limit.
# They append because a rewrite truncates first: a kill between the truncate and the write left an empty file, which
# reads as a child that never ran.
SLEEPER = (
    "import os, subprocess, sys, time\n"
    "from pathlib import Path\n"
    "here = Path(__file__).resolve().parent\n"
    "tick = 'import sys, time\\nwhile True:\\n"
    "    with open(sys.argv[1], \\'a\\') as f:\\n        f.write(\\'.\\')\\n    time.sleep(0.1)\\n'\n"
    "subprocess.Popen([sys.executable, '-c', tick, str(here / 'py.tick')])\n"
    "subprocess.Popen([os.environ['TEST_BASH'], '-c', 'while :; do printf . >> \"$1\"; sleep 0.1; done',"
    " 'tick', (here / 'sh.tick').as_posix()])\n"
    "time.sleep(600)\n"
)
# SLEEPER, but the test itself ticks too, it leaves its process group id for the cleanup, and all three ignore SIGTERM.
KILLED = "import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n" + SLEEPER.replace("time.sleep(600)\n", (
    "Path(__file__).with_suffix('.pgid').write_text(str(os.getpgrp()))\n"
    "while True:\n    with open(here / 'main.tick', 'a') as f:\n        f.write('.')\n    time.sleep(0.1)\n"))
MARKER = "from pathlib import Path\nPath(__file__).with_suffix('.ran').write_text('ran')\nprint('ran')\n"


def tree(files):
    tmp = Path(tempfile.mkdtemp(prefix="test-timeout-"))
    (tmp / "scripts").mkdir()
    (tmp / "factory").mkdir()
    shutil.copy(ROOT / "scripts" / "test.sh", tmp / "scripts" / "test.sh")
    for name, body in files.items():
        (tmp / name).write_text(body, encoding="utf-8", newline="\n")
    return tmp


def sh_env(limit=None, **env):
    base = {k: v for k, v in os.environ.items()
            if k not in ("FACTORY_TEST_PART", "FACTORY_TEST_TIMEOUT_MINUTES", "FACTORY_TEST_JOBS")}
    # one file at a time unless a test asks for more: these cases pin the serial loop's exact output
    return {**base, "TEST_BASH": proc.bash(), "FACTORY_TEST_JOBS": "1", **env,
            **({} if limit is None else {"FACTORY_TEST_TIMEOUT_MINUTES": limit})}


def run_sh(tmp, *args, limit=None, **env):
    return subprocess.run([proc.bash(), "scripts/test.sh", *args], cwd=tmp, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, env=sh_env(limit, **env), timeout=300)


def assert_timed_out(r, tmp, file, named=None):
    assert r.returncode == 124, (r.returncode, r.stdout, r.stderr)
    assert r.stderr.splitlines()[-1] == TIMEOUT_LINE.format(named or file), r.stderr
    assert "test.sh: FAILED" not in r.stderr + r.stdout, r.stderr
    assert "all test files passed" not in r.stdout, r.stdout
    folder = tmp / Path(file).parent
    started = {n: (folder / n).stat().st_size for n in ("py.tick", "sh.tick")}
    assert all(started.values()), f"the stand-in's children never ran: {started}"
    time.sleep(2)
    after = {n: (folder / n).stat().st_size for n in ("py.tick", "sh.tick")}
    assert after == started, f"a child of {file} outlived the timeout: {started} -> {after}"


def test_a_run_past_the_limit_is_stopped_in_the_loop_and_on_the_engine_path():
    loop = tree({"scripts/test_a_sleeps.py": SLEEPER, "scripts/test_b_later.py": MARKER})
    engine = tree({"factory/test_run.py": SLEEPER})
    # two workers, both busy with a sleeper (the biggest files start first), so the marker never gets a slot
    parallel = tree({"scripts/test_a_sleeps.py": SLEEPER, "factory/test_c_sleeps.py": SLEEPER,
                     "scripts/test_b_later.py": MARKER})
    results = {}
    runs = {"loop": lambda: run_sh(loop, "others", limit="1"),
            "engine": lambda: run_sh(engine, limit="1", FACTORY_TEST_PART="ordered"),
            "parallel": lambda: run_sh(parallel, "others", limit="1", FACTORY_TEST_JOBS="2")}
    threads = [threading.Thread(target=lambda k=k, f=f: results.__setitem__(k, f())) for k, f in runs.items()]
    try:
        print("waiting about a minute for three runs to pass a 1-minute FACTORY_TEST_TIMEOUT_MINUTES", flush=True)
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert set(results) == set(runs), results
        assert_timed_out(results["loop"], loop, "scripts/test_a_sleeps.py")
        assert results["loop"].stdout.startswith("== scripts/test_a_sleeps.py\n"), results["loop"].stdout
        assert "== scripts/test_b_later.py" not in results["loop"].stdout, results["loop"].stdout
        assert not (loop / "scripts" / "test_b_later.ran").exists(), "a test file started after the timeout"
        assert_timed_out(results["engine"], engine, "factory/test_run.py")
        assert results["engine"].stdout == "== factory/test_run.py (ordered)\n", results["engine"].stdout
        both = "factory/test_c_sleeps.py scripts/test_a_sleeps.py"
        for file in both.split():
            assert_timed_out(results["parallel"], parallel, file, named=both)
            assert f"== {file}\n" in results["parallel"].stdout, results["parallel"].stdout
        assert "== scripts/test_b_later.py" not in results["parallel"].stdout, results["parallel"].stdout
        assert not (parallel / "scripts" / "test_b_later.ran").exists(), "a parallel file started after the timeout"
    finally:
        shutil.rmtree(loop, ignore_errors=True)
        shutil.rmtree(engine, ignore_errors=True)
        shutil.rmtree(parallel, ignore_errors=True)


def test_a_limit_reached_between_files_fails_the_parallel_run():
    # The running files pass, then the limit is reached before the next ones start: they never run, so it must not pass.
    # The script's clock jumps an hour once a big file (they start first) has run; the workers' own clock does not.
    big = MARKER + "#" * 200 + "\n"
    tmp = tree({"scripts/test_a_big.py": big, "scripts/test_b_big.py": big,
                "scripts/test_c_queued.py": MARKER, "factory/test_d_queued.py": MARKER})
    (tmp / "clock.sh").write_text(
        "printf() {\n"
        "  if [[ $1 == -v && $3 == '%(%s)T' && ( -e scripts/test_a_big.ran || -e scripts/test_b_big.ran ) ]]; then\n"
        "    local t; builtin printf -v t '%(%s)T' -1; builtin printf -v \"$2\" %s $((t + 3600))\n"
        "  else builtin printf \"$@\"; fi\n"
        "}\n", encoding="utf-8", newline="\n")
    try:
        r = run_sh(tmp, "others", limit="1", FACTORY_TEST_JOBS="2", BASH_ENV=(tmp / "clock.sh").as_posix())
        assert (tmp / "scripts" / "test_a_big.ran").exists() and (tmp / "scripts" / "test_b_big.ran").exists(), r
        for name in ("scripts/test_c_queued", "factory/test_d_queued"):
            assert not (tmp / f"{name}.ran").exists(), (name, r)
        assert r.returncode == 124, r
        assert r.stderr.splitlines()[-1] == TIMEOUT_LINE.format("factory/test_d_queued.py scripts/test_c_queued.py"), r
        assert "all test files passed" not in r.stdout, r.stdout
    finally:
        shutil.rmtree(tmp)


def test_a_fast_passing_run_is_unchanged_and_returns_at_once():
    tmp = tree({"scripts/test_a.py": "print('a')\n", "factory/test_b.py": "print('b')\n", "factory/test_run.py": MARKER})
    try:
        start = time.monotonic()
        r = run_sh(tmp, "others")
        took = time.monotonic() - start
        # as scripts/test.sh on origin/main prints for this tree
        assert (r.returncode, r.stdout, r.stderr) == (
            0, "== scripts/test_a.py\na\n== factory/test_b.py\nb\nall test files passed (others)\n", ""), r
        assert took < 20, f"the captured run took {took:.1f}s: something held its pipes open"
        assert not (tmp / "factory" / "test_run.ran").exists()
    finally:
        shutil.rmtree(tmp)


def test_a_failing_file_inside_the_limit_keeps_its_exit_code_and_failed_line():
    tmp = tree({"scripts/test_a.py": "print('a')\n", "scripts/test_b.py": "import sys\nprint('b')\nsys.exit(3)\n",
                "scripts/test_c.py": MARKER})
    try:
        r = run_sh(tmp)
        assert (r.returncode, r.stdout, r.stderr) == (
            3, "== scripts/test_a.py\na\n== scripts/test_b.py\nb\n", "test.sh: FAILED scripts/test_b.py (exit 3)\n"), r
        assert not (tmp / "scripts" / "test_c.ran").exists()
    finally:
        shutil.rmtree(tmp)


def test_no_limit_with_zero():
    tmp = tree({"scripts/test_a.py": "print('a')\n", "factory/test_run.py": "print('engine')\n"})
    try:
        r = run_sh(tmp, limit="0")
        assert (r.returncode, r.stdout, r.stderr) == (
            0, "== scripts/test_a.py\na\n== factory/test_run.py\nengine\nall test files passed (all)\n", ""), r
        r = run_sh(tmp, "engine-shard", "1/4", limit="0")
        assert (r.returncode, r.stdout) == (0, "== factory/test_run.py (shard 1/4)\nengine\nall test files passed "
                                               "(engine-shard 1/4)\n"), r
    finally:
        shutil.rmtree(tmp)


def test_a_bad_limit_is_refused_before_any_test():
    tmp = tree({"scripts/test_a.py": MARKER, "factory/test_run.py": MARKER})
    try:
        for bad in ("-1", "abc", "1.5"):
            for args, env in (((), {}), (("others",), {}), (("engine-ordered",), {}), ((), {"FACTORY_TEST_PART": "ordered"})):
                r = run_sh(tmp, *args, limit=bad, **env)
                assert r.returncode == 2, (bad, args, env, r)
                assert "FACTORY_TEST_TIMEOUT_MINUTES" in r.stderr and bad in r.stderr, r.stderr
                assert "== " not in r.stdout, r.stdout
        assert not list(tmp.rglob("*.ran")), "a test file ran with a bad limit"
    finally:
        shutil.rmtree(tmp)


def limiter_source():
    return (ROOT / "scripts" / "test.sh").read_text(encoding="utf-8").split("limiter='", 1)[1].split("\n'\n", 1)[0]


def test_a_child_started_during_the_kill_does_not_keep_the_caller_waiting():
    # Windows: taskkill /T missed a child forked mid-kill, which held the caller's pipes open (a CI hang). Calls the
    # inline limiter with a 3 s deadline on a stand-in that forks all the time; survivors would hold the pipes 20 s.
    forker = "while :; do sleep 0.05 & bash -c 'sleep 20' & sleep 0.02; done"
    started = time.time()
    r = subprocess.run([sys.executable, "-I", "-c", limiter_source(), str(int(started) + 3), proc.bash(), "-c", forker],
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    took = time.time() - started
    assert r.returncode == 124, (r.returncode, r.stderr)
    assert took < 15, f"the caller waited {took:.1f}s for EOF: a child outlived the kill"


def ticks(tmp):
    return {str(f.relative_to(tmp)): f.stat().st_size for f in tmp.rglob("*.tick")}


def kill_group(pgid):
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def clean_up(tmp):
    for f in tmp.rglob("*.pgid"):
        kill_group(int(f.read_text()))
    shutil.rmtree(tmp, ignore_errors=True)


def assert_dies_with_the_group(files, *args, **env):
    """SIGKILL the process group of a test.sh that runs every one of files; each one's own group must die too."""
    if proc.WINDOWS:
        return  # no process groups: the limiter's job object covers it
    tmp = tree(dict.fromkeys(files, KILLED))
    try:
        # the limit ends the stand-in, which is in a session of its own, if this test is killed itself
        sh = subprocess.Popen([proc.bash(), "scripts/test.sh", *args], cwd=tmp, env=sh_env("2", **env),
                              start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
        try:
            give_up = time.monotonic() + 60
            while len(ticks(tmp)) < 3 * len(files) or not all(ticks(tmp).values()):
                assert sh.poll() is None and time.monotonic() < give_up, (sh.returncode, ticks(tmp))
                time.sleep(0.1)
        finally:
            kill_group(sh.pid)
            sh.wait()
        give_up = time.monotonic() + 10
        # by their ticks, not by pid: a dead process stays visible where nothing reaps orphans (a container's PID 1)
        while True:
            before = ticks(tmp)
            time.sleep(1)
            if ticks(tmp) == before:
                break
            assert time.monotonic() < give_up, f"still running 10 s after the SIGKILL: {before} -> {ticks(tmp)}"
    finally:
        clean_up(tmp)


def test_a_sigkill_of_the_group_stops_the_running_test():
    assert_dies_with_the_group(["scripts/test_a.py"], "others")


def test_a_sigkill_of_the_group_stops_every_parallel_test():
    assert_dies_with_the_group(["scripts/test_a.py", "factory/test_b.py"], "others", FACTORY_TEST_JOBS="2")


def test_a_sigkill_of_the_group_stops_the_engine_suite():
    assert_dies_with_the_group(["factory/test_run.py"], FACTORY_TEST_PART="ordered")
    assert_dies_with_the_group(["factory/test_run.py"], "engine-shard", "1/4")


def test_a_process_left_behind_by_a_finished_test_is_not_killed():
    if proc.WINDOWS:
        return  # there the limiter's job object does kill it
    leaver = ("import os, subprocess\nfrom pathlib import Path\n"
              "Path(__file__).with_suffix('.pgid').write_text(str(os.getpgrp()))\n"
              "subprocess.Popen([os.environ['TEST_BASH'], '-c',"
              " 'for i in {1..300}; do printf . >> left.tick; sleep 0.1; done'],"
              " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n")
    tmp = tree({"scripts/test_a.py": leaver, "factory/test_b.py": "print('b')\n"})
    try:
        r = run_sh(tmp, "others")
        assert (r.returncode, r.stdout, r.stderr) == (
            0, "== scripts/test_a.py\n== factory/test_b.py\nb\nall test files passed (others)\n", ""), r
        time.sleep(1)
        before = ticks(tmp)
        time.sleep(1)
        assert before and ticks(tmp) != before, f"the process the test left behind was killed: {before}"
    finally:
        clean_up(tmp)


def test_a_second_ctrl_c_while_the_limiter_ends_changes_nothing():
    if proc.WINDOWS:
        return  # no watcher there
    limiter = limiter_source()
    slow = limiter.replace("{ read d ||", "{ read d && sleep 2 ||")  # a slow watcher, so the second one meets the wait
    assert slow != limiter
    p = subprocess.Popen([sys.executable, "-I", "-c", slow, "0", proc.bash(), "-c", "echo up; exec sleep 60"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    p.stdout.readline()
    for _ in range(2):
        time.sleep(0.5)
        p.send_signal(signal.SIGINT)
    _, err = p.communicate(timeout=30)
    assert (p.returncode, err) == (130, b""), (p.returncode, err)


def test_the_timeout_line_is_not_a_failed_line():
    line = TIMEOUT_LINE.format("scripts/test_a.py")
    assert not re.search(r"test\.sh: FAILED (\S+\.py) \(exit (\d+)\)", line)  # factory/bin/gate's FAILED
    assert not re.search(r"test\.sh: FAILED (\S+)", line)  # factory/bin/job's FAILED_FILE


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
