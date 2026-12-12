"""The launcher's `lab` field (RM-088, design slice 4a): which lab's model network and placeholder a job container
gets, decided by the launcher from the configs it reads itself, never by the caller.

Run from anywhere: python factory/test_launcher_labs.py
Needs no Docker, no network and no model: plan() only builds arguments, with a stand-in for the docker command.
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-launcher-labs-test-"))
HOME = TMP / "factory-home"
os.environ.update(FACTORY_DOCKER=f"{Path(sys.executable).as_posix()} -c pass", FACTORY_HOME=str(HOME),
                  FACTORY_JOB_IMAGE="factory-image:test", FACTORY_WORK_VOLUME="factory-work-test",
                  FACTORY_JOB_NETWORK="factory-jobs-test", FACTORY_MODEL_NETWORK="factory-model-test")
sys.path.insert(0, str(BIN))
loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
loader.exec_module(launcher)
import proc  # noqa: E402  (the launcher put BIN on the path first)

CODEX = {"family": "openai", "models": {"gpt-test": "openai"}, "roles": ["reviewer-code", "holdout"],
         "projects": ["project-alpha"], "credential": "static",
         "max_stages_5h": 10, "max_stages_7d": 50, "max_stages_per_job": 5}
CENTRAL = {"runner": "docker", "containers": {"service_images": ["postgres:16"]},
           "labs": {"claude": {"family": "anthropic", "models": {"opus": "anthropic"}, "roles": "*"}, "codex": CODEX}}
STAND_IN = {"host": "egress-model-codex",
            "env": {"CODEX_TEST_BASE_URL": "http://egress-model-codex:3130", "CODEX_TEST_TOKEN": "placeholder"},
            "home": "/home/factory/.codex"}


def configure(central=CENTRAL, **projects):
    """Write the central config and each project's config.json into the factory home the launcher reads."""
    HOME.mkdir(parents=True, exist_ok=True)
    (HOME / "config.json").write_text(json.dumps(central))
    for name in ("project-alpha", "project-beta"):
        folder = HOME / "projects" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.json").write_text(json.dumps(projects.get(name.replace("-", "_"), {})))


def request(**changes):
    return {"project": "project-alpha", "job": "007-add-a-page", "role": "reviewer-code",
            "command": ["claude", "-p", "review it"], "env": {"BASH_MAX_TIMEOUT_MS": "1000"}, **changes}


def refused(req):
    try:
        launcher.plan(req)
    except launcher.Refused as e:
        return str(e)
    return None


def unnamed(args):
    """The arguments with the container's random name suffix removed."""
    return [a.rsplit("-", 1)[0] if a.startswith("factory-project-") else a for a in args]


def flags(args):
    return args[:args.index("factory-image:test")]


def networks(args):
    f = flags(args)
    return [f[i + 1] for i, a in enumerate(f) if a == "--network"]


def env_values(args):
    """{name: value} of every -e name=value."""
    f = flags(args)
    return dict(f[i + 1].split("=", 1) for i, a in enumerate(f) if a == "-e" and "=" in f[i + 1])


def test_a_request_without_lab_is_the_same_as_lab_claude():
    configure()
    for role, command in (("reviewer-code", ["claude", "-p", "x"]), ("builder", ["claude", "-p", "x"]),
                          ("checks", ["bash", "/job/checks.sh"])):
        env = {} if role in launcher.SCRIPTS else {"BASH_MAX_TIMEOUT_MS": "1000"}
        v1 = launcher.plan(request(role=role, command=command, env=env))
        v2 = launcher.plan(request(role=role, command=command, env=env, lab="claude"))
        assert unnamed(v1[0]) == unnamed(v2[0]) and v1[1:] == v2[1:], role
    args = launcher.plan(request())[0]
    assert networks(args) == ["factory-jobs-test", "factory-model-test"], networks(args)
    assert {k: env_values(args)[k] for k in launcher.MODEL_ENV} == launcher.MODEL_ENV, "Claude keeps its placeholder"
    assert env_values(args)["NO_PROXY"].split(",")[-1] == proc.MODEL_HOST


def test_a_malformed_lab_is_refused():
    configure()
    for lab in (None, 7, "", "Codex", "1codex", "codex lab", "a" * 32, ["codex"], "../codex"):
        why = refused(request(lab=lab))
        assert why and why.startswith("lab must be a lab name"), (lab, why)


def test_a_lab_the_configs_do_not_allow_is_refused():
    configure()
    assert "not in the central labs" in refused(request(lab="gemini"))
    assert "role builder" in refused(request(lab="codex", role="builder"))
    assert "project-beta" in refused(request(lab="codex", project="project-beta"))
    configure(project_alpha={"labs": {"codex": False}})
    assert "dropped" in refused(request(lab="codex"))
    configure(project_alpha={"labs": {"codex": {"roles": ["holdout"]}}})
    assert "drops the role reviewer-code" in refused(request(lab="codex"))
    configure({**CENTRAL, "labs": {**CENTRAL["labs"], "codex": {**CODEX, "credential": "oauth"}}})
    assert "credential" in refused(request(lab="codex")), "an invalid labs block is refused, naming the setting"
    configure({**CENTRAL, "labs": {"claude": CENTRAL["labs"]["claude"]}})
    assert "not in the central labs" in refused(request(lab="codex"))


def test_a_lab_without_a_container_route_is_refused():
    configure()
    assert "codex" not in proc.LAB_ROUTES
    assert refused(request(lab="codex")) == "no container route for lab codex in this HSF version"


def test_a_non_claude_stage_gets_only_its_own_labs_network_and_route():
    configure()
    proc.LAB_ROUTES["codex"] = STAND_IN
    try:
        args, values, _ = launcher.plan(request(lab="codex"))
    finally:
        del proc.LAB_ROUTES["codex"]
    assert networks(args) == ["factory-jobs-test", "factory-model-test-codex"], networks(args)
    env = env_values(args)
    assert set(env) == {*launcher.PROXY_ENV, *STAND_IN["env"]}, sorted(env)
    assert not {"ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"} & set(env)
    assert proc.MODEL_PLACEHOLDER not in " ".join(args)
    assert env["NO_PROXY"].split(",")[-1] == "egress-model-codex" and proc.MODEL_HOST not in env["NO_PROXY"].split(","), env
    assert not any("dst=/home/factory/.claude," in a for a in args), "no mount at Claude's session folder"
    assert values == {"BASH_MAX_TIMEOUT_MS": "1000"}


def test_a_script_or_git_run_with_another_lab_is_refused():
    configure()
    proc.LAB_ROUTES["codex"] = STAND_IN
    try:
        for role in launcher.SCRIPTS:
            command = (proc.git_command(role, "007-add-a-page", *(("main", "") if role == "sync" else ()))
                       if role in launcher.GIT else ["bash", "/job/x.sh"])
            why = refused(request(role=role, command=command, env={}, lab="codex"))
            assert why == f"a {role} run has no model and takes no lab, not codex", (role, why)
            args = launcher.plan(request(role=role, command=command, env={}, lab="claude"))[0]
            assert networks(args) == ["factory-jobs-test"], (role, networks(args))
    finally:
        del proc.LAB_ROUTES["codex"]


def test_a_service_named_like_a_labs_model_proxy_is_refused():
    for name in ("egress-model", "egress-model-codex", "egress-model-anything"):
        mine = {"containers": {"services": [{"name": name, "image": "postgres:16"}]}}
        found, why = proc.containers(CENTRAL, mine)
        assert found is None and "egress-model" in why, (name, why)
        configure(project_alpha=mine)
        assert "not a service name" in refused(request()), name
    found, why = proc.containers(CENTRAL, {"containers": {"services": [{"name": "egress-cache", "image": "postgres:16"}]}})
    assert why is None, why


def test_launch_request_names_a_lab_only_when_it_is_not_claude():
    os.environ["FACTORY_PROJECT"] = "project-alpha"
    try:
        today = proc.launch_request("reviewer-code", "001-x", ["claude"])
        assert "lab" not in today and proc.launch_request("reviewer-code", "001-x", ["claude"], lab="claude") == today
        assert proc.launch_request("reviewer-code", "001-x", ["claude"], lab="codex") == {**today, "lab": "codex"}
    finally:
        del os.environ["FACTORY_PROJECT"]


def test_the_claude_route_is_todays_model_login():
    assert proc.LAB_ROUTES["claude"] == {"host": proc.MODEL_HOST, "env": launcher.MODEL_ENV,
                                       "home": "/home/factory/.claude"}
    assert launcher.MODEL_ENV == {"ANTHROPIC_BASE_URL": proc.MODEL_PROXY, "CLAUDE_CODE_OAUTH_TOKEN": proc.MODEL_PLACEHOLDER}


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
