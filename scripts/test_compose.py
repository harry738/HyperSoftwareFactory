"""deploy/compose.yaml: only the launcher holds the Docker socket, the launcher has no network, job containers
share their networks with their proxies only, and only egress-model injects the model login on an agent-only network.
Also deploy/Dockerfile's Python requirements: the image installs requirements.txt as root at build time, read-only
for the factory user. The Docker test builds the real image and runs only where a Linux Docker engine answers."""

import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]


def volumes(service):
    return [v if isinstance(v, str) else f"{v.get('source', '')}:{v.get('target', '')}" for v in service.get("volumes", [])]


def environment(service):
    return dict(e.split("=", 1) for e in SERVICES[service].get("environment", []) if "=" in e)


def env_names(service):
    return {e.split("=", 1)[0] for e in SERVICES[service].get("environment", [])}


def networks(service):
    found = SERVICES[service].get("networks", [])
    return set(found if isinstance(found, list) else found.keys())


def test_the_services_are_control_launcher_the_three_proxies_and_the_console():
    assert set(SERVICES) == {"control", "launcher", "egress", "egress-jobs", "egress-model", "console",
                             "egress-model-codex", "egress-model-gemini"}, set(SERVICES)


def test_the_launcher_has_no_network():
    launcher = SERVICES["launcher"]
    assert launcher.get("network_mode") == "none", launcher
    assert "networks" not in launcher and "ports" not in launcher, launcher


def test_only_the_launcher_has_the_docker_socket():
    assert any(v.startswith("/var/run/docker.sock:") for v in volumes(SERVICES["launcher"])), volumes(SERVICES["launcher"])
    for name in ("control", "egress", "egress-jobs", "egress-model"):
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
    for name in ("egress", "egress-jobs", "egress-model"):
        assert "launcher" not in target(SERVICES[name]), name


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
    assert {"control", "egress-jobs", "egress-model"} <= depends("launcher"), depends("launcher")
    assert "launcher" not in depends("control"), depends("control")


def test_control_does_not_get_the_job_containers_managed_settings():
    # Job containers get root-owned managed settings (blocking project hooks and credential file reads);
    # control hides them behind an empty tmpfs so local mode in control stays unaffected.
    tmpfs = SERVICES["control"].get("tmpfs", [])
    assert "/etc/claude-code:mode=0755" in tmpfs, tmpfs
    for name in ("launcher", "egress", "egress-jobs", "egress-model"):
        assert not [t for t in SERVICES[name].get("tmpfs", []) if t.startswith("/etc/claude-code")], name


def test_control_supervises_the_listed_loops():
    # RM-005: control starts and restarts the loops of the projects listed in deploy/.env; with none it idles.
    assert SERVICES["control"]["command"] == ["factory", "supervise"], SERVICES["control"]["command"]
    assert {"FACTORY_LOOP_PROJECTS", "FACTORY_LOOP_EVERY"} <= env_names("control"), env_names("control")
    assert not {"FACTORY_LOOP_PROJECTS", "FACTORY_LOOP_EVERY"} & set(environment("control")), "pass-through names only"


def test_job_containers_mount_the_work_volume_by_its_fixed_name():
    env = environment("launcher")
    assert COMPOSE["volumes"]["work"]["name"] == env["FACTORY_WORK_VOLUME"], (COMPOSE["volumes"], env)
    assert env["FACTORY_JOB_IMAGE"] == SERVICES["control"]["image"], env


def test_job_containers_get_an_internal_network_shared_only_with_their_proxy():
    env = environment("launcher")
    jobs = [k for k, v in COMPOSE["networks"].items() if v and v.get("name") == env["FACTORY_JOB_NETWORK"]]
    assert len(jobs) == 1, (COMPOSE["networks"], env)
    net = COMPOSE["networks"][jobs[0]]
    assert net.get("internal") is True, net
    assert net.get("driver_opts", {}).get("com.docker.network.bridge.gateway_mode_ipv4") == "isolated", net
    assert [s for s in SERVICES if jobs[0] in networks(s)] == ["egress-jobs"], {s: networks(s) for s in SERVICES}


def test_agent_stages_get_a_separate_internal_model_network_shared_only_with_egress_model():
    env = environment("launcher")
    model = [k for k, v in COMPOSE["networks"].items() if v and v.get("name") == env["FACTORY_MODEL_NETWORK"]]
    assert len(model) == 1, (COMPOSE["networks"], env)
    net = COMPOSE["networks"][model[0]]
    assert net.get("internal") is True, net
    assert net.get("driver_opts", {}).get("com.docker.network.bridge.gateway_mode_ipv4") == "isolated", net
    assert [s for s in SERVICES if model[0] in networks(s)] == ["egress-model"], {s: networks(s) for s in SERVICES}
    assert environment("egress-model") == {"PROXY_MODE": "model", "MODEL_PORT": "3129"}, environment("egress-model")
    assert "CLAUDE_CODE_OAUTH_TOKEN" in env_names("egress-model"), env_names("egress-model")
    assert "GH_TOKEN" not in env_names("egress-model"), env_names("egress-model")
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env_names("egress-jobs"), env_names("egress-jobs")
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env_names("launcher"), env_names("launcher")


def test_control_and_job_containers_never_share_a_network():
    assert not networks("control") & networks("egress-jobs"), (networks("control"), networks("egress-jobs"))
    assert not networks("control") & networks("egress-model"), (networks("control"), networks("egress-model"))
    for name in networks("control"):
        assert COMPOSE["networks"][name].get("internal") is True, name


def test_each_proxy_serves_its_own_list():
    assert environment("egress")["ALLOW_LIST"] == "control", environment("egress")
    assert environment("egress-jobs")["ALLOW_LIST"] == "job", environment("egress-jobs")
    for name in ("egress", "egress-jobs"):
        assert SERVICES[name]["command"] == ["python", "/opt/factory/deploy/proxy.py"], SERVICES[name]
        assert volumes(SERVICES[name]) == ["./allow:/allow:ro"], volumes(SERVICES[name])
    assert SERVICES["egress-model"]["command"] == ["python", "/opt/factory/deploy/proxy.py"], SERVICES["egress-model"]
    assert volumes(SERVICES["egress-model"]) == ["quota:/run/quota"], "egress-model mounts only the quota volume"


def test_the_quota_volume_is_written_by_egress_model_and_read_only_in_control():
    # A job container that could write quota.json could fake a low reading and keep itself running.
    assert "quota" in COMPOSE["volumes"], COMPOSE["volumes"]
    mounts = {name: [v for v in volumes(SERVICES[name]) if v.split(":")[0] == "quota"] for name in SERVICES}
    assert mounts == {"control": ["quota:/run/quota:ro"], "egress-model": ["quota:/run/quota"],
                      "launcher": [], "egress": [], "egress-jobs": [], "console": [],
                      "egress-model-codex": [], "egress-model-gemini": []}, mounts
    assert "egress-model" in SERVICES["control"].get("depends_on", []), "the writer fills the new volume first"


def test_the_console_is_opt_in_read_only_and_on_the_hosts_loopback_only():
    # RM-057: the dashboard beside control, never on 0.0.0.0 of the host, holding no token.
    console = SERVICES["console"]
    assert console.get("profiles") == ["console"], "only `--profile console` starts it"
    assert [p.split(":")[0] for p in console["ports"]] == ["127.0.0.1"], console["ports"]
    assert environment("console")["FACTORY_DASHBOARD_READONLY"] == "1", environment("console")
    assert not {"GH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"} & env_names("console"), env_names("console")
    for v in console["volumes"]:
        assert (v.get("read_only") is True) if isinstance(v, dict) else v.endswith(":ro"), v
    homes = [v for v in console["volumes"] if isinstance(v, dict) and v.get("source") == "home"]
    assert [v["volume"]["subpath"] for v in homes] == ["factory-home"], "never the logins in the rest of home"
    assert networks("console") == {"console"}, networks("console")
    assert [s for s in SERVICES if "console" in networks(s)] == ["console"], "no proxy, no control"
    net = COMPOSE["networks"]["console"]
    assert net["driver_opts"]["com.docker.network.bridge.enable_ip_masquerade"] == "false", net


def test_the_read_only_dashboard_refuses_every_post_and_a_wide_bind_needs_it():
    import importlib.util, os, subprocess, sys, threading, urllib.error, urllib.request
    script = Path(__file__).with_name("factory-dashboard.py")
    env = {**os.environ, "FACTORY_DASHBOARD_BIND": "0.0.0.0"}
    env.pop("FACTORY_DASHBOARD_READONLY", None)
    run = subprocess.run([sys.executable, str(script), "0"], env=env, capture_output=True, text=True, timeout=30)
    assert run.returncode != 0 and "FACTORY_DASHBOARD_READONLY=1" in run.stderr, (run.returncode, run.stderr)
    spec = importlib.util.spec_from_file_location("dash", script)
    fd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fd)
    fd.READ_ONLY, fd.Handler.projects = True, {"alpha": {"project": "alpha"}}
    server = fd.ThreadingHTTPServer(("127.0.0.1", 0), fd.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = f"127.0.0.1:{server.server_address[1]}"
    request = urllib.request.Request(f"http://{host}/alpha/stop", data=b'{"job": "001-x"}', method="POST",
                                     headers={"Content-Type": "application/json", "Origin": f"http://{host}"})
    try:
        urllib.request.urlopen(request, timeout=10)
        raise AssertionError("a read-only dashboard took a POST")
    except urllib.error.HTTPError as e:
        assert e.code == 403, e.code
    finally:
        server.shutdown()


def test_the_image_installs_requirements_txt_as_root_and_names_no_package_itself():
    dockerfile = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    ignore = (ROOT / "deploy" / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!requirements.txt" in ignore, ignore
    lines = dockerfile.splitlines()
    assert [l for l in lines if l.startswith("COPY ") and "requirements.txt" in l], "the Dockerfile copies requirements.txt"
    install = [i for i, l in enumerate(lines) if re.search(r"pip install .*-r \S*requirements\.txt", l)]
    assert install, "the Dockerfile runs pip install -r on requirements.txt"
    assert install[0] < lines.index("USER factory"), "the install runs as root, before USER factory"
    names = [re.split(r"[\s<>=!~;\[]", l.split("#")[0].strip())[0]
             for l in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
             if l.split("#")[0].strip() and not l.strip().startswith("-")]
    assert names, "requirements.txt names packages"
    for name in names:
        assert name.lower() not in dockerfile.lower(), f"{name} comes from requirements.txt, not the Dockerfile"


def test_yaml_imports_in_the_built_image_as_the_factory_user_from_a_root_owned_read_only_folder():
    try:
        res = subprocess.run(["docker", "info", "--format", "{{.OSType}}"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        res = None
    if not res or res.returncode != 0 or res.stdout.strip() != "linux":
        print("skipped: no Linux Docker engine here")
        return
    image = "software-factory:requirements-test"
    res = subprocess.run(["docker", "build", "-t", image, "-f", str(ROOT / "deploy" / "Dockerfile"), str(ROOT)],
                         capture_output=True, text=True, timeout=900)
    assert res.returncode == 0, res.stdout + res.stderr
    locked = ["docker", "run", "--rm", "--network", "none", "--user", "10001:10001", "--read-only",
              "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", image]
    res = subprocess.run([*locked, "python", "-c", "import yaml"], capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
    check = ("import os, yaml; d = os.path.dirname(yaml.__file__); "
             "print(os.stat(d).st_uid, os.access(d, os.W_OK))")
    res = subprocess.run([*locked, "python", "-c", check], capture_output=True, text=True, timeout=120)
    assert res.returncode == 0 and res.stdout.split() == ["0", "False"], res.stdout + res.stderr


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
