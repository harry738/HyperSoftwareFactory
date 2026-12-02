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
    assert launcher["home"] == "/home/factory/factory-home", launcher
    assert "work" not in launcher, "job folders reach job containers by the volume's name, never through the launcher"
    assert "launcher" not in target(SERVICES["egress"]) and "launcher" not in target(SERVICES["egress-jobs"])


def test_the_launcher_sees_only_the_factory_home_of_the_home_volume_read_only():
    # The rest of home is the factory user's home: the model login in .claude and the GitHub login in .config.
    [home] = [v for v in SERVICES["launcher"]["volumes"] if isinstance(v, dict) and v.get("source") == "home"]
    assert home.get("type") == "volume" and home.get("read_only") is True, home
    assert home.get("volume", {}).get("subpath") == "factory-home", home
    assert home.get("target") == "/home/factory/factory-home", home
    assert not [v for v in SERVICES["launcher"]["volumes"] if isinstance(v, str) and v.startswith("home:")]


def test_control_starts_before_the_launcher_so_the_home_volume_holds_factory_home():
    # A volume subpath that does not exist refuses to start the container, and control's mount of the whole home
    # volume is the one that fills a new volume from the image.
    depends = lambda service: set(SERVICES[service].get("depends_on", []))
    assert "control" in depends("launcher"), depends("launcher")
    assert "launcher" not in depends("control"), depends("control")


def test_control_does_not_get_the_job_containers_managed_settings():
    # The image's managed settings force Claude Code's sandbox, which cannot start under control's seccomp profile:
    # in local mode every agent stage would fail. control hides them behind an empty folder nobody can write to; the
    # launcher's job containers keep them.
    tmpfs = SERVICES["control"].get("tmpfs", [])
    assert "/etc/claude-code:mode=0755" in tmpfs, tmpfs
    for name in ("launcher", "egress", "egress-jobs"):
        assert not [t for t in SERVICES[name].get("tmpfs", []) if t.startswith("/etc/claude-code")], name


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
