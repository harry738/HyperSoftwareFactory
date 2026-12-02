"""Test services: a project declares the services its checks need, each an image from the central list, and the
launcher starts them, and a page reviewer's dev server, on a network private to the run, then removes them with it.

Run from anywhere: python factory/test_services.py
Uses a stand-in for docker that records every call; needs no Docker, network or model.
factory/test_services_docker.py runs the same for real where Docker is available.
"""

import importlib.machinery
import importlib.util
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-services-test-"))
HOME = TMP / "factory-home"
CALLS = TMP / "docker-calls.jsonl"
FAKE_DOCKER = TMP / "fake_docker.py"
# The stand-in appends each call's arguments as a line. An attached `run` prints a line and exits FAKE_EXIT, after
# FAKE_SLEEP seconds unless `kill` stops it first; `run -d` of FAKE_FAIL_IMAGE fails; `ps` and `network ls` print FAKE_LEFT;
# `network inspect` prints FAKE_GATEWAY.
# A dev server marks the working copy it mounts and fails when another already has, as `next dev` does.
FAKE_DOCKER.write_text(r'''
import json, os, sys, time
args = sys.argv[1:]
with open(os.environ["FAKE_DOCKER_CALLS"], "a") as f:
    f.write(json.dumps(args) + "\n")
killed = os.environ["FAKE_DOCKER_CALLS"] + ".killed-"
if args[:1] == ["kill"]:  # stops the attached run of that container, as docker kill does
    open(killed + args[1], "w").close()
if args[:1] == ["run"] and "-d" not in args:
    print("container output", flush=True)
    end = time.monotonic() + float(os.environ.get("FAKE_SLEEP", "0"))
    while time.monotonic() < end:
        if os.path.exists(killed + args[args.index("--name") + 1]):
            sys.exit(137)
        time.sleep(0.1)
    sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
if args[:1] == ["run"] and "factory.service=dev-server" in args:
    work = next(a for a in args if "dst=/work" in a).replace("/", "_").replace(",", "_").replace("=", "_")
    try:
        open(os.environ["FAKE_DOCKER_CALLS"] + ".dev-server-" + work, "x").close()
    except FileExistsError:
        print("another dev server is running in this folder", file=sys.stderr)
        sys.exit(1)
if args[:1] == ["run"] and os.environ.get("FAKE_FAIL_IMAGE") in args:
    print("Unable to find image", file=sys.stderr)
    sys.exit(125)
if args[:1] == ["ps"] or args[:2] == ["network", "ls"]:
    print(os.environ.get("FAKE_LEFT", ""))
if args[:2] == ["network", "inspect"]:
    gateway = os.environ.get("FAKE_GATEWAY")
    print(json.dumps([{"Subnet": "192.168.0.0/20", **({"Gateway": gateway} if gateway else {})}]))
''')
os.environ.update(FACTORY_DOCKER=f"{Path(sys.executable).as_posix()} {FAKE_DOCKER.as_posix()}",
                  FAKE_DOCKER_CALLS=str(CALLS), FACTORY_JOB_IMAGE="factory-image:test",
                  FACTORY_WORK_VOLUME="factory-work-test", FACTORY_JOB_NETWORK="factory-jobs-test",
                  FACTORY_MODEL_NETWORK="factory-model-test", FACTORY_HOME=str(HOME))
sys.path.insert(0, str(BIN))
loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
loader.exec_module(launcher)
import proc  # noqa: E402  (the launcher put BIN on the path first)

CENTRAL = {"service_images": ["postgres:16", "redis:7"]}
DB = {"name": "db", "image": "postgres:16", "env": {"POSTGRES_PASSWORD": "test"}}
CACHE = {"name": "cache", "image": "redis:7"}
DEV = ["node", "server.js", "--port", "{port}"]
PORTS = {"base": 5100, "step": 10}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def configure(services=(), **extra):
    write(HOME / "config.json", {"containers": CENTRAL})
    write(HOME / "projects" / "project-alpha" / "config.json",
          {"containers": {"services": list(services)}, "ports": PORTS, **extra})


def request(**changes):
    return {"project": "project-alpha", "job": "007-add-a-page", "role": "checks",
            "command": ["env", "bash", "/job/checks.sh"], "env": {}, **changes}


def calls():
    return [json.loads(line) for line in CALLS.read_text().splitlines()] if CALLS.exists() else []


def flag_values(args, name):
    return [args[i + 1] for i, a in enumerate(args) if a == name]


def env_of(args):
    return dict(v.split("=", 1) for v in flag_values(args, "-e") if "=" in v)


def job_flags(args):
    return args[:len(args) - len(request()["command"]) - 1]


def test_a_run_without_services_gets_no_private_network():
    configure()
    for role in ("checks", "builder", "reviewer-ux"):
        args, _, companions = launcher.plan(request(role=role))
        expected_nets = ["factory-jobs-test"] if role in launcher.SCRIPTS else ["factory-jobs-test", "factory-model-test"]
        expected_no_proxy = "localhost,127.0.0.1,::1" if role in launcher.SCRIPTS else "localhost,127.0.0.1,::1,egress-model"
        assert companions == [] and flag_values(args, "--network") == expected_nets, (role, args)
        assert env_of(args)["NO_PROXY"] == expected_no_proxy, args
        assert not any(a.startswith("factory.run=") for a in args), args


def test_each_service_starts_on_a_network_private_to_the_run_with_no_volume():
    configure([DB, CACHE])
    args, _, companions = launcher.plan(request())
    name = args[args.index("--name") + 1]
    create, *services = companions
    assert create[len(launcher.DOCKER):len(launcher.DOCKER) + 3] == ["network", "create", "--internal"], create
    assert create[-1] == name and "com.docker.network.bridge.gateway_mode_ipv4=isolated" in create, create
    assert f"factory.run={name}" in create and "factory.volume=factory-work-test" in create, create
    assert "factory.volume=factory-work-test" in job_flags(args), args
    assert len(services) == 2
    for svc, declared in zip(services, (DB, CACHE)):
        run = svc[len(launcher.DOCKER):]
        assert run[:3] == ["run", "-d", "--rm"], run
        assert flag_values(run, "--network") == [name], "on the run's private network only"
        assert flag_values(run, "--network-alias") == [declared["name"]], "reachable by its declared name"
        assert run[-1] == declared["image"], "the declared image, and no command"
        assert env_of(run) == declared.get("env", {}), run
        for forbidden in ("--mount", "-v", "--volume", "--volumes-from", "-p", "--publish", "-P", "--privileged",
                          "--cap-add", "--pid", "--ipc", "--userns"):
            assert forbidden not in run, (forbidden, run)
        assert not any(a.startswith(("--network=", "--mount=", "--volume=", "--publish=")) for a in run), run
        assert "no-new-privileges:true" in run and flag_values(run, "--memory") == flag_values(args, "--memory"), run
        assert f"factory.run={name}" in run and f"factory.service={declared['name']}" in run, run
        assert "factory.volume=factory-work-test" in run, "labelled with its launcher's work volume, for sweep"
    assert flag_values(job_flags(args), "--network") == ["factory-jobs-test", name], "the job joins it too"
    assert env_of(args)["NO_PROXY"] == env_of(args)["no_proxy"] == "localhost,127.0.0.1,::1,db,cache", \
        "its commands reach the services directly, not through the proxy"
    other, _, _ = launcher.plan(request())
    assert other[other.index("--name") + 1] != name, "each run has a network of its own"
    another_job, _, _ = launcher.plan(request(job="008-other"))
    assert name not in another_job, "another job's container is never on this run's network"


def test_only_runs_that_run_project_checks_or_pages_get_the_services():
    configure([DB])
    for role in sorted(proc.SERVICE_ROLES):
        _, _, companions = launcher.plan(request(role=role, command=["true"]))
        assert len(companions) == 2, role
    for role in ("reviewer-code", "reviewer-security", "intake", "spec-writer", "approver"):
        args, _, companions = launcher.plan(request(role=role, command=["true"]))
        assert companions == [] and flag_values(args, "--network") == ["factory-jobs-test", "factory-model-test"], role
    for role in ("bundle", "sync"):
        cmd = proc.git_command(role, "007-add-a-page", "main", "") if role == "sync" else proc.git_command(role, "007-add-a-page")
        args, _, companions = launcher.plan(request(role=role, command=cmd))
        assert companions == [], role


def test_a_service_image_outside_the_central_list_refuses_the_run_and_starts_nothing():
    configure([{"name": "db", "image": "mysql:8"}])
    CALLS.unlink(missing_ok=True)
    try:
        launcher.start(request())
        raise AssertionError("started")
    except launcher.Refused as e:
        assert "containers.services[0].image" in str(e) and "containers.service_images" in str(e), e
    assert calls() == [], "nothing starts for a refused request"


def test_a_page_reviewer_gets_its_own_jobs_dev_server_on_its_private_network():
    configure([DB], dev_server=DEV)
    args, _, companions = launcher.plan(request(role="reviewer-ux", command=["claude"]))
    name = companions[0][-1]
    assert name == "factory-project-alpha-007-add-a-page-pages", "named after the job: both page reviewers share it"
    assert flag_values(job_flags(args), "--network") == ["factory-jobs-test", "factory-model-test", name], args
    ui, _, ui_companions = launcher.plan(request(role="reviewer-ui", command=["claude"]))
    assert [flag_values(c, "--name") + c[-1:] for c in ui_companions] == [flag_values(c, "--name") + c[-1:] for c in companions] \
        and flag_values(job_flags(ui), "--network") == ["factory-jobs-test", "factory-model-test", name], \
        "the job's other page reviewer joins the same network, with the same services and dev server"
    dev = companions[-1][len(launcher.DOCKER):]
    assert args[-1:] == ["claude"], "the reviewer runs its own command, beside the dev server"
    port = PORTS["base"] + PORTS["step"] * 7 + 1
    assert dev[-len(DEV) - 1:] == ["factory-image:test", "node", "server.js", "--port", str(port)], dev
    assert flag_values(dev, "--network") == [name] and flag_values(dev, "--network-alias") == [proc.DEV_SERVER], dev
    for pair in (["--user", "10001:10001"], ["--cap-drop", "ALL"], ["--workdir", "/work"]):
        assert any(dev[i:i + 2] == pair for i in range(len(dev))), (pair, dev)
    assert "--read-only" in dev, dev
    work = [m for m in flag_values(dev, "--mount")]
    assert len(work) == 1 and "dst=/work" in work[0] and "volume-subpath=project-alpha/worktrees/007-add-a-page" in work[0], work
    assert env_of(args)["NO_PROXY"].endswith(",db,dev-server"), args
    assert proc.login_route(proc.run_hosts("reviewer-ux", proc.containers({"containers": CENTRAL}, {"containers": {"services": [DB]}})[0],
                                           {"dev_server": DEV}))["NO_PROXY"] == env_of(args)["NO_PROXY"], \
        "run pins the same NO_PROXY as the launcher sets"
    other, _, other_companions = launcher.plan(request(role="reviewer-ux", job="012-other", command=["claude"]))
    assert name not in other and other_companions[-1][-1] == str(PORTS["base"] + PORTS["step"] * 12 + 1), \
        "another job's reviewer gets its own dev server on its own network"
    _, _, companions = launcher.plan(request(role="reviewer-code", command=["claude"]))
    assert companions == [], "only the page reviewers get a dev server"
    configure(dev_server=DEV)
    _, _, companions = launcher.plan(request(role="reviewer-ui", command=["claude"]))
    assert len(companions) == 2 and companions[-1][-1] == str(port), "a dev server alone gets a network too"
    configure(dev_server="node server.js")
    try:
        launcher.plan(request(role="reviewer-ui", command=["claude"]))
        raise AssertionError("planned")
    except launcher.Refused as e:
        assert "dev_server" in str(e), e


def served(req, hang_up_after_first_frame=False):
    """Send one request through handle() on a socket pair, as the engine's client does; the exit code, or None when
    the caller hung up."""
    ours, theirs = socket.socketpair()
    worker = threading.Thread(target=launcher.handle, args=(theirs,))
    worker.start()
    ours.sendall(json.dumps(req).encode() + b"\n")
    f, code = ours.makefile("rb"), None
    while True:
        (n,) = struct.unpack(">I", f.read(4))
        if n == 0:
            code = struct.unpack(">i", f.read(4))[0]
            break
        f.read(n)
        if hang_up_after_first_frame:
            break
    f.close()
    ours.close()
    worker.join(30)
    assert not worker.is_alive()
    return code


def removed(name):
    """Whether the calls removed the run's containers (found by its label) and then its network."""
    seen = calls()
    ps = [i for i, c in enumerate(seen) if c[:2] == ["ps", "-aq"] and f"label=factory.run={name}" in c]
    rm = [i for i, c in enumerate(seen) if c[:2] == ["network", "rm"] and c[-1] == name]
    return bool(ps and rm and ps[0] < rm[0])


def run_name():
    return next(c[c.index("--name") + 1] for c in calls() if c[:1] == ["run"] and "-d" not in c)


def test_services_and_their_network_go_when_the_run_ends_passes_fails_or_is_killed():
    configure([DB, CACHE])
    for exit_code in (0, 1):
        CALLS.unlink(missing_ok=True)
        os.environ["FAKE_EXIT"] = str(exit_code)
        try:
            assert served(request()) == exit_code
        finally:
            del os.environ["FAKE_EXIT"]
        seen = calls()
        order = [c[0] if c[0] != "network" else " ".join(c[:2]) for c in seen]
        assert order[:5] == ["network create", "network inspect", "run", "run", "run"], order
        assert [c for c in seen if c[:1] == ["run"]][-1][-3:] == request()["command"], "the job container comes last"
        assert removed(run_name()), seen
    CALLS.unlink(missing_ok=True)
    os.environ["FAKE_SLEEP"] = "20"
    try:
        start = time.monotonic()
        assert served(request(), hang_up_after_first_frame=True) is None
        assert time.monotonic() - start < 15, "hanging up does not wait for the container"
    finally:
        del os.environ["FAKE_SLEEP"]
    name = run_name()
    assert any(c[:2] == ["kill", name] for c in calls()), calls()
    assert removed(name), calls()


def test_a_jobs_two_page_reviewers_at_once_share_one_dev_server_until_the_last_ends():
    configure([DB], dev_server=DEV)
    CALLS.unlink(missing_ok=True)
    for lock in TMP.glob(CALLS.name + ".dev-server-*"):
        lock.unlink()
    codes = {}
    reviewers = [threading.Thread(target=lambda r=r: codes.update({r: served(request(role=r, command=["claude"]))}))
                 for r in ("reviewer-ux", "reviewer-ui")]
    os.environ["FAKE_SLEEP"] = "4"
    try:
        for t in reviewers:
            t.start()
            time.sleep(1)  # the second starts while the first runs
        for t in reviewers:
            t.join(60)
    finally:
        del os.environ["FAKE_SLEEP"]
    assert codes == {"reviewer-ux": 0, "reviewer-ui": 0}, (codes, calls())
    seen = calls()
    net = "factory-project-alpha-007-add-a-page-pages"
    creates = [c for c in seen if c[:2] == ["network", "create"]]
    devs = [c for c in seen if c[:1] == ["run"] and "factory.service=dev-server" in c]
    assert len(creates) == 1 and creates[0][-1] == net, creates
    assert len(devs) == 1, "one dev server in the job's working copy, not one per reviewer"
    jobs = [c for c in seen if c[:1] == ["run"] and "-d" not in c]
    assert len(jobs) == 2 and all(flag_values(c, "--network")[-1] == net for c in jobs), jobs
    downs = [c for c in seen if c[:2] == ["ps", "-aq"] and f"label=factory.run={net}" in c]
    assert len(downs) == 1 and removed(net), "removed once, when the last reviewer ended, not when the first did"
    assert not launcher.NETWORKS, "nothing is left on record"
    CALLS.unlink(missing_ok=True)
    for lock in TMP.glob(CALLS.name + ".dev-server-*"):
        lock.unlink()
    assert served(request(role="reviewer-ux", command=["claude"])) == 0, calls()
    assert removed(net), "a later review starts it afresh and removes it again"


def test_a_service_that_does_not_start_refuses_the_run_and_leaves_nothing():
    configure([DB, CACHE])
    CALLS.unlink(missing_ok=True)
    os.environ["FAKE_FAIL_IMAGE"] = "redis:7"
    try:
        assert served(request()) == 2
    finally:
        del os.environ["FAKE_FAIL_IMAGE"]
    seen = calls()
    assert not any(c[:1] == ["run"] and "-d" not in c for c in seen), "the job container never starts"
    name = next(c[-1] for c in seen if c[:2] == ["network", "create"])
    assert removed(name), seen


def test_a_private_network_with_an_address_on_the_docker_host_refuses_the_run():
    configure([DB])
    CALLS.unlink(missing_ok=True)
    os.environ["FAKE_GATEWAY"] = "192.168.0.1"  # an engine that ignored gateway_mode_ipv4=isolated
    try:
        assert served(request()) == 2
    finally:
        del os.environ["FAKE_GATEWAY"]
    seen = calls()
    assert not any(c[:1] == ["run"] for c in seen), "no service and no job container starts"
    name = next(c[-1] for c in seen if c[:2] == ["network", "create"])
    assert removed(name), seen


def test_the_launcher_removes_what_a_previous_launcher_left_when_it_starts():
    CALLS.unlink(missing_ok=True)
    os.environ["FAKE_LEFT"] = "left1\nleft2"
    try:
        launcher.sweep()
    finally:
        del os.environ["FAKE_LEFT"]
    seen = calls()
    # Only what launchers on its own work volume left: another launcher's live runs on the same Docker host stay.
    mine = ["--filter", "label=factory.run", "--filter", "label=factory.volume=factory-work-test"]
    assert ["ps", "-aq", *mine] in seen, seen
    assert ["rm", "-f", "-v", "left1", "left2"] in seen, seen
    assert ["network", "ls", "-q", *mine] in seen, seen
    assert all(c[-1] == mine[-1] for c in seen if c[:1] == ["ps"] or c[:2] == ["network", "ls"]), seen
    assert ["network", "rm", "left1"] in seen and ["network", "rm", "left2"] in seen, seen


def test_a_local_run_with_services_is_refused_naming_the_setting():
    configure([DB])
    write(HOME / "config.json", {"containers": CENTRAL})  # no runner: local
    (HOME / "work" / "project-alpha" / "repo").mkdir(parents=True, exist_ok=True)
    fail = f"{Path(sys.executable).as_posix()} -c \"import sys; sys.exit(1)\""
    res = subprocess.run([sys.executable, str(BIN / "factory"), "run", "project-alpha"], capture_output=True, text=True,
                         env={**os.environ, "FACTORY_GH": fail, "FACTORY_CLAUDE": fail})
    out = res.stdout + res.stderr
    assert res.returncode != 0 and "containers.services" in out and "docker" in out, out
    assert "checkout:" not in out, "nothing may run before the check"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
