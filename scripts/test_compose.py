"""deploy/compose.yaml: only the launcher holds the Docker socket, the launcher has no network, and job containers
share their network with their own proxy only."""

from pathlib import Path

import yaml

COMPOSE = yaml.safe_load((Path(__file__).resolve().parents[1] / "deploy" / "compose.yaml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]


def volumes(service):
    return [v if isinstance(v, str) else f"{v.get('source', '')}:{v.get('target', '')}" for v in service.get("volumes", [])]


def test_the_services_are_control_launcher_and_the_two_proxies():
    assert set(SERVICES) == {"control", "launcher", "egress", "egress-jobs"}, set(SERVICES)


def test_the_launcher_has_no_network():
    launcher = SERVICES["launcher"]
    assert launcher.get("network_mode") == "none", launcher
    assert "networks" not in launcher and "ports" not in launcher, launcher


def test_only_the_launcher_has_the_docker_socket():
    assert any(v.startswith("/var/run/docker.sock:") for v in volumes(SERVICES["launcher"])), volumes(SERVICES["launcher"])
    for name in ("control", "egress", "egress-jobs"):
        assert not [v for v in volumes(SERVICES[name]) if "docker.sock" in v], (name, volumes(SERVICES[name]))
        assert "DOCKER_HOST" not in str(SERVICES[name].get("environment", "")), name


def test_control_and_launcher_share_only_the_socket_volume_and_the_home_read_only():
    target = lambda service: {v.split(":")[0]: v.split(":")[1] for v in volumes(service)}
    control, launcher = target(SERVICES["control"]), target(SERVICES["launcher"])
    assert control["launcher"] == launcher["launcher"] == "/run/launcher", (control, launcher)
    assert set(control) & set(launcher) == {"launcher", "home"}, (control, launcher)
    # The launcher reads the central container limits and the projects' choices; it can change neither.
    assert "home:/home/factory:ro" in volumes(SERVICES["launcher"]), volumes(SERVICES["launcher"])
    assert "work" not in launcher, "job folders reach job containers by the volume's name, never through the launcher"
    assert "launcher" not in target(SERVICES["egress"]) and "launcher" not in target(SERVICES["egress-jobs"])


def test_job_containers_mount_the_work_volume_by_its_fixed_name():
    env = dict(e.split("=", 1) for e in SERVICES["launcher"]["environment"])
    assert COMPOSE["volumes"]["work"]["name"] == env["FACTORY_WORK_VOLUME"], (COMPOSE["volumes"], env)
    assert env["FACTORY_JOB_IMAGE"] == SERVICES["control"]["image"], env


def environment(service):
    return dict(e.split("=", 1) for e in SERVICES[service].get("environment", []) if "=" in e)


def networks(service):
    found = SERVICES[service].get("networks", [])
    return set(found if isinstance(found, list) else found.keys())


def test_job_containers_get_an_internal_network_shared_only_with_their_proxy():
    env = environment("launcher")
    jobs = [k for k, v in COMPOSE["networks"].items() if v and v.get("name") == env["FACTORY_JOB_NETWORK"]]
    assert len(jobs) == 1, (COMPOSE["networks"], env)
    net = COMPOSE["networks"][jobs[0]]
    assert net.get("internal") is True, net
    assert net.get("driver_opts", {}).get("com.docker.network.bridge.gateway_mode_ipv4") == "isolated", net
    assert [s for s in SERVICES if jobs[0] in networks(s)] == ["egress-jobs"], {s: networks(s) for s in SERVICES}


def test_control_and_job_containers_never_share_a_network():
    assert not networks("control") & networks("egress-jobs"), (networks("control"), networks("egress-jobs"))
    for name in networks("control"):
        assert COMPOSE["networks"][name].get("internal") is True, name


def test_each_proxy_serves_its_own_list():
    assert environment("egress")["ALLOW_LIST"] == "control", environment("egress")
    assert environment("egress-jobs")["ALLOW_LIST"] == "job", environment("egress-jobs")
    for name in ("egress", "egress-jobs"):
        assert SERVICES[name]["command"] == ["python", "/opt/factory/deploy/proxy.py"], SERVICES[name]
        assert volumes(SERVICES[name]) == ["./allow:/allow:ro"], volumes(SERVICES[name])


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
