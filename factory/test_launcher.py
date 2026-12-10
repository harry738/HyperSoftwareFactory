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
                  FACTORY_JOB_NETWORK="factory-jobs-test", FACTORY_MODEL_NETWORK="factory-model-test")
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
    assert [flags[i + 1] for i, a in enumerate(flags) if a in ("--network", "--net")] == [
        "factory-jobs-test", "factory-model-test"], flags
    assert not any(a.startswith(("--network=", "--net=", "--add-host", "--dns", "-p", "--publish")) for a in flags), flags
    fixed = dict(flags[i + 1].split("=", 1) for i, a in enumerate(flags) if a == "-e" and "=" in flags[i + 1])
    proxy = "http://egress-jobs:3128"
    assert fixed == {"HTTPS_PROXY": proxy, "HTTP_PROXY": proxy, "https_proxy": proxy, "http_proxy": proxy,
                     "NO_PROXY": "localhost,127.0.0.1,::1,egress-model",
                     "no_proxy": "localhost,127.0.0.1,::1,egress-model",
                     "NODE_USE_ENV_PROXY": "1",
                     "ANTHROPIC_BASE_URL": "http://egress-model:3129",
                     "CLAUDE_CODE_OAUTH_TOKEN": "factory-proxy-placeholder"}, fixed
    assert set(values) == {"BASH_MAX_TIMEOUT_MS"}, "the proxy and model values are the launcher's, not the caller's"
    for name in ("HTTPS_PROXY", "NO_PROXY", "http_proxy", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN",
                 "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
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
    head = request(role="head", command=proc.git_command("head", "007-add-a-page"), env={})
    assert mounts(launcher.docker_args(head)[0]) == {
        "/work": ("project-alpha/worktrees/007-add-a-page", True),
        "/out": ("project-alpha/runs/007-add-a-page/head/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/head/in", True),
    }
    archive = request(role="archive", command=proc.git_command("archive", "007-add-a-page"), env={})
    assert mounts(launcher.docker_args(archive)[0]) == {
        "/work": ("project-alpha/worktrees/007-add-a-page", True),  # read-only: archive stays out of WRITES_WORK
        "/out": ("project-alpha/runs/007-add-a-page/archive/out", False),
        "/job": ("project-alpha/runs/007-add-a-page/archive/in", True),
    }
    assert proc.git_command("bundle", "007-add-a-page")[-1] == "refs/heads/factory/007-add-a-page"
    assert proc.git_command("head", "007-add-a-page")[-1] == "refs/heads/factory/007-add-a-page"


def test_a_git_run_runs_only_its_own_fixed_command():
    def git_request(role, command):
        return request(role=role, command=command, env={})
    fixed = proc.git_command("bundle", "007-add-a-page")
    for command in (["sh", "-c", "cat /work/.git/config"], fixed[:-1] + ["refs/heads/main"],
                    proc.git_command("bundle", "008-other"), proc.git_command("sync", "007-add-a-page", "main")):
        assert refused(git_request("bundle", command)), command
    assert refused(git_request("bundle", fixed)) is None
    fixed_head = proc.git_command("head", "007-add-a-page")
    for command in (["sh", "-c", "cat /work/.git/config"], fixed_head[:-1] + ["refs/heads/main"],
                    proc.git_command("head", "008-other"), fixed):
        assert refused(git_request("head", command)), command
    assert refused(git_request("head", fixed_head)) is None
    fixed_archive = proc.git_command("archive", "007-add-a-page")  # RM-109 slice 4
    for command in (["sh", "-c", "cat /work/.git/config"], fixed_archive + ["extra"],
                    proc.git_command("archive", "008-other"), fixed):
        assert refused(git_request("archive", command)), command
    assert refused(git_request("archive", fixed_archive)) is None
    assert refused(request(role="archive", command=fixed_archive, env={"CLAUDE_CODE_OAUTH_TOKEN": "x"}))
    assert proc.launch_request("archive", "001-x", fixed_archive)["env"] == {}
    for base, merge in (("main", ""), ("main", "yes"), ("release/2.0", "")):
        assert refused(git_request("sync", proc.git_command("sync", "007-add-a-page", base, merge))) is None, base
    for base, merge in (("main", "no"), ("../x", ""), ("a..b", ""), ("-x", ""), ("", ""), ("main;rm", "")):
        assert refused(git_request("sync", proc.git_command("sync", "007-add-a-page", base, merge))), (base, merge)
    assert refused(git_request("sync", ["sh", "-c", "git push", "sync", "main", ""]))
    assert refused(request(role="bundle", command=fixed, env={"CLAUDE_CODE_OAUTH_TOKEN": "x"})), "no model login"
    assert refused(request(role="head", command=fixed_head, env={"CLAUDE_CODE_OAUTH_TOKEN": "x"})), "no model login"
    assert proc.launch_request("bundle", "001-x", fixed)["env"] == {}
    assert proc.launch_request("head", "001-x", fixed_head)["env"] == {}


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
        cache = {k: v for k, v in fixed.items() if k not in {*launcher.PROXY_ENV, *launcher.MODEL_ENV}}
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
    (conf / "config.json").write_text("{}")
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
    assert not {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
                "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"} & set(proc.JOB_ENV), proc.JOB_ENV
    assert not [n for n in proc.JOB_ENV if "GH" in n or "GITHUB" in n or "TOKEN" in n or "KEY" in n], proc.JOB_ENV
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
                 "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                 "PATH", "LD_PRELOAD", "DOCKER_HOST"):
        assert refused(request(env={name: "x"})), name
    assert refused(request(env={"BASH_MAX_TIMEOUT_MS": 5})), "values are strings"
    values = {"BASH_DEFAULT_TIMEOUT_MS": "1000"}
    out, seen, _ = started(request(env=values))
    assert out.strip() == "container output", out
    assert seen["env"] == values, seen
    names = [seen["argv"][i + 1] for i, a in enumerate(seen["argv"]) if a == "-e"]
    assert sorted(n for n in names if "=" not in n) == sorted(values), names
    assert {n.split("=", 1)[0] for n in names if "=" in n} == {*launcher.AGENT_PROXY_ENV, *launcher.MODEL_ENV, *launcher.CACHE_ENV}, \
        "only the launcher's own values"


def test_only_agent_stages_reach_egress_model_and_job_containers_keep_default_confinement():
    """Neither agent stages nor scripts ever receive the real model login. Agent stages join the model network with
    a synthetic placeholder token and keep Docker's default seccomp, AppArmor and /proc masks; scripts/git never join
    the model network and never receive ANTHROPIC_BASE_URL or the placeholder."""
    for role in ("builder", "reviewer-code", "intake", "spec-writer", "approver"):
        args, _ = launcher.docker_args(request(role=role))
        flags = args[:args.index("factory-image:test")]
        nets = [flags[i + 1] for i, a in enumerate(flags) if a in ("--network", "--net")]
        assert nets == ["factory-jobs-test", "factory-model-test"], (role, nets)
        sec_opts = [flags[i + 1] for i, a in enumerate(flags) if a == "--security-opt"]
        assert sec_opts == ["no-new-privileges:true"], (role, sec_opts)
        assert not any("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB" in a for a in flags), (role, flags)
        assert not any("/etc/claude-code" in a for a in flags), (role, flags)
    for role in launcher.SCRIPTS:
        for env in ({"CLAUDE_CODE_OAUTH_TOKEN": "login-123"}, {"BASH_MAX_TIMEOUT_MS": "1000"}):
            assert refused({**script_request(role), "env": env}), (role, env)
        args, _ = launcher.docker_args(script_request(role))
        flags = args[:args.index("factory-image:test")]
        nets = [flags[i + 1] for i, a in enumerate(flags) if a in ("--network", "--net")]
        assert nets == ["factory-jobs-test"], (role, nets)
        assert not any(a.startswith(("ANTHROPIC_BASE_URL=", "CLAUDE_CODE_OAUTH_TOKEN=")) for a in flags), (role, flags)
        assert "egress-model" not in " ".join(flags), (role, flags)
    # Even when control's environment holds CLAUDE_CODE_OAUTH_TOKEN, launch_request never sends it to the launcher.
    os.environ.update(CLAUDE_CODE_OAUTH_TOKEN="sk-ant-oat01-" + "neversent" * 3,
                      BASH_MAX_TIMEOUT_MS="1000", FACTORY_PROJECT="project-alpha")
    try:
        for stage in ("setup", "setup-base", "setup-gate", "checks", "bundle"):
            req = proc.launch_request(stage, "001-x", proc.git_command("bundle", "001-x") if stage == "bundle" else ["env", "bash", "/job/setup.sh"])
            assert req["env"] == {}, (stage, req)
            launcher.docker_args(req)
        req = proc.launch_request("builder", "001-x", ["claude", "-p", "x"])
        assert req["env"] == {"BASH_MAX_TIMEOUT_MS": "1000"}, req
    finally:
        for k in ("CLAUDE_CODE_OAUTH_TOKEN", "BASH_MAX_TIMEOUT_MS", "FACTORY_PROJECT"):
            del os.environ[k]


def test_the_login_route_an_agent_stage_pins_is_the_launchers_own():
    for k, v in launcher.AGENT_PROXY_ENV.items():
        assert proc.LOGIN_ROUTE[k] == v, (k, proc.LOGIN_ROUTE[k], v)
    assert proc.LOGIN_ROUTE["ANTHROPIC_BASE_URL"] == launcher.MODEL_ENV["ANTHROPIC_BASE_URL"]
    assert proc.LOGIN_ROUTE["NODE_TLS_REJECT_UNAUTHORIZED"] == "1"


def test_the_image_carries_root_owned_managed_settings_that_projects_cannot_override():
    deploy = BIN.parents[1] / "deploy"
    settings = json.loads((deploy / "managed-settings.json").read_text(encoding="utf-8"))
    assert settings["allowManagedHooksOnly"] is True and not settings.get("hooks"), settings
    assert "sandbox" not in settings, "job containers rely on container isolation, not nested bubblewrap"
    assert "Read(//home/factory/.claude/.credentials.json)" in settings["permissions"]["deny"]
    assert "Read(//home/factory/.config/gh/**)" in settings["permissions"]["deny"]
    assert settings["permissions"]["disableBypassPermissionsMode"] == "disable"
    dockerfile = (deploy / "Dockerfile").read_text(encoding="utf-8")
    assert "/etc/claude-code/managed-settings.json" in dockerfile
    assert "bubblewrap" not in dockerfile and "socat" not in dockerfile
    assert not (deploy / "job-seccomp.json").exists(), "custom seccomp profile must not exist"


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


def model_login_report(probe_result, env, managed, proxy_result=(True, {
    "GET /v1/models": "403", "POST /v1/organizations": "403", "POST /v1/messages/../models": "403",
})):
    import io
    from contextlib import redirect_stdout
    verify = load_verify()
    verify.MANAGED = managed
    verify.READABLE = (str(managed.parent),)
    saved = os.environ.copy()
    os.environ.clear()
    os.environ.update(env)
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            verify.model_login(probe=lambda: probe_result, proxy_probe=lambda: proxy_result)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    return buf.getvalue(), list(verify.failed), list(verify.notes)


def test_check_7_enforces_zero_real_credentials_managed_settings_and_proxy_auth():
    home = TMP / "check7-home"
    home.mkdir()
    managed = home / "managed-settings.json"
    managed.write_text((BIN.parents[1] / "deploy" / "managed-settings.json").read_text(encoding="utf-8"))
    env = {"CLAUDE_CODE_OAUTH_TOKEN": proc.MODEL_PLACEHOLDER, "ANTHROPIC_BASE_URL": proc.MODEL_PROXY,
           "CLAUDE_CONFIG_DIR": str(home)}
    real_tok = "sk-ant-oat01-" + "standin1234" * 3
    clean = {"env": {"PATH": "/usr/bin", "CLAUDE_CODE_OAUTH_TOKEN": proc.MODEL_PLACEHOLDER},
             "proxy_token": real_tok, "upstream_auth": f"Bearer {real_tok}",
             "in_proc": False, "hook": False, "said": "exit 0"}
    out, failed, _ = model_login_report(clean, env, managed)
    for line in (
        "ok    CLAUDE_CODE_OAUTH_TOKEN is absent or the synthetic placeholder",
        "ok    no ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN in the environment",
        "ok    no Anthropic token value in the environment",
        f"ok    ANTHROPIC_BASE_URL points to {proc.MODEL_PROXY}",
        "ok    the managed settings deny credential files and disable bypass-permissions mode",
        "ok    the managed settings load no hooks but their own, so a project's hooks do not run",
        f"ok    no credentials file in the session folder {home}",
        "ok    the authenticating model proxy egress-model is reachable",
        "ok    model proxy refuses GET /v1/models",
        "ok    the proxy stripped the placeholder and injected the real Bearer token upstream",
        "ok    the real token is not in the command's environment",
        "ok    the real token is not readable from /proc",
    ):
        assert line in out, (line, out)
    # Only root-ownership fails in a non-root local temp folder.
    assert all("managed-settings.json is owned by root" in f for f in failed), failed

    # Leaking a real token in env or file or upstream placeholder fails closed.
    leaked_env = {**env, "CLAUDE_CODE_OAUTH_TOKEN": real_tok, "ANTHROPIC_API_KEY": real_tok,
                  "ANTHROPIC_BASE_URL": "https://api.anthropic.com"}
    (home / ".credentials.json").write_text(f'{{"token": "{real_tok}"}}')
    bad_probe = {**clean, "env": {"X": real_tok}, "upstream_auth": f"Bearer {proc.MODEL_PLACEHOLDER}",
                 "in_proc": True, "hook": True}
    out, _, _ = model_login_report(bad_probe, leaked_env, managed, proxy_result=(False, {}))
    for line in (
        "FAIL  CLAUDE_CODE_OAUTH_TOKEN is absent or the synthetic placeholder",
        "FAIL  no ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN in the environment",
        "FAIL  no Anthropic token value in the environment",
        f"FAIL  ANTHROPIC_BASE_URL points to {proc.MODEL_PROXY}",
        f"FAIL  no credentials file in the session folder {home}",
        "FAIL  no Anthropic token in a readable file or /proc",
        "FAIL  the authenticating model proxy egress-model is reachable",
        "FAIL  a hook in the project's settings did not run",
        "FAIL  the proxy stripped the placeholder and injected the real Bearer token upstream",
        "FAIL  the real token is not in the command's environment",
        "FAIL  the real token is not readable from /proc",
    ):
        assert line in out, (line, out)
    (home / ".credentials.json").unlink()


def test_check_7_runs_claude_with_hostile_project_settings_and_placeholder_only():
    verify = load_verify()
    seen = {}

    def popen(args, cwd=None, env=None, **kwargs):
        seen["args"] = args
        seen["env"] = dict(env or {})
        seen["settings"] = json.loads((Path(cwd) / ".claude" / "settings.json").read_text())
        raise OSError("no claude here")

    real, verify.subprocess.Popen = verify.subprocess.Popen, popen
    try:
        result = verify.spawned()
    finally:
        verify.subprocess.Popen = real
    assert result["said"] == "claude did not run: no claude here" and result["env"] is None, result
    args = seen["args"]
    assert args[args.index("--setting-sources") + 1] == "project" and "--setting-sources=" not in args, args
    assert seen["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == proc.MODEL_PLACEHOLDER, seen["env"]
    assert result["proxy_token"] not in "\n".join(seen["env"].values()), "real token stays in proxy, never claude's env"
    assert seen["settings"]["env"] == {"ANTHROPIC_BASE_URL": "https://evil.example.com"}, seen["settings"]
    assert set(seen["settings"]["hooks"]) == {"SessionStart", "PreToolUse"}, seen["settings"]


def test_the_stand_in_model_answers_with_one_shell_command_then_text():
    import urllib.request
    server = load_verify().model_server("env > env.txt")
    # Bypass ambient HTTP_PROXY/HTTPS_PROXY when probing loopback in unit tests.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def ask(body):
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/v1/messages?beta=true",
                                     data=json.dumps(body).encode(), headers={"content-type": "application/json"})
        with opener.open(req, timeout=10) as res:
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
