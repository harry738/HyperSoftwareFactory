"""Central container limits: the `containers` block of $FACTORY_HOME/config.json says the most any project may do, a
project's config.json picks at or below it, and a project that says nothing gets the base image, the base hosts and
the default limits. Onboarding, every run and the launcher refuse a project outside a limit, naming the setting.

Run from anywhere: python factory/test_container_limits.py
Needs git. Uses stand-ins for docker, gh and claude; needs no Docker, network or model.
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
TMP = Path(tempfile.mkdtemp(prefix="factory-limits-test-"))
HOME = TMP / "factory-home"
FAIL = f"{Path(sys.executable).as_posix()} -c \"import sys; sys.exit(1)\""  # gh and claude: nothing works, nothing runs
os.environ.update(FACTORY_DOCKER=FAIL, FACTORY_JOB_IMAGE="factory-image:test", FACTORY_WORK_VOLUME="factory-work-test",
                  FACTORY_JOB_NETWORK="factory-jobs-test", FACTORY_HOME=str(HOME))
sys.path.insert(0, str(BIN))
loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
loader.exec_module(launcher)
import proc  # noqa: E402  (the launcher put BIN on the path first)

DEFAULTS = {"image": "factory-image:test", "hosts": [], "services": [], "cpus": 2, "memory_mb": 4096, "pids": 512}
CENTRAL = {"images": ["factory-image:test", "factory-image:python"], "hosts": ["registry.npmjs.org", "pypi.org"],
           "cpus": 4, "memory_mb": 8192, "pids": 1024, "service_images": ["postgres:16", "redis:7"]}
OUTSIDE = {"image": ("containers.image", "alpine:3"), "hosts": ("containers.hosts", ["evil.example.com"]),
           "memory_mb": ("containers.memory_mb", 16384),
           "services": ("containers.service_images", [{"name": "db", "image": "mysql:8"}])}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def central(containers=None):
    write(HOME / "config.json", {} if containers is None else {"containers": containers})


def project(name, containers=None, **extra):
    config = {**extra, **({} if containers is None else {"containers": containers})}
    write(HOME / "projects" / name / "config.json", config)


def factory(*args):
    res = subprocess.run([sys.executable, str(BIN / "factory"), *args], capture_output=True, text=True,
                         env={**os.environ, "FACTORY_GH": FAIL, "FACTORY_CLAUDE": FAIL})
    return res.returncode, res.stdout + res.stderr


def source_repo():
    repo = TMP / "source"
    if not repo.exists():
        repo.mkdir()
        for cmd in (["init", "-q", "-b", "main"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                                                     "--allow-empty", "-m", "first"]):
            res = subprocess.run(["git", *cmd], cwd=repo, capture_output=True, text=True)
            assert res.returncode == 0, f"git {cmd} failed: {res.stderr}"
    return repo


def request(**changes):
    return {"project": "project-alpha", "job": "007-add-a-page", "role": "builder",
            "command": ["claude", "-p", "build it"], "env": {}, **changes}


def refused(req):
    try:
        launcher.docker_args(req)
    except launcher.Refused as e:
        return str(e)
    return None


def flag(args, name):
    values = [args[i + 1] for i, a in enumerate(args) if a == name]
    assert len(values) == 1, (name, args)
    return values[0]


def image_of(args):
    """The image: the first argument after the flags, which is where the request's command starts."""
    return args[len(args) - len(request()["command"]) - 1]


def test_a_project_that_sets_nothing_gets_the_base_image_hosts_and_default_limits():
    assert proc.containers({}, {}) == (DEFAULTS, None)
    assert proc.containers({"containers": {}}, {"containers": {}}) == (DEFAULTS, None)
    # A centre that allows more still gives a silent project the defaults and the first permitted image.
    assert proc.containers({"containers": CENTRAL}, {}) == (DEFAULTS, None)
    # A centre that allows less than a default gives it the central limit.
    low = proc.containers({"containers": {"cpus": 1, "memory_mb": 1024, "pids": 64, "images": ["slim:1"]}}, {})
    assert low == ({"image": "slim:1", "hosts": [], "services": [], "cpus": 1, "memory_mb": 1024, "pids": 64}, None), low


def test_a_project_may_pick_from_the_central_lists_and_ask_for_less():
    mine = {"image": "factory-image:python", "hosts": ["pypi.org"], "cpus": 0.5, "memory_mb": 2048, "pids": 128,
            "services": [{"name": "db", "image": "postgres:16", "env": {"POSTGRES_PASSWORD": "test"}},
                         {"name": "cache", "image": "redis:7", "env": {}}]}
    assert proc.containers({"containers": CENTRAL}, {"containers": mine}) == (mine, None)
    at_limit = {"cpus": 4, "memory_mb": 8192, "pids": 1024}
    found, problem = proc.containers({"containers": CENTRAL}, {"containers": at_limit})
    assert problem is None and {k: found[k] for k in at_limit} == at_limit, (found, problem)


def test_a_setting_outside_a_central_limit_is_refused_and_named():
    cases = [({"image": "alpine:3"}, "containers.image"), ({"hosts": ["evil.example.com"]}, "containers.hosts"),
             ({"hosts": ["pypi.org", "github.com"]}, "containers.hosts"), ({"cpus": 8}, "containers.cpus"),
             ({"memory_mb": 16384}, "containers.memory_mb"), ({"pids": 4096}, "containers.pids"),
             ({"memory_mb": 0}, "containers.memory_mb"), ({"pids": True}, "containers.pids"),
             ({"memory_mb": 1.5}, "containers.memory_mb"), ({"hosts": "pypi.org"}, "containers.hosts"),
             ({"image": 5}, "containers.image"), ({"privileged": True}, "containers.privileged")]
    for mine, setting in cases:
        found, problem = proc.containers({"containers": CENTRAL}, {"containers": mine})
        assert found is None and problem and setting in problem, (mine, problem)
    assert "containers" in proc.containers({}, {"containers": []})[1]


def test_a_service_image_outside_the_central_list_is_refused_naming_the_setting():
    for services in ([{"name": "db", "image": "mysql:8"}], [{"name": "db", "image": "postgres:16"},
                                                            {"name": "other", "image": "postgres:17"}]):
        found, problem = proc.containers({"containers": CENTRAL}, {"containers": {"services": services}})
        assert found is None and "containers.services[" in problem and "containers.service_images" in problem, problem
    # A centre that lists no service images permits none.
    found, problem = proc.containers({}, {"containers": {"services": [{"name": "db", "image": "postgres:16"}]}})
    assert found is None and "containers.service_images has none" in problem, problem


def test_a_service_needs_a_plain_name_of_its_own_and_string_values():
    db = {"name": "db", "image": "postgres:16"}
    cases = [("db", "containers.services"), ([5], "containers.services[0]"),
             ([{**db, "command": ["sh"]}], "containers.services[0].command"),
             ([{**db, "volumes": ["/:/host"]}], "containers.services[0].volumes"),
             ([{**db, "name": "Db"}], "containers.services[0].name"),
             ([{**db, "name": "db.example.com"}], "containers.services[0].name"),
             ([{**db, "name": "egress-jobs"}], "containers.services[0].name"),
             ([{**db, "name": "egress-model"}], "containers.services[0].name"),
             ([{**db, "name": "dev-server"}], "containers.services[0].name"),
             ([{**db, "name": "localhost"}], "containers.services[0].name"),
             ([db, db], "containers.services[1].name"),
             ([{**db, "env": {"A": 1}}], "containers.services[0].env"),
             ([{**db, "env": {"NOT A NAME": "x"}}], "containers.services[0].env"),
             ([{**db, "env": ["A=1"]}], "containers.services[0].env")]
    for services, setting in cases:
        found, problem = proc.containers({"containers": CENTRAL}, {"containers": {"services": services}})
        assert found is None and problem and problem.startswith(setting), (services, problem)


def test_an_invalid_central_block_is_refused_and_named():
    for block, setting in (([], "central containers"), ({"images": []}, "central containers.images"),
                           ({"images": "x"}, "central containers.images"), ({"hosts": ["not a host"]}, "central containers.hosts"),
                           ({"cpus": -1}, "central containers.cpus"), ({"service_images": [1]}, "central containers.service_images"),
                           ({"raise": 1}, "central containers.raise")):
        found, problem = proc.containers({"containers": block}, {})
        assert found is None and problem and setting in problem, (block, problem)
    assert proc.containers({"containers": {"service_images": ["postgres:17"]}}, {})[1] is None


def test_onboarding_refuses_a_project_outside_a_central_limit_naming_the_setting():
    central(CENTRAL)
    source = str(source_repo())
    for n, (key, (setting, value)) in enumerate(OUTSIDE.items()):
        name = f"alpha-{n}"
        project(name, {key: value}, repo=source, base_branch="main")
        code, out = factory("onboard", source, "--name", name)
        assert code != 0 and setting in out, (key, out)
        assert "Readiness" not in out, out
    project("alpha-ok", {"image": "factory-image:python", "hosts": ["pypi.org"], "memory_mb": 1024},
            repo=source, base_branch="main")
    code, out = factory("onboard", source, "--name", "alpha-ok")
    assert code == 0 and "Readiness" in out, out
    # The template's own block passes, and a centre lowered below it refuses the project at its next onboarding.
    code, out = factory("onboard", source, "--name", "alpha-new")
    assert code == 0 and "Readiness" in out, out
    assert json.loads((HOME / "projects" / "alpha-new" / "config.json").read_text())["containers"] == {}
    central({**CENTRAL, "images": ["factory-image:test"]})
    code, out = factory("onboard", source, "--name", "alpha-ok")
    assert code != 0 and "containers.image" in out, out


def test_every_run_refuses_a_project_outside_a_central_limit_before_anything_runs():
    central(CENTRAL)
    (HOME / "work" / "beta" / "repo").mkdir(parents=True)  # not a clone: a run that starts stops at its checkout
    for key, (setting, value) in OUTSIDE.items():
        project("beta", {key: value}, base_branch="main")
        code, out = factory("run", "beta")
        assert code != 0 and setting in out, (key, out)
        assert "checkout:" not in out, "nothing may run before the check"
    write(HOME / "config.json", {"runner": "local", "containers": CENTRAL})
    project("beta", {"hosts": ["pypi.org"]}, base_branch="main")
    code, out = factory("run", "beta")  # passes the check, then stops at the checkout this test never made
    assert code != 0 and "checkout:" in out and "containers" not in out, out
    write(HOME / "config.json", {"containers": {"cpus": "lots"}})
    code, out = factory("run", "beta")
    assert code != 0 and "central containers.cpus" in out, out


def test_the_launcher_applies_the_limits_to_every_job_container():
    central(CENTRAL)
    project("project-alpha", {"cpus": 1.5, "memory_mb": 2048, "pids": 256})
    roles = ["builder", "reviewer-code", "setup", "setup-base", "setup-gate", "checks"]
    for role in roles:
        args, _ = launcher.docker_args(request(role=role))
        flags = args[:args.index("factory-image:test")]
        assert flag(flags, "--cpus") == "1.5" and flag(flags, "--pids-limit") == "256", (role, flags)
        assert flag(flags, "--memory") == flag(flags, "--memory-swap") == "2048m", (role, flags)
    args, _ = launcher.docker_args(request(role="bundle", command=proc.git_command("bundle", "007-add-a-page")))
    assert flag(args, "--memory") == "2048m" and flag(args, "--pids-limit") == "256", args
    project("project-alpha")  # silent: the defaults, though the centre allows more
    args, _ = launcher.docker_args(request())
    assert (flag(args, "--cpus"), flag(args, "--memory"), flag(args, "--pids-limit")) == ("2", "4096m", "512"), args


def test_the_launcher_takes_the_image_from_the_central_configuration_never_from_the_request():
    central(CENTRAL)
    project("project-alpha", {"image": "factory-image:python"})
    args, _ = launcher.docker_args(request())
    assert image_of(args) == "factory-image:python" and args.count("factory-image:python") == 1, args
    why = refused(request(image="alpine:3"))
    assert why and "image" in why, why
    # The centre withdraws the image: the launcher refuses the project's next request, naming the setting.
    central({**CENTRAL, "images": ["factory-image:test"]})
    why = refused(request())
    assert why and "containers.image" in why, why
    project("project-alpha", {"memory_mb": 99999})
    assert "containers.memory_mb" in (refused(request()) or ""), refused(request())
    write(HOME / "config.json", {"containers": "open"})
    assert "central containers" in (refused(request()) or "")
    (HOME / "config.json").write_text("{broken", encoding="utf-8")
    assert "config.json" in (refused(request()) or "")
    (HOME / "config.json").unlink()
    project("project-alpha")
    args, _ = launcher.docker_args(request())
    assert image_of(args) == "factory-image:test", "no central file: the base image"


def test_no_job_container_mounts_the_central_configuration():
    central(CENTRAL)
    project("project-alpha")
    for role in [*(p.stem for p in proc.AGENTS.glob("*.md")), "setup", "setup-base", "setup-gate", "checks"]:
        args, _ = launcher.docker_args(request(role=role))
        flags = args[:len(args) - len(request()["command"]) - 1]
        assert not {"-v", "--volume"} & set(flags), (role, flags)
        for i, a in enumerate(flags):
            if a == "--mount":
                fields = dict(f.split("=", 1) if "=" in f else (f, "") for f in flags[i + 1].split(","))
                assert fields["src"] == "factory-work-test", (role, fields)  # the work volume, never the factory home
                assert fields["volume-subpath"].startswith("project-alpha/"), (role, fields)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
