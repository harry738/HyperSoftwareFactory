"""`factory test-drive`: one job end to end in a throwaway home, and the operator's own home left alone.

Run from anywhere: python factory/test_test_drive.py
Needs git and bash. No GitHub access and no model calls.
"""

import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
from testgit import run_git  # noqa: E402

FACTORY = BIN / "factory"
TMP = Path(tempfile.mkdtemp(prefix="factory-test-drive-test-"))
REPO_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_GRAFT_FILE", "GIT_SHALLOW_FILE", "GIT_PREFIX",
    "GIT_IMPLICIT_WORK_TREE", "GIT_NAMESPACE", "GIT_SUPER_PREFIX",
    "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE",
)
CLEAN_ENV = {k: v for k, v in os.environ.items() if k not in REPO_ENV}


def real_home(path):
    """A factory home with one project in it, as an operator's would be."""
    (path / "projects" / "alpha").mkdir(parents=True)
    (path / "projects" / "alpha" / "config.json").write_text('{"repo": "your-org/project-alpha"}\n')
    (path / "config.json").write_text("{}\n")
    return path


def snapshot(path):
    return sorted((p.relative_to(path).as_posix(), p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
                  for p in path.rglob("*"))


def drive(**env_changes):
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_HOME"}
    env.update(env_changes)
    return subprocess.run([sys.executable, str(FACTORY), "test-drive"], env=env, capture_output=True, text=True, timeout=600)


def test_refuses_a_real_factory_home():
    home = real_home(TMP / "refused")
    before = snapshot(home)
    res = drive(FACTORY_HOME=str(home))
    assert res.returncode != 0 and "unset FACTORY_HOME" in res.stderr, res.stdout + res.stderr
    assert "throwaway home" not in res.stdout, "it made a home before refusing"
    assert snapshot(home) == before


def test_refuses_each_factory_home_marker_alone():
    for marker in ("projects", "config.json", "work"):
        home = TMP / f"marker-{marker}"
        home.mkdir()
        (home / marker).mkdir() if marker != "config.json" else (home / marker).write_text("{}\n")
        before = snapshot(home)
        res = drive(FACTORY_HOME=str(home))
        assert res.returncode != 0 and "unset FACTORY_HOME" in res.stderr, (marker, res.stdout + res.stderr)
        assert snapshot(home) == before, marker


def test_an_empty_factory_home_is_allowed_and_left_empty():
    home = TMP / "empty-home"
    home.mkdir()
    res = drive(FACTORY_HOME=str(home))
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    assert list(home.iterdir()) == []


def test_seeding_ignores_global_hooks_and_signing():
    hooks, cfg = TMP / "hooks", TMP / "signing.gitconfig"
    hooks.mkdir()
    for hook in ("pre-commit", "commit-msg", "pre-push"):
        (hooks / hook).write_text("#!/bin/sh\nexit 1\n", newline="\n")
    cfg.write_text(f"[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = no-such-gpg\n[core]\n\thooksPath = {hooks.as_posix()}\n")
    res = drive(GIT_CONFIG_GLOBAL=str(cfg))
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    made = Path(re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1))
    log = subprocess.run(["git", "-C", str(made / "origin.git"), "log", "--format=%s", "main"],
                         env=CLEAN_ENV, capture_output=True, text=True)
    assert log.stdout.strip() == "seed", log.stdout + log.stderr
    job = json.loads(next((made / "home" / "work" / "demo" / "jobs").glob("001-*/job.json")).read_text())
    assert job["stage"] == "needs-human" and job["pr"] == 10, job


def test_a_seeding_failure_names_the_home_without_a_traceback():
    cfg = TMP / "broken.gitconfig"
    cfg.write_text("[this is not valid\n")
    res = drive(GIT_CONFIG_GLOBAL=str(cfg))
    made = re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1)
    assert res.returncode != 0 and "seeding the demo repo failed" in res.stderr and f"the home is in {made}" in res.stderr, res.stderr
    assert "Traceback" not in res.stderr, res.stderr


def test_runs_one_job_and_leaves_the_default_home_alone():
    user, scratch = TMP / "user", TMP / "scratch"
    scratch.mkdir()
    home = real_home(user / "factory-home")  # FACTORY_HOME unset: ~/factory-home is the operator's home
    before = snapshot(home)
    res = drive(HOME=str(user), USERPROFILE=str(user), TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch),
                FAKE_FAIL="builder")  # a stray stand-in switch must not leak in
    assert res.returncode == 0, res.stdout + res.stderr
    made = Path(re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1))
    assert made.parent == scratch and made.is_dir(), made  # a new temporary folder, kept afterwards
    job = json.loads(next((made / "home" / "work" / "demo" / "jobs").glob("001-*/job.json")).read_text())
    assert job["stage"] == "needs-human" and job["pr"] == 10, job  # approved, waiting for a person to merge
    pr = json.loads((made / "gh-state.json").read_text())["prs"][0]
    assert pr["body"].startswith("Closes #1\n\nHSF ") and pr["isDraft"] is False, pr
    assert "test-drive: done." in res.stdout, res.stdout
    # The dashboard command for this home, with the stand-ins, so it never falls back to ~/factory-home or the real gh.
    command = f"FACTORY_HOME={shlex.quote((made / 'home').as_posix())}"  # quoted, as for a RUNNER~1 short path
    assert res.stdout.count(command) == 2 and "FACTORY_GH=" in res.stdout and "scripts/factory-dashboard.py" in res.stdout, res.stdout
    assert res.stdout.index(command) < res.stdout.index("intake"), "printed before the job runs, so the board can watch it"
    assert (made / "home" / "test-drive").is_file(), "the marker the dashboard reads to say it runs on stand-ins"
    listed = subprocess.run([sys.executable, str(made / "fake_gh.py"), "pr", "list", "--repo", "o/demo", "--state", "all",
                             "--json", "number,title,state"], capture_output=True, text=True)
    assert [(p["number"], p["state"]) for p in json.loads(listed.stdout)] == [(10, "OPEN")], listed.stdout + listed.stderr
    assert json.loads(listed.stdout)[0]["title"], "the dashboard's PR list shows titles"
    assert snapshot(home) == before, "test-drive touched the real factory home"
    assert sorted(p.name for p in user.iterdir()) == ["factory-home"], "test-drive wrote into the user's home folder"


def test_pace_slows_each_stage_so_the_board_can_follow():
    start = time.monotonic()
    res = subprocess.run([sys.executable, str(FACTORY), "test-drive", "--pace", "1"], capture_output=True, text=True, timeout=600,
                         env={k: v for k, v in os.environ.items() if k != "FACTORY_HOME"})
    took = time.monotonic() - start
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    made = Path(re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1))
    stages = len(list((made / "claude-calls").iterdir()))
    assert stages >= 4 and took >= stages, f"{stages} stand-in stages in {took:.0f}s: not paced"
    for bad in (["--pace"], ["--pace", "x"], ["--pace", "-1"], ["--pace", "61"], ["--fast"]):
        res = subprocess.run([sys.executable, str(FACTORY), "test-drive", *bad], capture_output=True, text=True, timeout=60)
        assert res.returncode != 0 and "throwaway home" not in res.stdout, (bad, res.stdout + res.stderr)


def test_does_not_stop_unrelated_server_on_demo_port():
    # Job 001's template review port is 5100 + 10 * 1 + 1 = 5111; test-drive starts no server and must leave it alone.
    code = (
        "import socket, sys, time\n"
        "s = socket.socket()\n"
        "try:\n"
        "    s.bind(('127.0.0.1', 5111))\n"
        "    s.listen(5)\n"
        "except OSError:\n"
        "    print('busy', flush=True)\n"
        "    sys.exit(0)\n"
        "print('ready', flush=True)\n"
        "while True:\n"
        "    time.sleep(60)\n"
    )
    listener = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        state = listener.stdout.readline().strip()
        assert state in ("ready", "busy"), (state, listener.stderr.read())
        before_pids = proc.listening(5111) if state == "busy" else {listener.pid}
        res = drive()
        assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
        if state == "ready":
            assert listener.poll() is None, "test-drive stopped an unrelated server listening on port 5111"
            with socket.create_connection(("127.0.0.1", 5111), timeout=2):
                pass
        else:
            assert before_pids <= proc.listening(5111), "test-drive stopped an unrelated listener on port 5111"
    finally:
        if listener.poll() is None:
            listener.terminate()
            listener.wait(timeout=10)


def test_works_when_temp_dir_has_spaces():
    scratch = TMP / "with space"
    scratch.mkdir()
    res = drive(TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch))
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    made = Path(re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1))
    assert made.parent == scratch and made.is_dir(), made
    job = json.loads(next((made / "home" / "work" / "demo" / "jobs").glob("001-*/job.json")).read_text())
    assert job["stage"] == "needs-human" and job["pr"] == 10, job


def test_ignores_git_repository_overrides():
    other = TMP / "external-repo"
    other.mkdir()
    git = ["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "-c", "commit.gpgsign=false",
           "-c", f"core.hooksPath={os.devnull}"]
    run_git([*git, "init", "-q", "-b", "main"], cwd=other, env=CLEAN_ENV)
    (other / "readme.txt").write_text("untouched\n")
    run_git([*git, "add", "-A"], cwd=other, env=CLEAN_ENV)
    run_git([*git, "commit", "-q", "-m", "init"], cwd=other, env=CLEAN_ENV)
    before = snapshot(other)
    res = drive(GIT_INDEX_FILE=str(other / ".git" / "index"), GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other))
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    assert snapshot(other) == before, "test-drive modified an external git repository via GIT_* overrides"
    status = run_git(["git", "-C", str(other), "status", "--porcelain"], env=CLEAN_ENV)
    assert status.stdout == "", status.stdout


def test_ignores_inherited_quota_file():
    reset = datetime.fromtimestamp(time.time() + 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    quota = TMP / "exhausted-quota.json"
    quota.write_text(json.dumps({
        "5h": {"utilization": 0.99, "status": "rejected", "reset_at": reset},
        "7d": {"utilization": 0.99, "status": "rejected", "reset_at": reset},
        "observed_at": "2026-01-01T00:00:00Z",
    }))
    res = drive(QUOTA_FILE=str(quota))
    assert res.returncode == 0 and "test-drive: done." in res.stdout, res.stdout + res.stderr
    made = Path(re.search(r"throwaway home in (.+?) \(kept", res.stdout).group(1))
    job = json.loads(next((made / "home" / "work" / "demo" / "jobs").glob("001-*/job.json")).read_text())
    assert job["stage"] == "needs-human" and job["pr"] == 10, job


def test_stand_in_gh_keeps_every_write_under_concurrent_reads():
    # The demo's dashboard runs `factory check` (only gh reads) while the engine writes, both through the stand-in gh.
    import ast
    source = (BIN.parent / "run_harness.py").read_text(encoding="utf-8")
    fake = next(ast.literal_eval(n.value) for n in ast.parse(source).body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "FAKE_GH")
    d = TMP / "gh-race"
    d.mkdir()
    (d / "fake_gh.py").write_text(fake, encoding="utf-8")
    (d / "gh-state.json").write_text(json.dumps({"prs": [], "issues": []}))
    gh, errors = [sys.executable, str(d / "fake_gh.py")], []

    def call(*args):
        res = subprocess.run([*gh, *args], capture_output=True, text=True)
        if res.returncode:
            errors.append(res.stderr.strip()[-200:])

    readers = [threading.Thread(target=lambda: [call("api", "user") for _ in range(30)]) for _ in range(3)]
    for t in readers:
        t.start()
    for i in range(30):
        call("issue", "create", "--title", f"t{i}", "--body", "b")
    for t in readers:
        t.join()
    titles = [i["title"] for i in json.loads((d / "gh-state.json").read_text())["issues"]]
    assert not errors and titles == [f"t{i}" for i in range(30)], (errors[:3], titles)


def test_demo_refuses_a_real_factory_home():
    home = real_home(TMP / "demo-refused")
    before = snapshot(home)
    env = {**os.environ, "FACTORY_HOME": str(home)}
    res = subprocess.run([sys.executable, str(FACTORY), "test-drive", "--demo", "--pace", "0"], env=env,
                         capture_output=True, text=True, timeout=60)
    assert res.returncode != 0 and "unset FACTORY_HOME" in res.stderr, res.stdout + res.stderr
    assert "throwaway home" not in res.stdout and snapshot(home) == before


def test_demo_refuses_a_bad_pace_or_port():
    for args in (["--pace", "x"], ["--pace", "61"], ["--port", "0"], ["--speed", "1"], ["--pace"]):
        res = subprocess.run([sys.executable, str(FACTORY), "test-drive", "--demo", *args], capture_output=True, text=True, timeout=60)
        assert res.returncode != 0 and "throwaway home" not in res.stdout, (args, res.stdout + res.stderr)


def test_demo_drives_six_scenarios_and_serves_the_dashboard():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_HOME"}
    demo = subprocess.Popen([sys.executable, str(FACTORY), "test-drive", "--demo", "--pace", "0", "--port", str(port)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            start_new_session=True)
    lines = []
    threading.Thread(target=lambda: lines.extend(demo.stdout), daemon=True).start()
    try:
        deadline = time.monotonic() + 1200
        made = jobs = None
        while time.monotonic() < deadline:
            time.sleep(2)
            assert demo.poll() is None, "".join(lines)
            if made is None:
                found = re.search(r"throwaway home in (.+?) \(kept", "".join(lines))
                made = found and Path(found.group(1))
                continue
            jobs = {}
            for f in (made / "home" / "work" / "demo" / "jobs").glob("*/job.json"):
                try:
                    j = json.loads(f.read_text())
                    jobs[j["issue"]] = j
                except (OSError, ValueError):
                    pass
            if len(jobs) == 6 and all(j["stage"] in ("merged", "needs-human") for j in jobs.values()):
                break
        else:
            raise AssertionError(f"the demo did not finish: {jobs}\n" + "".join(lines))
        out = "".join(lines)
        assert f"http://localhost:{port}/" in out, out
        projects = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/projects.json", timeout=10).read())
        assert [p["slug"] for p in projects] == ["demo"], projects  # the throwaway home only: no registry, no real home
        rounds = lambda n: (made / "home" / "work" / "demo" / "jobs" / jobs[n]["id"])
        # RM-002: unattended merge needs the docker runner, so on the demo's local runner an approved job waits for a person
        assert jobs[1]["stage"] == "needs-human" and jobs[1]["round"] == 1 and not jobs[1]["always_stop"], jobs[1]
        assert jobs[2]["stage"] == "needs-human" and jobs[2]["round"] == 2, jobs[2]
        assert (rounds(2) / "round-1" / "checks.md").read_text().startswith("GATE: FAIL")  # the builder fixed it in round 2
        assert jobs[3]["stage"] == "needs-human" and jobs[3]["round"] == 2, jobs[3]
        assert (rounds(3) / "round-1" / "review-code.md").read_text().startswith("VERDICT: CHANGES")
        assert jobs[4]["stage"] == "needs-human", jobs[4]
        assert "CLAUDE.md" in (rounds(4) / f"round-{jobs[4]['round']}" / "checks.md").read_text()  # a protected path
        assert jobs[5]["stage"] == "needs-human", jobs[5]
        assert 'approved, but unattended merge needs runner "docker"' in out, out
        usage = [json.loads(line) for line in (rounds(5) / "usage.jsonl").read_text().splitlines()]
        assert [r["class"] for r in usage if r["agent"] == "builder"] == ["quota", "ok"], usage  # held, then resumed
        assert "usage limit" in out, out
        assert jobs[6]["stage"] == "needs-human" and "human-merge" in jobs[6]["always_stop"][0], jobs[6]
        (made / "home" / "work" / "demo" / "stop").write_text("")
        assert demo.wait(timeout=300) == 0, "".join(lines)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/projects.json", timeout=5)
            raise AssertionError("the demo's dashboard is still running after the demo stopped")
        except OSError:
            pass
    finally:
        if demo.poll() is None:
            proc.kill_tree(demo.pid)


if __name__ == "__main__":
    start = time.monotonic()
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            t = time.monotonic()
            fn()
            print(f"ok {name} ({time.monotonic() - t:.0f}s)")
    print(f"all passed ({time.monotonic() - start:.0f}s)")
