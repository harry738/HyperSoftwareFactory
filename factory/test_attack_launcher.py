"""Attack tests (assurance phase 4): what a caller or a project config might try on the launcher is refused, and every
role's job container keeps the hardening flags. Each test is named after the attack.

Run from anywhere: python factory/test_attack_launcher.py
Needs no Docker: it reads only the `docker run` arguments the launcher builds. factory/test_launcher_docker.py runs
the real thing where Docker is available.
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
HOME = Path(tempfile.mkdtemp(prefix="factory-attack-launcher-"))
os.environ.update(FACTORY_DOCKER="docker", FACTORY_JOB_IMAGE="factory-image:test", FACTORY_WORK_VOLUME="factory-work-test",
                  FACTORY_JOB_NETWORK="factory-jobs-test", FACTORY_MODEL_NETWORK="factory-model-test",
                  FACTORY_HOME=str(HOME))
sys.path.insert(0, str(BIN))
loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
loader.exec_module(launcher)
import proc  # noqa: E402  (the launcher put BIN on the path first)

JOB = "007-add-a-page"
CENTRAL = {"images": ["factory-image:test"], "service_images": ["postgres:16"]}


def configure(project=None, central=CENTRAL):
    (HOME / "projects" / "project-alpha").mkdir(parents=True, exist_ok=True)
    (HOME / "config.json").write_text(json.dumps({"containers": central}), encoding="utf-8")
    (HOME / "projects" / "project-alpha" / "config.json").write_text(
        json.dumps({} if project is None else {"containers": project}), encoding="utf-8")


def request(**changes):
    return {"project": "project-alpha", "job": JOB, "role": "builder", "command": ["claude", "-p", "build it"],
            "env": {}, **changes}


def refused(req):
    try:
        launcher.docker_args(req)
    except launcher.Refused as e:
        return str(e)
    return None


def role_request(role):
    command = proc.git_command(role, JOB, "main", "yes" if role == "sync" else "") if role in launcher.GIT else ["true"]
    return request(role=role, command=command)


def test_image_substitution_by_tag_digest_registry_or_case_is_refused():
    configure()
    assert refused(request()) is None
    for image in ("factory-image:latest", "factory-image", "factory-image:test@sha256:" + "0" * 64,
                  "docker.io/library/factory-image:test", "evil.example.com/factory-image:test", "Factory-Image:test",
                  " factory-image:test", "factory-image:test ", "alpine:3", "", None, ["factory-image:test"]):
        configure({"image": image})
        why = refused(request())
        assert why and "containers.image" in why, (image, why)
    for image in ("postgres:16-alpine", "postgres", "postgres:16@sha256:" + "0" * 64, "docker.io/postgres:16"):
        configure({"services": [{"name": "db", "image": image}]})
        why = refused(request())
        assert why and "service image" in why, (image, why)
    configure()


def test_mount_option_injection_through_names_is_refused():
    # project and job go into --mount volume-subpath=...: a comma would add a mount option, a .. would leave the volume
    for bad in ("alpha,dst=/host", "alpha,readonly=false", "a\nb", "a\x00b", "..", "%2e%2e", "a/../b", "․․",
                "alpha ", "-alpha", "alpha:/host"):
        for field in ("project", "job"):
            assert refused(request(**{field: bad})), (field, bad)
    for lab in ("../x", "claude,dst=/", "Claude", "x" * 40, "", 5):
        assert refused(request(lab=lab)), lab


def test_privilege_flags_never_reach_docker_for_any_role():
    configure()
    forbidden = {"--privileged", "--cap-add", "--device", "--pid", "--ipc", "--uts", "--userns", "--cgroupns",
                 "-v", "--volume", "--volumes-from", "-p", "--publish", "-P", "--publish-all", "--add-host", "--dns",
                 "--group-add", "--sysctl", "--runtime", "--gpus", "--env-file", "--entrypoint"}
    assert launcher.ROLES, "no roles found"
    for role in launcher.ROLES:
        args, _ = launcher.docker_args(role_request(role))
        flags = args[len(launcher.DOCKER):args.index("factory-image:test")]
        assert flags[:2] == ["run", "--rm"], (role, flags)
        assert not forbidden & set(flags), (role, forbidden & set(flags))
        assert not [a for a in flags if a.split("=", 1)[0] in forbidden], (role, flags)
        assert "docker.sock" not in " ".join(args), role
        for pair in (["--user", "10001:10001"], ["--cap-drop", "ALL"], ["--security-opt", "no-new-privileges:true"],
                     ["--tmpfs", "/tmp:exec,mode=1777"]):
            assert any(flags[i:i + 2] == pair for i in range(len(flags))), (role, pair)
        assert "--read-only" in flags and "--init" in flags, (role, flags)
        assert [flags[i + 1] for i, a in enumerate(flags) if a == "--security-opt"] == ["no-new-privileges:true"], role
        nets = [flags[i + 1] for i, a in enumerate(flags) if a == "--network"]
        assert nets and not [n for n in nets if n in ("host", "bridge", "none") or n.startswith("container:")], (role, nets)
        for i, a in enumerate(flags):
            if a == "--mount":  # only subpaths of the work volume: no bind mount of a host path
                assert flags[i + 1].startswith("type=volume,src=factory-work-test,"), (role, flags[i + 1])
                assert ".." not in flags[i + 1] and "type=bind" not in flags[i + 1], (role, flags[i + 1])


def test_env_smuggling_is_refused():
    configure()
    for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "DOCKER_HOST", "DOCKER_CONFIG", "NODE_OPTIONS",
                 "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONSTARTUP", "GIT_SSH_COMMAND", "GIT_CONFIG_GLOBAL", "PATH",
                 "HOME", "HTTPS_PROXY", "NO_PROXY", "XDG_CACHE_HOME", "npm_config_registry", "NPM_TOKEN",
                 "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "GITLAB_TOKEN", "GH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
                 "bash_max_timeout_ms", "BASH_MAX_TIMEOUT_MS ", "BASH_MAX_TIMEOUT_MS=1", "BASH_MAX_TIMEOUT_MS\nX", ""):
        assert refused(request(env={name: "x"})), name
    for role in launcher.SCRIPTS:  # project and branch code: no value at all, not even an allowed name
        assert refused({**role_request(role), "env": {"BASH_MAX_TIMEOUT_MS": "1"}}), role
    # A value that tries to start a second variable stays one value: it is passed by name, never on the command line.
    smuggled = "1000\nLD_PRELOAD=/tmp/evil.so"
    args, values = launcher.docker_args(request(env={"BASH_MAX_TIMEOUT_MS": smuggled}))
    assert values == {"BASH_MAX_TIMEOUT_MS": smuggled}, values
    assert not [a for a in args if "LD_PRELOAD" in a or smuggled in a], args
    assert args[args.index("BASH_MAX_TIMEOUT_MS") - 1] == "-e", args


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
