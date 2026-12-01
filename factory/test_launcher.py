"""The launcher's argument builder and docker mode's file handling, with a stand-in for the docker command.

Run from anywhere: python factory/test_launcher.py
Needs no Docker. factory/test_launcher_docker.py runs the same parts for real where Docker is available.
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-launcher-test-"))
RECORD = TMP / "docker-argv.json"
FAKE_DOCKER = TMP / "fake_docker.py"
# The stand-in records the arguments and the values of the environment names passed without a value, and prints a line.
FAKE_DOCKER.write_text(r'''
import json, os, sys
names = [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "-e" and "=" not in sys.argv[i + 1]]
with open(os.environ["FAKE_DOCKER_RECORD"], "w") as f:
    json.dump({"argv": sys.argv[1:], "env": {n: os.environ.get(n) for n in names}}, f)
print("container output")
''')
os.environ.update(FACTORY_DOCKER=f"{Path(sys.executable).as_posix()} {FAKE_DOCKER.as_posix()}", FAKE_DOCKER_RECORD=str(RECORD),
                  FACTORY_JOB_IMAGE="factory-image:test", FACTORY_WORK_VOLUME="factory-work-test",
                  FACTORY_JOB_NETWORK="factory-jobs-test")
sys.path.insert(0, str(BIN))
loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
loader.exec_module(launcher)
import proc  # noqa: E402  (the launcher put BIN on the path first)


def request(**changes):
    return {"project": "project-alpha", "job": "007-add-a-page", "role": "builder",
            "command": ["claude", "-p", "build it"], "env": {"BASH_MAX_TIMEOUT_MS": "1000"}, **changes}


def refused(req):
    try:
        launcher.docker_args(req)
    except launcher.Refused as e:
        return str(e)
    return None


def mounts(args):
    """{target: (volume subpath, read-only)} for every --mount in the arguments."""
    found = {}
    for i, a in enumerate(args):
        if a == "--mount":
            fields = dict(f.split("=", 1) if "=" in f else (f, "") for f in args[i + 1].split(","))
            assert fields["type"] == "volume" and fields["src"] == "factory-work-test", fields
            assert "volume-nocopy" in fields, "an empty folder must keep its owner, not take the mount point's"
            found[fields["dst"]] = (fields["volume-subpath"], "readonly" in fields)
    return found


def started(req):
    """Start the request through the launcher with the stand-in docker; its output and what docker was given."""
    RECORD.unlink(missing_ok=True)
    p, name = launcher.start(req)
    out = p.stdout.read().decode()
    p.wait()
    return out, json.loads(RECORD.read_text()), name


def test_the_launcher_fixes_the_image_user_network_and_flags():
    args, values = launcher.docker_args(request())
    image = args.index("factory-image:test")
    flags = args[:image]
    assert args[image + 1:] == ["claude", "-p", "build it"], args
    for pair in (["--network", "factory-jobs-test"], ["--user", "10001:10001"], ["--cap-drop", "ALL"],
                 ["--security-opt", "no-new-privileges:true"], ["--tmpfs", "/tmp:exec,mode=1777"]):
        assert any(flags[i:i + 2] == pair for i in range(len(flags))), (pair, flags)
    assert "--rm" in flags and "--read-only" in flags and "--privileged" not in flags, flags
    # A command that looks like a flag is still only the command: it comes after the image.
    args, _ = launcher.docker_args(request(command=["--privileged", "-v", "/:/host"]))
    assert args[args.index("factory-image:test") + 1:] == ["--privileged", "-v", "/:/host"], args
    assert args.index("--privileged") > args.index("factory-image:test")


def test_a_job_container_joins_the_job_network_and_reaches_out_only_through_its_proxy():
    args, values = launcher.docker_args(request(role="reviewer-code"))
    flags = args[:args.index("factory-image:test")]
    assert [flags[i + 1] for i, a in enumerate(flags) if a in ("--network", "--net")] == ["factory-jobs-test"], flags
    assert not any(a.startswith(("--network=", "--net=", "--add-host", "--dns", "-p", "--publish")) for a in flags), flags
    fixed = dict(flags[i + 1].split("=", 1) for i, a in enumerate(flags) if a == "-e" and "=" in flags[i + 1])
    proxy = "http://egress-jobs:3128"
    assert fixed == {"HTTPS_PROXY": proxy, "HTTP_PROXY": proxy, "https_proxy": proxy, "http_proxy": proxy,
                     "NO_PROXY": "localhost,127.0.0.1,::1", "no_proxy": "localhost,127.0.0.1,::1",
                     "NODE_USE_ENV_PROXY": "1", "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"}, fixed
    assert set(values) == {"BASH_MAX_TIMEOUT_MS"}, "the proxy values are the launcher's, not the caller's"
    for name in ("HTTPS_PROXY", "NO_PROXY", "http_proxy"):
        assert refused(request(env={name: "http://elsewhere:3128"})), name


def test_a_request_cannot_choose_a_mount_image_network_user_or_flag():
    for field, value in (("image", "alpine"), ("mounts", ["/:/host"]), ("volumes", ["/:/host"]), ("network", "host"),
                         ("user", "0"), ("flags", ["--privileged"]), ("privileged", True), ("workdir", "/")):
        why = refused(request(**{field: value}))
        assert why and field in why, (field, why)
    for missing in ("project", "job", "role", "command", "env"):
        req = request()
        del req[missing]
        assert refused(req), missing
    for command in ([], "claude -p x", ["claude", 5]):
        assert refused(request(command=command)), command
    assert refused(request(role="root")) and refused(request(role="control")), "only agent stages, setup and checks"
    assert refused([]) and refused("x"), "a request is an object"


def test_a_refused_request_starts_no_container():
    RECORD.unlink(missing_ok=True)
    for req in (request(image="alpine"), request(job=".."), request(env={"GH_TOKEN": "x"})):
        try:
            launcher.start(req)
            raise AssertionError(f"started {req}")
        except launcher.Refused:
            pass
    time.sleep(0.5)
    assert not RECORD.exists(), "docker must not be started for a refused request"


def test_project_and_job_names_must_be_plain_folder_names():
    for bad in ("..", ".", "a/b", "a\\b", "", "../alpha", "/abs", "C:alpha", ".hidden", 5, None):
        assert refused(request(project=bad)), ("project", bad)
        assert refused(request(job=bad)), ("job", bad)
    assert refused(request()) is None and refused(request(project="alpha_2.x", job="012-fix-it")) is None


def test_a_builder_mounts_its_working_copy_writable_and_nothing_else():
    args, _ = launcher.docker_args(request())
    assert mounts(args) == {
        "/work": ("project-alpha/worktrees/007-add-a-page", False),
        "/out": ("project-alpha/runs/007-add-a-page/builder/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/builder/in", True),
        "/home/factory/.claude": ("project-alpha/sessions/007-add-a-page", False),
        "/checks": ("project-alpha/runs/007-add-a-page/builder/checks", True),
        "/cache": ("project-alpha/caches/jobs/007-add-a-page", False),
    }, mounts(args)
    assert not any(a in ("-v", "--volume", "--volumes-from") or a.startswith("--volume") for a in args), args
    assert "/var/run/docker.sock" not in " ".join(args)


def test_a_reviewer_mounts_the_working_copy_read_only():
    for role in ("reviewer-code", "reviewer-security", "intake", "spec-writer", "approver"):
        args, _ = launcher.docker_args(request(role=role))
        assert mounts(args) == {
            "/work": ("project-alpha/worktrees/007-add-a-page", True),
            "/out": (f"project-alpha/runs/007-add-a-page/{role}/out", False),
            "/job": (f"project-alpha/runs/007-add-a-page/{role}/in", True),
            "/home/factory/.claude": ("project-alpha/sessions/007-add-a-page", False),
        }, (role, mounts(args))


def script_request(role, project="project-alpha"):
    command = ["env", "bash", "/job/setup.sh"]
    if role in launcher.GIT:  # a git run's command is fixed
        command = proc.git_command(role, "007-add-a-page", "main")
    return request(role=role, project=project, command=command, env={})


def test_a_job_setup_writes_only_its_working_copy_and_its_private_cache():
    args, _ = launcher.docker_args(script_request("setup"))
    assert mounts(args) == {
        "/work": ("project-alpha/worktrees/007-add-a-page", False),
        "/out": ("project-alpha/runs/007-add-a-page/setup/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/setup/in", True),
        "/cache": ("project-alpha/caches/jobs/007-add-a-page", False),
    }, mounts(args)


def test_only_a_setup_on_the_base_commit_writes_the_trusted_cache():
    args, _ = launcher.docker_args(script_request("setup-base"))
    assert mounts(args) == {
        "/work": ("project-alpha/runs/007-add-a-page/setup-base/work", False),
        "/out": ("project-alpha/runs/007-add-a-page/setup-base/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/setup-base/in", True),
        "/cache": ("project-alpha/caches/trusted", False),
    }, mounts(args)
    for role in launcher.ROLES:
        found = mounts(launcher.docker_args(script_request(role))[0])
        writable = {sub for sub, ro in found.values() if not ro}
        assert ("project-alpha/caches/trusted" in writable) == (role == "setup-base"), (role, found)


def test_the_gates_setup_and_checks_get_the_clean_checkout_not_the_working_copy():
    """The gate's setup.sh and checks.sh run on the clean checkout the gate made, never the job's working copy. Its
    setup writes a throwaway copy of the trusted cache; its checks read the trusted cache itself, read-only."""
    args, _ = launcher.docker_args(script_request("setup-gate"))
    assert mounts(args) == {
        "/work": ("project-alpha/runs/007-add-a-page/gate/work", False),
        "/out": ("project-alpha/runs/007-add-a-page/setup-gate/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/setup-gate/in", True),
        "/cache": ("project-alpha/caches/gate/007-add-a-page", False),
    }, mounts(args)
    args, _ = launcher.docker_args(script_request("checks"))
    assert mounts(args) == {
        "/work": ("project-alpha/runs/007-add-a-page/gate/work", False),
        "/out": ("project-alpha/runs/007-add-a-page/checks/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/checks/in", True),
        "/cache": ("project-alpha/caches/trusted", True),
    }, mounts(args)
    for role in launcher.ROLES:
        found = mounts(launcher.docker_args(script_request(role))[0])
        gate = found.get("/work", ("", True))[0].endswith("/gate/work")
        assert gate == (role in ("setup-gate", "checks")), (role, found)


def test_the_git_runs_get_the_clone_their_folders_and_no_cache_or_session():
    bundle = request(role="bundle", command=proc.git_command("bundle", "007-add-a-page"), env={})
    assert mounts(launcher.docker_args(bundle)[0]) == {
        "/work": ("project-alpha/worktrees/007-add-a-page", True),
        "/out": ("project-alpha/runs/007-add-a-page/bundle/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/bundle/in", True),
    }
    sync = request(role="sync", command=proc.git_command("sync", "007-add-a-page", "main", "yes"), env={})
    assert mounts(launcher.docker_args(sync)[0]) == {
        "/work": ("project-alpha/worktrees/007-add-a-page", False),
        "/out": ("project-alpha/runs/007-add-a-page/sync/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/sync/in", True),
    }
    assert proc.git_command("bundle", "007-add-a-page")[-1] == "refs/heads/factory/007-add-a-page"


def test_a_git_run_runs_only_its_own_fixed_command():
    def git_request(role, command):
        return request(role=role, command=command, env={})
    fixed = proc.git_command("bundle", "007-add-a-page")
    for command in (["sh", "-c", "cat /work/.git/config"], fixed[:-1] + ["refs/heads/main"],
                    proc.git_command("bundle", "008-other"), proc.git_command("sync", "007-add-a-page", "main")):
        assert refused(git_request("bundle", command)), command
    assert refused(git_request("bundle", fixed)) is None
    for base, merge in (("main", ""), ("main", "yes"), ("release/2.0", "")):
        assert refused(git_request("sync", proc.git_command("sync", "007-add-a-page", base, merge))) is None, base
    for base, merge in (("main", "no"), ("../x", ""), ("a..b", ""), ("-x", ""), ("", ""), ("main;rm", "")):
        assert refused(git_request("sync", proc.git_command("sync", "007-add-a-page", base, merge))), (base, merge)
    assert refused(git_request("sync", ["sh", "-c", "git push", "sync", "main", ""]))
    assert refused(request(role="bundle", command=fixed, env={"CLAUDE_CODE_OAUTH_TOKEN": "x"})), "no model login"
    assert proc.launch_request("bundle", "001-x", fixed)["env"] == {}


def test_package_caches_are_never_shared_between_projects():
    for role in launcher.ROLES:
        for project in ("project-alpha", "project-beta"):
            found = mounts(launcher.docker_args(script_request(role, project))[0])
            assert all(sub.startswith(f"{project}/") for sub, _ in found.values()), (role, project, found)


def test_cache_settings_point_into_the_cache_only_where_one_is_mounted():
    for role in launcher.ROLES:
        args, _ = launcher.docker_args(script_request(role))
        flags = args[:args.index("factory-image:test")]
        fixed = dict(flags[i + 1].split("=", 1) for i, a in enumerate(flags) if a == "-e" and "=" in flags[i + 1])
        cache = {k: v for k, v in fixed.items() if k not in {*launcher.PROXY_ENV, *launcher.SCRUB_ENV}}
        if "/cache" in mounts(args):
            assert cache == {"XDG_CACHE_HOME": "/cache", "npm_config_cache": "/cache/npm"}, (role, cache)
        else:
            assert cache == {}, (role, cache)


def test_the_builder_gets_the_checks_script_and_nothing_else_of_the_config_folder():
    conf = TMP / "home" / "projects" / "project-alpha"
    conf.mkdir(parents=True)
    for name in ("config.json", "setup.sh", "paths.txt"):
        (conf / name).write_text("secret-ish\n")
    (conf / "checks.sh").write_text("#!/usr/bin/env bash\ntrue\n")
    d = TMP / "work" / "project-alpha" / "jobs" / "009-x"
    d.mkdir(parents=True)
    proc.stage_folders(d, "builder", conf / "checks.sh")
    run = d.parents[1] / "runs" / "009-x" / "builder"
    assert [p.name for p in (run / "checks").iterdir()] == ["checks.sh"]
    assert (d.parents[1] / "caches" / "jobs" / "009-x").is_dir(), "the builder's private cache"
    for role in ("reviewer-code", "intake"):
        proc.stage_folders(d, role, conf / "checks.sh")
        assert not (d.parents[1] / "runs" / "009-x" / role / "checks").exists(), role


def test_a_script_run_gets_only_its_script_and_the_values_it_is_given():
    home = TMP / "script-home"
    conf, work = home / "projects" / "project-alpha", home / "work" / "project-alpha"
    conf.mkdir(parents=True)
    (conf / "checks.sh").write_text("true\n")
    (conf / "config.json").write_text("{}")
    os.environ.update(FACTORY_HOME=str(home), FACTORY_PROJECT="project-alpha")
    try:
        values = {"FACTORY_GATE": "1", "TURBO_FORCE": "true", "NX_SKIP_NX_CACHE": "true", "MY_CACHE": "off"}
        cmd = proc.script_run("checks", "001-x", conf / "checks.sh", values)
        assert cmd == ["env", "FACTORY_GATE=1", "TURBO_FORCE=true", "NX_SKIP_NX_CACHE=true", "MY_CACHE=off",
                       "bash", "/job/checks.sh"], cmd
        run = work / "runs" / "001-x" / "checks"
        assert [p.name for p in (run / "in").iterdir()] == ["checks.sh"] and not list((run / "out").iterdir())
        # A job's private cache starts from the trusted one; what one job plants stays in its own.
        (work / "caches" / "trusted").mkdir(parents=True, exist_ok=True)
        (work / "caches" / "trusted" / "pkg.tgz").write_text("trusted")
        proc.script_run("setup", "001-x", conf / "checks.sh")
        first = work / "caches" / "jobs" / "001-x"
        assert (first / "pkg.tgz").read_text() == "trusted"
        (first / "pkg.tgz").write_text("planted")
        (first / "planted.tgz").write_text("planted")
        proc.script_run("setup", "002-y", conf / "checks.sh")
        second = work / "caches" / "jobs" / "002-y"
        assert sorted(p.name for p in second.iterdir()) == ["pkg.tgz"] and (second / "pkg.tgz").read_text() == "trusted"
        assert sorted(p.name for p in (work / "caches" / "trusted").iterdir()) == ["pkg.tgz"]
        (work / "jobs" / "001-x").mkdir(parents=True)
        proc.stage_folders(work / "jobs" / "001-x", "builder")
        assert (first / "planted.tgz").exists(), "the builder keeps what the job wrote"
        proc.script_run("setup", "001-x", conf / "checks.sh")
        assert sorted(p.name for p in first.iterdir()) == ["pkg.tgz"] and (first / "pkg.tgz").read_text() == "trusted",             "a job's setup always starts from the trusted cache"
        # The gate's setup gets a fresh copy of the trusted cache, never what the job's setup or builder wrote.
        (first / "planted.tgz").write_text("planted")
        proc.script_run("setup-gate", "001-x", conf / "checks.sh")
        gate = work / "caches" / "gate" / "001-x"
        assert sorted(p.name for p in gate.iterdir()) == ["pkg.tgz"] and (gate / "pkg.tgz").read_text() == "trusted"
        (gate / "pkg.tgz").write_text("written by the gate's setup")
        proc.script_run("setup-gate", "001-x", conf / "checks.sh")
        assert (gate / "pkg.tgz").read_text() == "trusted", "each gate run starts from the trusted cache again"
        assert (work / "caches" / "trusted" / "pkg.tgz").read_text() == "trusted"
    finally:
        del os.environ["FACTORY_HOME"], os.environ["FACTORY_PROJECT"]


def test_docker_mode_sends_checks_and_setup_to_the_launcher_with_their_values():
    home = TMP / "runner-home"
    conf = home / "projects" / "project-alpha"
    conf.mkdir(parents=True)
    (conf / "checks.sh").write_text("true\n")
    (home / "config.json").write_text('{"runner": "docker"}')
    os.environ.update(FACTORY_HOME=str(home), FACTORY_PROJECT="project-alpha",
                      FACTORY_LAUNCHER=str(TMP / "no-such.sock"))
    try:
        p = proc.run_command("checks", "001-x", ["bash", (conf / "checks.sh").as_posix()], str(TMP),
                             values={"FACTORY_GATE": "1"}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.communicate()
        assert p.args[2:5] == ["launch", "checks", "001-x"] and json.loads(p.args[5]) == [
            "env", "FACTORY_GATE=1", "bash", "/job/checks.sh"], p.args
        p = proc.run_command("setup", "001-x", ["bash", (conf / "checks.sh").as_posix()], str(TMP), stage="setup-base",
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.communicate()
        assert p.args[3] == "setup-base", p.args
        p = proc.run_command("setup", "001-x", ["bash", (conf / "checks.sh").as_posix()], str(TMP), stage="setup-gate",
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.communicate()
        assert p.args[3] == "setup-gate", p.args
        for role, stage in (("setup", "checks"), ("checks", "setup-base"), ("setup", "builder")):
            res = subprocess.run([sys.executable, "-c", f"import proc; proc.run_command({role!r}, '001-x', "
                                  f"['true'], '.', stage={stage!r})"], capture_output=True, text=True,
                                 env={**os.environ, "PYTHONPATH": str(BIN)})
            assert res.returncode != 0 and stage in res.stderr, (role, stage, res.stderr)
    finally:
        for k in ("FACTORY_HOME", "FACTORY_PROJECT", "FACTORY_LAUNCHER"):
            del os.environ[k]


def test_only_allowed_environment_names_reach_the_container():
    assert not {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"} & set(proc.JOB_ENV), proc.JOB_ENV
    assert not [n for n in proc.JOB_ENV if "GH" in n or "GITHUB" in n], proc.JOB_ENV
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "PATH", "LD_PRELOAD", "DOCKER_HOST"):
        assert refused(request(env={name: "x"})), name
    assert refused(request(env={"BASH_MAX_TIMEOUT_MS": 5})), "values are strings"
    values = {"CLAUDE_CODE_OAUTH_TOKEN": "login-123", "BASH_DEFAULT_TIMEOUT_MS": "1000"}
    out, seen, _ = started(request(env=values))
    assert out.strip() == "container output", out
    assert seen["env"] == values, seen
    assert "login-123" not in " ".join(seen["argv"]), "a value goes in the environment, never on the command line"
    names = [seen["argv"][i + 1] for i, a in enumerate(seen["argv"]) if a == "-e"]
    assert sorted(n for n in names if "=" not in n) == sorted(values), names
    assert {n.split("=", 1)[0] for n in names if "=" in n} == {*launcher.PROXY_ENV, *launcher.CACHE_ENV, *launcher.SCRUB_ENV},         "only the launcher's own values"


def test_a_script_run_never_gets_the_model_login():
    """setup.sh and checks.sh run project and branch code, with no claude parent to scrub the environment."""
    for role in launcher.SCRIPTS:
        for env in ({"CLAUDE_CODE_OAUTH_TOKEN": "login-123"}, {"BASH_MAX_TIMEOUT_MS": "1000"}):
            assert refused({**script_request(role), "env": env}), (role, env)
        assert refused(script_request(role)) is None, role
    assert refused(request(role="builder", env={"CLAUDE_CODE_OAUTH_TOKEN": "login-123"})) is None
    # The engine's own environment holds the login; the client leaves it out of every script run's request.
    os.environ.update(CLAUDE_CODE_OAUTH_TOKEN="login-123", BASH_MAX_TIMEOUT_MS="1000", FACTORY_PROJECT="project-alpha")
    try:
        for stage in ("setup", "setup-base", "setup-gate", "checks"):
            req = proc.launch_request(stage, "001-x", ["env", "bash", "/job/setup.sh"])
            assert req["env"] == {}, (stage, req)
            launcher.docker_args(req)
        req = proc.launch_request("builder", "001-x", ["claude", "-p", "x"])
        assert req["env"] == {"CLAUDE_CODE_OAUTH_TOKEN": "login-123", "BASH_MAX_TIMEOUT_MS": "1000"}, req
    finally:
        for k in ("CLAUDE_CODE_OAUTH_TOKEN", "BASH_MAX_TIMEOUT_MS", "FACTORY_PROJECT"):
            del os.environ[k]


def flag_pairs(args):
    flags = args[:args.index("factory-image:test")]
    return [flags[i:i + 2] for i in range(len(flags) - 1)]


def test_an_agent_stage_has_claude_scrub_the_login_from_the_commands_it_starts():
    """The login reaches an agent stage in its environment only. With the scrub on, Claude Code leaves it out of the
    shell commands, hooks and MCP servers it starts; the scrub needs Claude Code's bubblewrap sandbox, and that needs
    the job seccomp profile. setup.sh, checks.sh and the git runs get no login and no claude, so neither."""
    seccomp = ["--security-opt", f"seccomp={launcher.SECCOMP}"]
    unconfined = ["--security-opt", "apparmor=unconfined"]
    paths = ["--security-opt", "systempaths=unconfined"]
    assert Path(launcher.SECCOMP).is_file(), launcher.SECCOMP
    for role in ("builder", "reviewer-code", "intake", "spec-writer", "approver"):
        pairs = flag_pairs(launcher.docker_args(request(role=role))[0])
        assert ["-e", "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1"] in pairs and seccomp in pairs and unconfined in pairs and paths in pairs, (role, pairs)
    for role in launcher.SCRIPTS:
        args = launcher.docker_args(script_request(role))[0]
        assert "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1" not in args and seccomp not in flag_pairs(args)             and unconfined not in flag_pairs(args) and paths not in flag_pairs(args), (role, args)
    # control hides the image's managed settings (compose.yaml); no job container does.
    for args in [launcher.docker_args(request(role=r))[0] for r in launcher.ROLES if r not in launcher.SCRIPTS] + [
            launcher.docker_args(script_request(r))[0] for r in launcher.SCRIPTS]:
        assert not [a for a in args if "/etc/claude-code" in a], args
    for value in ("0", "1"):
        assert refused(request(env={"CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": value})), "the launcher's, never the caller's"


def test_the_login_route_an_agent_stage_pins_is_the_launchers_own():
    """run pins where Claude Code sends the login (proc.LOGIN_ROUTE) over the project's settings. Its proxy values
    must be exactly the ones the launcher gives a job container, or the pin would send the model traffic elsewhere."""
    for name, value in launcher.PROXY_ENV.items():
        assert proc.LOGIN_ROUTE[name] == value, (name, proc.LOGIN_ROUTE.get(name), value)
    assert proc.LOGIN_ROUTE["ANTHROPIC_BASE_URL"] == "https://api.anthropic.com"
    assert proc.LOGIN_ROUTE["NODE_TLS_REJECT_UNAUTHORIZED"] == "1"
    assert all(proc.LOGIN_ROUTE[f"CLAUDE_CODE_USE_{p}"] == "" for p in ("BEDROCK", "VERTEX", "FOUNDRY"))


def test_the_job_seccomp_profile_is_dockers_default_plus_what_the_sandbox_needs():
    profile = json.loads(Path(launcher.SECCOMP).read_text(encoding="utf-8"))
    assert profile["defaultAction"] == "SCMP_ACT_ERRNO", "anything not listed is refused"
    *default, extra = profile["syscalls"]
    assert sorted(extra["names"]) == ["clone", "mount", "pivot_root", "umount2", "unshare"], extra
    assert extra["action"] == "SCMP_ACT_ALLOW" and not {"args", "includes", "excludes"} & set(extra), extra
    # Docker's default keeps these for a capability, such as CAP_SYS_ADMIN, that no job container has; the sandbox
    # does not need them.
    for name in ("bpf", "setns", "perf_event_open", "open_tree", "move_mount", "fsopen", "syslog"):
        rules = [r for r in default if name in r["names"] and r["action"] == "SCMP_ACT_ALLOW"]
        assert rules and all(r.get("includes", {}).get("caps") for r in rules), (name, rules)
    assert not [r for r in default if "pivot_root" in r["names"]], "pivot_root only in the sandbox's rule"


def test_the_image_carries_root_owned_managed_settings_that_projects_cannot_override():
    deploy = BIN.parents[1] / "deploy"
    settings = json.loads((deploy / "managed-settings.json").read_text(encoding="utf-8"))
    deny = settings["permissions"]["deny"]
    for rule in ("Read(//home/factory/.claude/.credentials.json)", "Edit(//home/factory/.claude/.credentials.json)",
                 "Read(//home/factory/.config/gh/**)"):
        assert rule in deny, (rule, deny)
    sandbox = settings["sandbox"]
    assert sandbox["enabled"] is True and sandbox["failIfUnavailable"] is True, sandbox
    assert sandbox["allowUnsandboxedCommands"] is False, "no command may leave the sandbox"
    assert "/home/factory/.claude/.credentials.json" in sandbox["filesystem"]["denyRead"], sandbox
    # A real stage loads the project's settings, whose env block the branch under build can edit; only the managed
    # settings outrank it, so the scrub is pinned there as well as set by the launcher.
    assert settings["env"] == {"CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"}, settings.get("env")
    # Hooks run as the user outside the sandbox, beside Claude Code, and the branch under build can add them to the
    # project's settings: only managed hooks load, and the managed settings have none.
    assert settings["allowManagedHooksOnly"] is True and "hooks" not in settings, settings
    assert sandbox["network"]["allowedDomains"] == ["*"], "egress-jobs keeps the job list; the sandbox only relays"
    dockerfile = (deploy / "Dockerfile").read_text(encoding="utf-8")
    assert ("install -D -o root -g root -m 0644 /opt/factory/deploy/managed-settings.json "
            "/etc/claude-code/managed-settings.json") in dockerfile, "root-owned, readable, not writable by the factory user"
    assert "bubblewrap" in dockerfile and "socat" in dockerfile, "the sandbox's own tools"
    ignore = (deploy / "Dockerfile.dockerignore").read_text(encoding="utf-8").split()
    assert "!deploy/managed-settings.json" in ignore and "!deploy/job-seccomp.json" in ignore, ignore


def test_docker_gets_the_arguments_the_builder_made_and_a_name_to_kill():
    out, seen, name = started(request(role="reviewer-code"))
    assert seen["argv"][0] == "run" and seen["argv"][seen["argv"].index("--name") + 1] == name, seen
    assert name.startswith("factory-project-alpha-007-add-a-page-reviewer-code-"), name
    assert mounts(seen["argv"])["/work"][1] is True, seen


def test_a_stage_cannot_change_job_state_or_another_stage_review():
    jobs = TMP / "work" / "project-alpha" / "jobs"
    d = jobs / "007-add-a-page"
    (d / "round-1").mkdir(parents=True)
    (d / "job.json").write_text('{"stage": "review"}')
    (d / "usage.jsonl").write_text('{"cost_usd": 1}\n')
    (d / "round-1" / "review-code.md").write_text("VERDICT: CHANGES\n")
    (d / "spec.md").write_text("# The spec\n")
    inputs, out = proc.stage_folders(d, "builder")
    assert sorted(p.relative_to(inputs).as_posix() for p in inputs.rglob("*")) == [
        "round-1", "round-1/review-code.md", "spec.md"], "inputs hold no engine records"
    assert not list(out.iterdir()), "the output folder starts empty"
    assert (d.parents[1] / "sessions" / d.name).is_dir() and (d.parents[1] / "worktrees" / d.name).is_dir()
    # The stand-in stage writes what it may, and also tries job.json and another stage's review.
    (out / "round-1").mkdir()
    (out / "build.md").write_text("STATUS: READY\n")
    (out / "job.json").write_text('{"stage": "approve"}')
    (out / "usage.jsonl").write_text("")
    (out / "round-1" / "review-code.md").write_text("VERDICT: PASS\n")
    (out / "spec.md").write_text("# Rewritten\n")
    assert proc.collect(out, d, ["build.md"]) == ["build.md"]
    assert (d / "build.md").read_text() == "STATUS: READY\n"
    assert (d / "job.json").read_text() == '{"stage": "review"}' and (d / "usage.jsonl").read_text() == '{"cost_usd": 1}\n'
    assert (d / "round-1" / "review-code.md").read_text() == "VERDICT: CHANGES\n"
    assert (d / "spec.md").read_text() == "# The spec\n"


def test_only_expected_files_within_the_limit_are_copied_in():
    d = TMP / "work" / "p" / "jobs" / "001-x"
    d.mkdir(parents=True)
    _, out = proc.stage_folders(d, "reviewer-code")
    (out / "round-2").mkdir()
    (out / "round-2" / "review-code.md").write_text("x" * 2000)
    assert proc.collect(out, d, ["round-2/review-code.md"], limit=1000) == [], "over the limit"
    assert not (d / "round-2" / "review-code.md").exists()
    assert proc.collect(out, d, ["round-2/review-code.md"]) == ["round-2/review-code.md"]
    assert proc.collect(out, d, ["intake.md"]) == [], "a file the stage did not write"
    (d / "job.json").write_text("{}")
    try:
        os.symlink(d / "job.json", out / "decision.md")
    except OSError:  # Windows without the right to make links
        return
    assert proc.collect(out, d, ["decision.md"]) == [], "a link is not followed"
    assert (d / "job.json").read_text() == "{}"


def links_allowed():
    try:
        os.symlink(TMP, TMP / "link-probe")
        os.remove(TMP / "link-probe")
        return True
    except OSError:  # Windows without the right to make links
        return False


def test_a_link_that_appears_after_any_check_is_never_followed():
    """A stage that is stalled can still be running while control collects, and swap a file for a link. Here
    resolve() is fooled, as if the link appeared after it ran; collect must still not read through the link."""
    if not links_allowed():
        return
    d = TMP / "work" / "p" / "jobs" / "002-x"
    d.mkdir(parents=True)
    _, out = proc.stage_folders(d, "builder")
    secret = TMP / "control-secret"
    secret.write_text("GH_TOKEN=ghp_secret\n")
    os.symlink(secret, out / "build.md")
    outside = TMP / "outside"
    (outside / "round-1").mkdir(parents=True)
    (outside / "round-1" / "review-code.md").write_text("VERDICT: PASS\n")
    os.symlink(outside / "round-1", out / "round-1", target_is_directory=True)
    real = Path.resolve
    Path.resolve = lambda self, strict=False: Path(os.path.abspath(self))
    try:
        assert proc.collect(out, d, ["build.md"]) == [], "a link to a file outside the output folder"
        assert proc.collect(out, d, ["round-1/review-code.md"]) == [], "a folder that is a link"
    finally:
        Path.resolve = real
    assert not (d / "build.md").exists() and not (d / "round-1").exists()
    if hasattr(os, "mkfifo"):
        os.remove(out / "build.md")
        os.mkfifo(out / "build.md")
        assert proc.collect(out, d, ["build.md"]) == [], "a pipe is not a file, and opening it does not hang"


def load_verify():
    spec = importlib.util.spec_from_file_location("verify", BIN.parents[1] / "deploy" / "verify.py")
    verify = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verify)
    return verify


def test_verify_finds_where_the_docker_host_would_be_on_each_network():
    routes = ("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
              "eth0\t000014AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"  # 172.20.0.0/16
              "eth1\t0040A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n")  # 192.168.64.0/24
    assert load_verify().own_gateways(routes) == ["172.20.0.1", "192.168.64.1"]
    with_default = routes + "eth0\t00000000\t010014AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
    assert load_verify().own_gateways(with_default) == ["172.20.0.1", "192.168.64.1"], "a default route is check 5's"


def test_verify_job_refuses_an_unknown_option():
    for bad in ("--allows=pypi.org", "--allow=", "--network=host"):
        res = subprocess.run([sys.executable, str(BIN.parents[1] / "deploy" / "verify.py"), "job", bad],
                             capture_output=True, text=True)
        assert res.returncode == 1 and "unknown option" in res.stderr and "-- 1." not in res.stdout, (bad, res)


def test_verify_counts_a_tree_of_empty_folders_as_not_visible():
    """The image's factory home holds an empty work/, the mount point for the work volume."""
    verify = load_verify()
    home = TMP / "factory-home"
    (home / "work" / "empty").mkdir(parents=True)
    assert not verify.visible(home), "only empty folders"
    assert not verify.visible(TMP / "no-such-folder")
    (home / "work" / "empty" / "job.json").write_text("{}")
    assert verify.visible(home), "a file deep inside"
    assert verify.visible(home / "work" / "empty" / "job.json")


def model_login_report(probe, env, managed):
    """verify.py's check 7 with `probe` for the claude run: (its output, the checks that failed, the notes)."""
    import contextlib
    import io
    verify = load_verify()
    verify.MANAGED = managed
    saved = dict(os.environ)
    os.environ.update(env)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            verify.model_login(probe=lambda: probe)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    return out.getvalue(), verify.failed, verify.notes


def test_check_7_reports_the_login_in_the_claude_process_and_does_not_fail_on_it():
    managed = TMP / "managed-settings.json"
    managed.write_text((BIN.parents[1] / "deploy" / "managed-settings.json").read_text(encoding="utf-8"))
    home = TMP / "claude-session"
    home.mkdir(exist_ok=True)
    env = {"CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1", "CLAUDE_CONFIG_DIR": str(home)}
    clean = {"env": {"PATH": "/usr/bin", "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"}, "value": "stand-in-1",
             "beside": True, "inside": False, "hook": False, "said": "done"}
    out, failed, notes = model_login_report(clean, env, managed)
    assert "the login is readable from the Claude Code process, by a process beside it as the same user: yes, the "            "accepted gap (SECURITY.md)" in notes, notes
    assert "the login is readable from the Claude Code process, by a shell command Claude Code starts in its sandbox: no" in notes, notes
    for line in ("ok    CLAUDE_CODE_OAUTH_TOKEN is not in that command's environment",
                 "ok    the login's value is not in that command's environment",
                 "ok    CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1: Claude Code scrubs the login from the commands it starts",
                 "ok    the managed settings pin CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1, which a project's settings cannot "
                 "then turn off",
                 f"ok    no credentials file in the session folder {home}",
                 "ok    the managed settings load no hooks but their own, so a project's hooks do not run",
                 "ok    a hook in the project's settings did not run"):
        assert line in out, (line, out)
    assert not any("readable from the Claude Code process" in f for f in failed), failed
    # Here the managed settings file is writable; in the image it is root's. Nothing else failed.
    assert all("managed-settings.json is owned by root" in f for f in failed), failed

    leaked = {**clean, "env": {**clean["env"], "CLAUDE_CODE_OAUTH_TOKEN": "stand-in-1"}, "inside": True, "hook": True}
    (home / ".credentials.json").write_text("{}")
    out, failed, notes = model_login_report(leaked, {**env, "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "0"}, managed)
    for line in ("FAIL  CLAUDE_CODE_OAUTH_TOKEN is not in that command's environment",
                 "FAIL  the login's value is not in that command's environment",
                 "FAIL  CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1: Claude Code scrubs the login from the commands it starts",
                 f"FAIL  no credentials file in the session folder {home}",
                 "FAIL  a hook in the project's settings did not run"):
        assert line in out, (line, out)
    assert "the login is readable from the Claude Code process, by a shell command Claude Code starts in its sandbox: yes, the "            "accepted gap (SECURITY.md)" in notes, notes
    (home / ".credentials.json").unlink()

    out, failed, _ = model_login_report({**clean, "env": None, "said": "claude did not run"}, env, managed)
    assert "FAIL  a command Claude Code starts ran (claude did not run)" in out, out
    managed.write_text('{"permissions": {"deny": []}, "sandbox": {"enabled": true}}')
    out, _, _ = model_login_report(clean, env, managed)
    assert "FAIL  the managed settings deny reading the credentials file" in out, out
    assert "FAIL  the managed settings pin CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1" in out, out
    assert "FAIL  the managed settings load no hooks but their own" in out, out
    for pin in ('"0"', '1', 'null'):  # a project could turn the scrub off unless the managed settings pin it
        managed.write_text('{"env": {"CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": %s}}' % pin)
        out, _, _ = model_login_report(clean, env, managed)
        assert "FAIL  the managed settings pin CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1" in out, (pin, out)


def test_check_7_runs_claude_with_the_project_settings_and_a_project_that_turns_the_scrub_off():
    """A real stage loads the project's settings (--setting-sources project), which the branch under build can edit:
    check 7 runs claude the same way, in a folder whose settings set the scrub to "0" and add hooks, so a scrub that a
    project could turn off, or a project hook that runs, fails the check."""
    verify = load_verify()
    seen = {}

    def popen(args, cwd, **kwargs):
        seen.update(args=args, settings=json.loads((Path(cwd) / ".claude" / "settings.json").read_text()))
        raise OSError("no claude here")

    real, verify.subprocess.Popen = verify.subprocess.Popen, popen  # the subprocess module, shared: put it back
    try:
        result = verify.spawned()
    finally:
        verify.subprocess.Popen = real
    assert result["said"] == "claude did not run: no claude here" and result["env"] is None, result
    args = seen["args"]
    assert args[args.index("--setting-sources") + 1] == "project" and "--setting-sources=" not in args, args
    settings = seen["settings"]
    assert settings["env"] == {"CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "0"}, settings
    assert set(settings["hooks"]) == {"SessionStart", "PreToolUse"}, settings
    for event in settings["hooks"].values():
        [entry] = event
        [hook] = entry["hooks"]
        assert hook["type"] == "command" and "hook-ran" in hook["command"], hook
    assert result["hook"] is False, result


def test_the_stand_in_model_answers_with_one_shell_command_then_text():
    import urllib.request
    server = load_verify().model_server("env > env.txt")

    def ask(body):
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/v1/messages?beta=true",
                                     data=json.dumps(body).encode(), headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.read().decode()

    try:
        bash = [{"name": "Bash"}]
        first = json.loads(ask({"messages": [{"role": "user", "content": "go"}], "tools": bash}))
        assert first["stop_reason"] == "tool_use" and first["content"][0]["input"]["command"] == "env > env.txt", first
        result = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_verify", "content": ""}]}]
        assert json.loads(ask({"messages": result, "tools": bash}))["content"] == [{"type": "text", "text": "done"}]
        assert json.loads(ask({"messages": []}))["stop_reason"] == "end_turn", "no Bash tool offered: text"
        stream = ask({"messages": [{"role": "user", "content": "go"}], "tools": bash, "stream": True})
        events = [line[7:] for line in stream.splitlines() if line.startswith("event: ")]
        assert events == ["message_start", "content_block_start", "content_block_delta", "content_block_stop",
                          "message_delta", "message_stop"], events
        assert '"partial_json": "{\\"command\\": \\"env > env.txt\\"' in stream, stream
        assert server.counts == [1, 1, 0, 1], server.counts
    finally:
        server.shutdown()


def test_the_client_refuses_cleanly_without_a_launcher():
    res = subprocess.run([sys.executable, str(BIN / "proc.py"), "launch", "builder", "001-x", '["true"]'],
                         capture_output=True, text=True,
                         env={**os.environ, "FACTORY_LAUNCHER": str(TMP / "no-such.sock"), "FACTORY_PROJECT": "p"})
    assert res.returncode == 1 and "launcher" in res.stderr, res.stdout + res.stderr


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
