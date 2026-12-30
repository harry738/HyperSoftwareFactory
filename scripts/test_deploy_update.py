"""RM-005: deploy/update.py moves the docker-mode engine to the newest main in one step and never kills a run.

No network, no docker daemon, no token. FACTORY_DOCKER points at a stand-in (the pattern of factory/test_launcher.py)
that records every call with its HSF_* environment. For `exec -T control python -c <holder> <bin dir> <deadline>` it
runs the holder here, with this repo's factory/bin, FACTORY_HOME unset and a temporary home, its stdin wired through.
For `factory --version` it answers with the identity in its state file, which `up` switches to the "after" one.
The git side is a temporary clone of a temporary bare origin.

Run from anywhere: python scripts/test_deploy_update.py
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
UPDATE = ROOT / "deploy" / "update.py"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402
sys.path.insert(0, str(ROOT / "factory"))
from testgit import run_git  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="deploy-update-"))
FAKE = TMP / "fake_docker.py"
FAKE.write_text(r'''
import json, os, subprocess, sys, time
from pathlib import Path
argv, state = sys.argv[1:], Path(os.environ["FAKE_STATE"])
cfg = json.loads(state.read_text())
with open(os.environ["FAKE_RECORD"], "a") as f:
    head = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True).stdout.strip()
    f.write(json.dumps({"argv": argv, "head": head,
                        "env": {k: v for k, v in os.environ.items() if k.startswith("HSF_")}}) + "\n")
if argv[:2] == ["image", "inspect"]:  # cfg["images"]: name -> its labels, or "garbled"; any other name is missing
    if argv[-1] not in cfg.get("images", {}):
        sys.exit(f"Error response from daemon: No such image: {argv[-1]}")
    labels = cfg["images"][argv[-1]]
    print(labels if labels == "garbled" else json.dumps(labels))
    sys.exit(0)
rest = argv[argv.index("compose") + 3:]  # after compose -f deploy/compose.yaml
if rest[:4] == ["exec", "-T", "control", "python"]:
    code, deadline = rest[5], str(cfg.get("holder_deadline", rest[7]))
    if "holder_rc" in cfg:  # a holder that cannot even start (no python, a failed import)
        sys.exit(cfg["holder_rc"])
    if cfg.get("dirty_while_waiting"):
        Path("late.txt").write_text("x")
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_HOME"}
    env.update(HOME=os.environ["FAKE_HOME"], USERPROFILE=os.environ["FAKE_HOME"])
    sys.exit(subprocess.call([sys.executable, "-c", code, os.environ["FAKE_BIN"], deadline], env=env))
if rest[:5] == ["exec", "-T", "control", "factory", "--version"]:
    if not cfg["running"] or cfg.get("version_fails"):
        sys.exit(1)
    print(cfg["identity"])
    sys.exit(0)
if rest[:1] == ["ps"]:
    print("0123abcd" if cfg["running"] else "")
    sys.exit(0)
if rest[:1] == ["build"]:
    time.sleep(cfg.get("build_sleep", 0))
    sys.exit(cfg.get("build_rc", 0))
if rest[:1] == ["up"]:
    cfg["identity"] = cfg["after"]
    state.write_text(json.dumps(cfg))
''', encoding="utf-8")


def git(cwd, *args):
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert res.returncode == 0, f"git {args} failed: {res.stderr}"
    return res.stdout.strip()


def commit(cwd, name, text):
    (cwd / name).write_text(text, encoding="utf-8")
    git(cwd, "add", "-A")
    git(cwd, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", name)


class Case:
    """A bare origin, a seed clone that pushes to it, the operator's clone, a home and the stand-in's files."""
    n = 0

    def __init__(self, projects=("alpha", "beta")):
        Case.n += 1
        self.dir = TMP / f"case{Case.n}"
        self.origin, self.seed, self.clone = self.dir / "origin.git", self.dir / "seed", self.dir / "clone"
        self.home, self.state, self.record = self.dir / "home", self.dir / "state.json", self.dir / "calls.jsonl"
        self.dir.mkdir()
        run_git(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)])
        run_git(["git", "clone", "-q", str(self.origin), str(self.seed)])
        git(self.seed, "checkout", "-q", "-b", "main")
        (self.seed / "factory").mkdir()
        commit(self.seed, "factory/VERSION", "0.2.0\n")
        (self.seed / "deploy").mkdir()
        commit(self.seed, "deploy/compose.yaml", "services: {}\n")  # update.py refuses outside a repo root
        git(self.seed, "push", "-q", "origin", "main")
        run_git(["git", "clone", "-q", str(self.origin), str(self.clone)])
        for p in projects:
            (self.home / "factory-home" / "projects" / p).mkdir(parents=True)
            (self.home / "factory-home" / "projects" / p / "config.json").write_text("{}")
        self.record.touch()
        self.configure(identity=f"hsf 0.2.0+{self.short()}")

    def short(self, cwd=None):
        return git(cwd or self.clone, "rev-parse", "--short=7", "HEAD")

    def advance(self):
        commit(self.seed, "change.txt", f"{time.time()}\n")
        git(self.seed, "push", "-q", "origin", "main")
        return self.short(self.seed)

    def configure(self, **kw):
        cfg = json.loads(self.state.read_text()) if self.state.exists() else {"running": True}
        cfg.update(kw)
        self.state.write_text(json.dumps(cfg))

    def env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("HSF_") and k != "FACTORY_HOME"}
        env.update(FACTORY_DOCKER=f"{Path(sys.executable).as_posix()} {FAKE.as_posix()}", FAKE_STATE=str(self.state),
                   FAKE_RECORD=str(self.record), FAKE_HOME=str(self.home), FAKE_BIN=str(BIN))
        return env

    def update(self, *args):
        return subprocess.run([sys.executable, str(UPDATE), *args], cwd=self.clone, env=self.env(), capture_output=True,
                              text=True, timeout=120)

    def calls(self):
        return [json.loads(l) for l in self.record.read_text().splitlines()]

    def verbs(self):
        out = []
        for c in self.calls():
            if "compose" not in c["argv"]:  # docker image inspect
                out.append(c["argv"][1])
                continue
            rest = c["argv"][c["argv"].index("compose") + 3:]
            out.append("holder" if rest[3:4] == ["python"] else "version" if rest[3:4] == ["factory"] else rest[0])
        return out

    def lock(self, project):
        return self.home / "factory-home" / "work" / project / "run.lock"


def lockable(path):
    with path.open("w") as f:
        return proc.try_lock(f)


def hold_lock(path):
    """A separate process holding path's lock through proc.try_lock until its stdin closes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import proc; f = open(sys.argv[2], 'w'); "
            "assert proc.try_lock(f); print('locked', flush=True); sys.stdin.read()")
    p = subprocess.Popen([sys.executable, "-c", code, str(BIN), str(path)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "locked"
    return p


def refused(case, res, needle, head):
    assert res.returncode == 1, (res.stdout, res.stderr)
    assert needle in res.stderr and len(res.stderr.strip().splitlines()) == 1, res.stderr
    assert not {"build", "up", "holder"} & set(case.verbs()), case.verbs()
    assert case.short() == head


def test_a_dirty_tree_is_refused_even_by_an_untracked_file():
    case = Case()
    case.advance()
    head = case.short()
    (case.clone / "stray.txt").write_text("x")
    refused(case, case.update(), "uncommitted or untracked", head)


def test_a_branch_other_than_main_or_a_detached_head_is_refused():
    case = Case()
    case.advance()
    head = case.short()
    git(case.clone, "checkout", "-q", "-b", "other")
    refused(case, case.update(), "not on branch main", head)
    git(case.clone, "checkout", "-q", "--detach", "main")
    refused(case, case.update(), "not on branch main", head)


def test_a_non_fast_forward_is_refused():
    case = Case()
    case.advance()
    commit(case.clone, "local.txt", "mine\n")
    head = case.short()
    refused(case, case.update(), "not a fast-forward", head)


def test_a_stopped_control_is_refused():
    case = Case()
    case.advance()
    head = case.short()
    case.configure(running=False)
    refused(case, case.update(), "start the services first", head)


def test_a_running_control_that_cannot_report_a_version_is_not_called_stopped():
    case = Case()
    case.advance()
    head = case.short()
    case.configure(version_fails=True)
    res = case.update()
    refused(case, res, "control is running but cannot report its version", head)
    assert "Updating by hand" in res.stderr and "not running" not in res.stderr, res.stderr
    assert "\n### Updating by hand\n" in (ROOT / "deploy" / "README.md").read_text(encoding="utf-8")


def test_the_manual_steps_keep_the_stop_files_that_were_there_before():
    # supervise starts every listed project without a stop file, so removing them all restarts one stopped on purpose.
    steps = (ROOT / "deploy" / "README.md").read_text(encoding="utf-8").split("\n### Updating by hand\n")[1]
    steps = steps.split("\n## ")[0]
    noted = steps.find("ls factory-home/work/*/stop")
    assert 0 <= noted < steps.index("touch factory-home/work/<project>/stop"), steps
    assert "Remove only the stop files you created in step 1" in steps, steps


def test_already_up_to_date_builds_nothing():
    case = Case()
    res = case.update()
    assert res.returncode == 0 and res.stdout.strip() == f"already at hsf 0.2.0+{case.short()}", res
    assert not {"build", "up", "holder"} & set(case.verbs()), case.verbs()


def test_a_run_in_progress_is_waited_for_and_never_touched():
    case = Case()
    head = case.short()
    new = case.advance()
    case.configure(after=f"hsf 0.2.0+{new}")
    runner = hold_lock(case.lock("alpha"))
    try:
        res = case.update("--wait", "2")
        assert res.returncode == 1, (res.stdout, res.stderr)
        assert "a run is still in progress for alpha after 2s; nothing was built or restarted" in res.stderr, res.stderr
        assert case.verbs() == ["version", "holder"], case.verbs()
        assert case.short() == head
        assert runner.poll() is None, "the lock-holding run was touched"
        assert lockable(case.lock("beta")), "the holder kept beta's lock after giving up"
        assert not lockable(case.lock("alpha"))
    finally:
        runner.stdin.close()
        runner.wait(timeout=10)
    assert lockable(case.lock("alpha"))


def test_a_failed_build_releases_the_locks_and_restarts_nothing():
    case = Case()
    old = f"hsf 0.2.0+{case.short()}"
    case.advance()
    case.configure(build_rc=1)
    res = case.update()
    assert res.returncode == 1 and f"build failed; control still runs {old}" in res.stderr, (res.stdout, res.stderr)
    assert "up" not in case.verbs(), case.verbs()
    assert all(lockable(case.lock(p)) for p in ("alpha", "beta"))


def test_a_holder_that_ends_without_the_locks_is_named_not_a_run():
    case = Case()
    head = case.short()
    case.advance()
    case.configure(holder_rc=3)
    started = time.monotonic()
    res = case.update()
    assert res.returncode == 1, (res.stdout, res.stderr)
    assert "the lock holder in control ended without taking the locks (exit 3)" in res.stderr, res.stderr
    assert "in progress" not in res.stderr and time.monotonic() - started < 60
    assert case.verbs() == ["version", "holder"], case.verbs()
    assert case.short() == head


def test_a_checkout_changed_while_waiting_builds_nothing():
    case = Case()
    head = case.short()
    case.advance()
    case.configure(dirty_while_waiting=True)
    res = case.update()
    assert res.returncode == 1, (res.stdout, res.stderr)
    assert "the checkout changed while waiting; nothing was built or restarted" in res.stderr, res.stderr
    assert not {"build", "up"} & set(case.verbs()), case.verbs()
    assert case.short() == head
    assert all(lockable(case.lock(p)) for p in ("alpha", "beta"))


def test_a_holder_gone_before_the_restart_restarts_nothing():
    case = Case()
    old = f"hsf 0.2.0+{case.short()}"
    new = case.advance()
    case.configure(after=f"hsf 0.2.0+{new}", holder_deadline=2, build_sleep=6)
    res = case.update()
    assert res.returncode == 1, (res.stdout, res.stderr)
    assert f"holder ended); image built but nothing restarted, control still runs {old}" in res.stderr, res.stderr
    assert case.verbs() == ["version", "holder", "build"], case.verbs()
    assert all(lockable(case.lock(p)) for p in ("alpha", "beta"))


def test_an_update_runs_holder_merge_build_up_and_version_check_in_order():
    case = Case(projects=("alpha", "beta", "gamma"))
    old = f"hsf 0.2.0+{case.short()}"
    new = case.advance()
    (case.home / "factory-home" / "work" / "alpha").mkdir(parents=True)  # beta and gamma have no work folder yet
    case.configure(after=f"hsf 0.2.0+{new}")
    res = case.update()
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert case.verbs() == ["version", "holder", "build", "up", "version"], case.verbs()
    assert case.short() == new, "the checkout was not fast-forwarded before the build"
    calls = case.calls()
    assert calls[1]["head"] != new and calls[2]["head"] == new, "the merge did not come between holder and build"
    assert calls[2]["env"] == {"HSF_VERSION": "0.2.0", "HSF_REVISION": new}, calls[2]
    assert calls[3]["argv"][-3:] == ["-d", "--no-build", "--force-recreate"], calls[3]
    holder = calls[1]["argv"]
    assert holder[-2:] == ["/opt/factory/factory/bin", str(3600 + 1800)], holder[-2:]
    assert all(c["argv"][0:3] == ["compose", "-f", "deploy/compose.yaml"] for c in calls), calls
    lines = res.stdout.strip().splitlines()
    assert lines[0] == f"updated {old} -> hsf 0.2.0+{new}", lines
    assert "dc exec -d" in lines[1], lines
    assert all(lockable(case.lock(p)) for p in ("alpha", "beta", "gamma"))


REVISION = "org.opencontainers.image.revision"


def updated_with(config, images=lambda case: {}):
    """A finished update of a home whose central config.json is `config`, with images(case) in the stand-in."""
    case = Case()
    (case.home / "factory-home" / "config.json").write_text(config if isinstance(config, str) else json.dumps(config))
    case.new = case.advance()
    case.configure(after=f"hsf 0.2.0+{case.new}", images=images(case))
    res = case.update()
    assert res.returncode == 0 and res.stderr == "", (res.stdout, res.stderr)
    assert res.stdout.startswith("updated "), res.stdout
    return case, res.stdout


def listed(*images):
    return {"containers": {"images": list(images)}}


def test_project_images_left_on_another_build_are_named_and_not_rebuilt():
    names = [f"software-factory:{p}" for p in ("alpha", "beta", "gamma", "delta", "epsilon")]
    case, out = updated_with(listed("software-factory:local", *names, names[0]), lambda _: {
        names[0]: {REVISION: "1111111"}, names[1]: {REVISION: ""}, names[2]: None, names[3]: "garbled"})
    lines = [l for l in out.splitlines() if l.startswith("project image ")]
    assert len(lines) == 5 and all(n in l and case.new in l for n, l in zip(names, lines)), out
    assert "built from 1111111" in lines[0], lines
    assert "none recorded" in lines[1] and "none recorded" in lines[2], lines
    assert all("missing or cannot be inspected" in l for l in lines[3:]), lines
    assert "No such image" in lines[4], lines
    assert f"--build-arg HSF_VERSION=0.2.0 --build-arg HSF_REVISION={case.new} " in out, out
    assert "own build arguments" in out, out
    assert case.verbs() == ["version", "holder", "build", "up", "version"] + ["inspect"] * 5, case.verbs()


def test_a_project_image_on_the_new_build_is_not_named():
    # The short commit update.py stamps, and a full one. The base image is not in this list.
    case, out = updated_with(listed("software-factory:alpha", "software-factory:beta"), lambda case: {
        "software-factory:alpha": {REVISION: case.new},
        "software-factory:beta": {REVISION: git(case.seed, "rev-parse", "HEAD")}})
    assert "project image" not in out and case.verbs()[-2:] == ["inspect", "inspect"], (out, case.verbs())


def test_only_the_base_image_makes_no_inspect_call_and_no_extra_output():
    for config in ({}, listed("software-factory:local")):
        case, out = updated_with(config)
        assert case.verbs() == ["version", "holder", "build", "up", "version"], case.verbs()
        assert len(out.splitlines()) == 2, out


def test_an_unreadable_image_list_is_said_and_does_not_fail_the_update():
    for config in ("{", {"containers": []}, listed(1), {"containers": {"images": "software-factory:alpha"}}):
        case, out = updated_with(config)
        assert "project images were not checked" in out and "inspect" not in case.verbs(), (out, case.verbs())


def test_a_wrong_identity_after_up_fails():
    case = Case()
    new = case.advance()
    case.configure(after="hsf 0.2.0+0000000")
    res = case.update()
    assert res.returncode == 1, (res.stdout, res.stderr)
    assert "hsf 0.2.0+0000000" in res.stderr and f"hsf 0.2.0+{new}" in res.stderr, res.stderr


def test_the_holder_alone_ends_at_its_deadline_and_needs_no_work_folder():
    spec = importlib.util.spec_from_file_location("update", UPDATE)
    update = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(update)
    home = TMP / "holder-home"
    for p in ("alpha", "beta"):
        (home / "factory-home" / "projects" / p).mkdir(parents=True)
        (home / "factory-home" / "projects" / p / "config.json").write_text("{}")
    (home / "factory-home" / "projects" / "notes").mkdir()  # no config.json: not a project
    env = {k: v for k, v in os.environ.items() if k != "FACTORY_HOME"}
    env.update(HOME=str(home), USERPROFILE=str(home))
    started = time.monotonic()
    (home / "threading.py").write_text("raise SystemExit('planted module ran')")  # the cwd is control's home
    p = subprocess.Popen([sys.executable, "-c", update.HOLDER, str(BIN), "2"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, env=env, cwd=home)
    try:
        assert p.stdout.readline().strip() == "held"
        assert not lockable(home / "factory-home" / "work" / "alpha" / "run.lock")
        p.wait(timeout=20)  # stdin is still open: only the deadline ends it
    finally:
        p.stdin.close()
    assert time.monotonic() - started < 20
    assert all(lockable(home / "factory-home" / "work" / n / "run.lock") for n in ("alpha", "beta"))
    assert not (home / "factory-home" / "work" / "notes").exists()


def test_run_outside_the_repo_root_is_refused_by_name():
    case = Case()
    res = subprocess.run([sys.executable, str(UPDATE)], cwd=case.clone / "factory", env=case.env(),
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 1 and "run it from the repo root" in res.stderr and not case.calls(), res.stderr


def test_update_stays_out_of_the_image():
    assert "update.py" not in (ROOT / "deploy" / "Dockerfile.dockerignore").read_text(encoding="utf-8")


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("all passed")
