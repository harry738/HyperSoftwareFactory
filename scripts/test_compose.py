"""deploy/compose.yaml: only the launcher holds the Docker socket, and the launcher has no network."""

from pathlib import Path

import yaml

COMPOSE = yaml.safe_load((Path(__file__).resolve().parents[1] / "deploy" / "compose.yaml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]


def volumes(service):
    return [v if isinstance(v, str) else f"{v.get('source', '')}:{v.get('target', '')}" for v in service.get("volumes", [])]


def test_the_services_are_control_launcher_and_egress():
    assert set(SERVICES) == {"control", "launcher", "egress"}, set(SERVICES)


def test_the_launcher_has_no_network():
    launcher = SERVICES["launcher"]
    assert launcher.get("network_mode") == "none", launcher
    assert "networks" not in launcher and "ports" not in launcher, launcher


def test_only_the_launcher_has_the_docker_socket():
    assert any(v.startswith("/var/run/docker.sock:") for v in volumes(SERVICES["launcher"])), volumes(SERVICES["launcher"])
    for name in ("control", "egress"):
        assert not [v for v in volumes(SERVICES[name]) if "docker.sock" in v], (name, volumes(SERVICES[name]))
        assert "DOCKER_HOST" not in str(SERVICES[name].get("environment", "")), name


def test_control_and_launcher_share_only_the_launcher_socket_volume():
    target = lambda service: {v.split(":")[0]: v.split(":")[1] for v in volumes(service)}
    control, launcher = target(SERVICES["control"]), target(SERVICES["launcher"])
    assert control["launcher"] == launcher["launcher"] == "/run/launcher", (control, launcher)
    assert set(control) & set(launcher) == {"launcher"}, (control, launcher)
    assert "launcher" not in target(SERVICES["egress"])


def test_job_containers_mount_the_work_volume_by_its_fixed_name():
    env = dict(e.split("=", 1) for e in SERVICES["launcher"]["environment"])
    assert COMPOSE["volumes"]["work"]["name"] == env["FACTORY_WORK_VOLUME"], (COMPOSE["volumes"], env)
    assert env["FACTORY_JOB_IMAGE"] == SERVICES["control"]["image"], env


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
