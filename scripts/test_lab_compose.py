"""RM-088 slice 5b: deploy/compose.yaml's opt-in per-lab model proxies, egress-model-codex and egress-model-gemini.
Each starts only with its profile, sits alone on its own internal model network, and holds only its own lab's
credential. deploy/Dockerfile installs the codex and gemini CLIs only for a set version, and only when the fetched
tarball's sha512 matches the given integrity. No Docker, no network: the files are read as text."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
DOCKERFILE = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
# One instruction per entry: backslash continuations joined, comments dropped.
INSTRUCTIONS = [line.strip() for line in re.sub(r"\\\n", " ", DOCKERFILE).splitlines()
                if line.strip() and not line.strip().startswith("#")]
LABS = ("codex", "gemini")
PACKAGES = {"codex": "@openai/codex", "gemini": "@google/gemini-cli"}
BUILD_ARGS = [f"{lab.upper()}_CLI_{part}" for lab in LABS for part in ("VERSION", "INTEGRITY")]


def environment(service):
    return dict(e.split("=", 1) for e in SERVICES[service].get("environment", []) if "=" in e)


def env_names(service):
    return {e.split("=", 1)[0] for e in SERVICES[service].get("environment", [])}


def networks(service):
    found = SERVICES[service].get("networks", [])
    return set(found if isinstance(found, list) else found.keys())


def final_stage():
    last = max(i for i, line in enumerate(INSTRUCTIONS) if line.startswith("FROM "))
    return INSTRUCTIONS[last:]


def install(lab):
    found = [line for line in INSTRUCTIONS if line.startswith("RUN ") and f"${lab.upper()}_CLI_VERSION" in line]
    assert len(found) == 1, (lab, found)
    return found[0]


def test_each_lab_proxy_is_locked_opt_in_and_runs_the_proxy():
    control, model = SERVICES["control"], SERVICES["egress-model"]
    for lab in LABS:
        service = SERVICES[f"egress-model-{lab}"]
        for key in ("image", "user", "read_only", "cap_drop", "security_opt"):
            assert service.get(key) == control[key], (lab, key, service.get(key))
        assert service.get("pull_policy") == "never", service
        assert service.get("pids_limit") == model["pids_limit"], service
        assert service.get("mem_limit") == model["mem_limit"], service
        assert service.get("command") == ["python", "/opt/factory/deploy/proxy.py"], service
        assert service.get("profiles") == [f"lab-{lab}"], "only `--profile lab-<lab>` starts it"


def test_each_lab_proxy_is_alone_on_its_own_internal_model_network():
    launcher_network = dict(e.split("=", 1) for e in SERVICES["launcher"]["environment"])["FACTORY_MODEL_NETWORK"]
    for lab in LABS:
        name = f"egress-model-{lab}"
        assert networks(name) == {"outside", f"model-{lab}"}, (name, networks(name))
        net = COMPOSE["networks"][f"model-{lab}"]
        assert net["name"] == f"software-factory-model-{lab}" == f"{launcher_network}-{lab}", net
        assert net.get("internal") is True, net
        assert net.get("driver_opts", {}).get("com.docker.network.bridge.gateway_mode_ipv4") == "isolated", net
        assert [s for s in SERVICES if f"model-{lab}" in networks(s)] == [name], {s: networks(s) for s in SERVICES}


def test_each_lab_proxy_gets_its_own_credential_by_name_and_nothing_else():
    for lab in LABS:
        name, token = f"egress-model-{lab}", f"FACTORY_LAB_{lab.upper()}_TOKEN"
        assert env_names(name) == {"PROXY_MODE", "MODEL_PORT", "MODEL_LAB", "MODEL_UPSTREAM_HOST", "MODEL_PROFILE",
                                   token}, env_names(name)
        assert environment(name) == {"PROXY_MODE": "model", "MODEL_PORT": "3129", "MODEL_LAB": lab}, environment(name)
        assert not {"CLAUDE_CODE_OAUTH_TOKEN", "GH_TOKEN"} & env_names(name), env_names(name)
        assert [n for n in env_names(name) if n.startswith("FACTORY_LAB_")] == [token], env_names(name)


def test_no_other_service_holds_a_lab_credential():
    for name, service in SERVICES.items():
        if name not in {f"egress-model-{lab}" for lab in LABS}:
            assert "FACTORY_LAB_" not in str(service), name
    assert "FACTORY_LAB_" not in str(COMPOSE["x-locked"]), COMPOSE["x-locked"]


def test_each_lab_proxy_mounts_nothing():
    for lab in LABS:
        service = SERVICES[f"egress-model-{lab}"]
        assert not {"volumes", "tmpfs", "env_file"} & set(service), service


def test_control_passes_the_cli_build_args_empty_by_default():
    args = SERVICES["control"]["build"]["args"]
    for arg in BUILD_ARGS:
        assert args.get(arg) == f"${{{arg}:-}}", (arg, args)


def test_the_dockerfile_declares_the_cli_args_empty_in_the_final_stage():
    stage = final_stage()
    for arg in BUILD_ARGS:
        assert f"ARG {arg}=" in stage, (arg, stage)


def test_each_cli_install_is_guarded_by_its_version_and_its_integrity():
    stage, user = final_stage(), final_stage().index("USER factory")
    for lab in LABS:
        run, lab_upper = install(lab), lab.upper()
        assert run.startswith(f'RUN if [ -n "${lab_upper}_CLI_VERSION" ]; then'), run
        assert run.endswith("fi"), run
        assert re.search(rf'if \[ -z "\${lab_upper}_CLI_INTEGRITY" \]; then [^;]*>&2; exit 1; fi', run), run
        assert "sha512" in run, run
        assert DOCKERFILE.count(PACKAGES[lab]) == 1 and PACKAGES[lab] in run, (lab, DOCKERFILE.count(PACKAGES[lab]))
        assert stage.index(run) < user, "the install runs as root, before USER factory"


def test_the_default_build_runs_no_lab_cli_install():
    guarded = {install(lab) for lab in LABS}
    for line in INSTRUCTIONS:
        if line in guarded:
            continue
        assert not any(p in line for p in PACKAGES.values()), line
        assert not re.search(r"npm (install|pack|i )", line), line


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
