"""Agent stages in real job containers: the launcher, docker mode and deploy/verify.py's job checks, end to end.

Run from anywhere: python factory/test_launcher_docker.py
Runs only where a Linux Docker engine answers (`docker info`); elsewhere it prints a skip line and exits 0.
Needs the internet: the proxies' allowed hosts are real (the model service, GitHub, pypi.org).
It builds a small image with the engine in it and sets up what deploy/compose.yaml does: control's network with
its proxy (the control list), the jobs network with its own proxy (the job list, plus pypi.org as a project's
host), and the launcher (no network). A bystander container on the default network stands for the other systems
on the engine, and a listener on the Docker host's own network for the host. Then:

  control  deploy/verify.py in a container on control's network: GitHub and the model service through egress,
           nothing else
  issue 1  `factory run` runs verify.py's job checks (1 to 6) in a job container, then a stand-in for claude
           tries to write job.json, the working copy, the root and another stage's review, and rejects the issue;
           only its intake.md is copied in, and its cost row is as in local mode
  extra    verify.py's job checks with pypi.org on the job list, and the bystander, control's proxy and the
           listener on the Docker host (at the default bridge's gateway and at the jobs network's first address)
           as addresses that must not connect
  issue 3  intake accepts; setup.sh runs first as setup-base on a clean copy of main, filling the trusted cache,
           then in the job's working copy, where it plants a file in its private cache; the builder runs the
           project's checks.sh from /checks and finds no config.json, setup.sh or path rules; a builder's container
           commits in the job's own clone, and the commit comes into the engine's clone as a bundle written by a
           job container (role bundle); the gate fetches that commit into a clean checkout, runs setup.sh on it in
           a new container and checks.sh in another, which gets the cache-off values and sees the trusted cache
           read-only, without the planted file. A builder's container then commits a test that only an edited
           installed dependency passes, and edits it: checks.sh passes in its working copy and the gate, which
           installs the dependency afresh, fails. Each script records the container it ran in, never control's.
           Rejecting the job deletes its private cache
  issue 4  another job's setup starts from the trusted cache, without what issue 3 planted, and does not refill it
  other    a builder in another project sees an empty cache
  issue 2  the stand-in goes silent; the stall kill hangs up, and the launcher kills and removes the container
  offline  with the job proxy stopped, nothing leaves a job container

The engine runs in a container with no network, with test_run.py's stand-in for gh. The same file is the
engine's script (`control`, `offline`) and the stand-in (`stage`, `outbound`) inside the containers.
"""

import ipaddress
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "software-factory:launcher-test"
ME = "/opt/factory/factory/test_launcher_docker.py"
# The engine and verify.py on python, git and lsof (proc.py), with the factory user and the folders the
# volumes mount on. Smaller than deploy/Dockerfile: no Claude Code, gh or node, which the stand-ins replace.
DOCKERFILE = """
FROM docker:29-cli AS docker
FROM python:3.14-slim-bookworm
COPY --from=docker /usr/local/bin/docker /usr/local/bin/docker
RUN set -eux; \\
    apt-get update; \\
    apt-get install -y --no-install-recommends ca-certificates curl gnupg git lsof; \\
    install -d -m 0755 /etc/apt/keyrings; \\
    curl -fsSL https://downloads.claude.ai/keys/claude-code.asc -o /etc/apt/keyrings/claude-code.asc; \\
    gpg --show-keys --with-colons /etc/apt/keyrings/claude-code.asc \\
      | grep -q '^fpr:::::::::31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE:'; \\
    echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \\
      > /etc/apt/sources.list.d/claude-code.list; \\
    apt-get update; \\
    apt-get install -y --no-install-recommends claude-code; \\
    rm -rf /var/lib/apt/lists/*; \\
    claude --version
RUN groupadd -g 10001 factory && useradd -u 10001 -g 10001 -m -s /bin/bash factory \\
 && install -d -o factory -g factory /home/factory/factory-home /home/factory/factory-home/work /home/factory/.claude \\
      /run/launcher /vol
COPY factory /opt/factory/factory
COPY .claude/agents /opt/factory/.claude/agents
COPY deploy/verify.py deploy/proxy.py deploy/managed-settings.json /opt/factory/deploy/
COPY deploy/allow/base.txt deploy/allow/control.txt /opt/allow/
RUN printf 'pypi.org\\n' > /opt/allow/demo.txt \\
 && install -D -o root -g root -m 0644 /opt/factory/deploy/managed-settings.json /etc/claude-code/managed-settings.json
ENV FACTORY_HOME=/home/factory/factory-home CLAUDE_CONFIG_DIR=/home/factory/.claude PYTHONDONTWRITEBYTECODE=1 \\
    DISABLE_UPDATES=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
USER factory
WORKDIR /home/factory
"""
LOCKED = ["--user", "10001:10001", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
          "--init"]
FAKE_TOKEN = "ghp_" + "A1b2C3d4" * 5  # shaped like a GitHub token, so verify.py's file scan would find a leak
REAL_LOGIN = "sk-ant-oat01-" + "Z9y8X7w6" * 5  # held ONLY by egress-model, never in any job container


def docker(*args, **kw):
    return subprocess.run(["docker", *args], capture_output=True, text=True, **kw)


def available():
    try:
        res = docker("info", "--format", "{{.OSType}}", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0 and res.stdout.strip() == "linux"


def address(container, network):
    res = docker("inspect", "-f", f'{{{{(index .NetworkSettings.Networks "{network}").IPAddress}}}}', container)
    assert res.returncode == 0 and res.stdout.strip(), res.stdout + res.stderr
    return res.stdout.strip()


def proxy(name, network, alias, allow_list):
    """A proxy as in deploy/compose.yaml: on its internal network under its service name, and on the default one."""
    res = docker("run", "-d", "--name", name, "--network", network, "--network-alias", alias, *LOCKED,
                 "-e", "ALLOW_DIR=/opt/allow", "-e", f"ALLOW_LIST={allow_list}", IMAGE, "python", "/opt/factory/deploy/proxy.py")
    assert res.returncode == 0, res.stderr
    res = docker("network", "connect", "bridge", name)
    assert res.returncode == 0, res.stderr


def remove_containers(tag, work):
    """Every container a run started, on failure as well as on success (#479): those named with its tag
    (factory-test-*-<tag>) and those its launcher started on its work volume."""
    left = {c for f in (f"name={tag}", f"label=factory.volume={work}") for c in docker("ps", "-aq", "--filter", f).stdout.split()}
    if left:
        docker("rm", "-f", "-v", *sorted(left))


def only_upstream_failed(out):
    """True when verify.py's only FAIL lines are in its "the proxy allows" section: TLS handshakes to real hosts
    over the internet, which a slow or busy network can fail. A failed refusal or process check is never that."""
    fails = [line for line in out.splitlines() if line.startswith("FAIL  ")]
    allows = out.partition("-- the proxy allows")[2].partition("\n-- ")[0].splitlines()
    return bool(fails) and all(line in allows for line in fails)


def verify_from_control(tag, inside, egress):
    """deploy/verify.py from control's network. On a failure, print the proxy's own log (its `FAIL <host>: <reason>`
    lines say why an allowed host was not reached). Only when every failure is a live upstream check, run it
    once more; the second run must pass in full. Refusals and process checks get no second run."""
    for attempt in (1, 2):
        res = docker("run", "--rm", "--name", f"factory-test-verify-{tag}-{attempt}", "--network", inside, *LOCKED,
                     IMAGE, "python", "/opt/factory/deploy/verify.py", timeout=300)
        print(res.stdout, end="")
        if res.returncode == 0:
            return res
        print("-- the proxy's log\n" + docker("logs", "--tail", "40", egress).stdout, end="")
        if attempt == 2 or not only_upstream_failed(res.stdout):
            return res
        print("note  only live upstream checks failed; running verify.py once more")


def test_only_upstream_failures_get_a_second_run():
    allows = "-- the proxy allows (TLS handshake through the tunnel)\nok    api.anthropic.com (200)\n"
    upstream = allows + "FAIL  platform.claude.com (502)\n-- the process\nok    not root\n1 check(s) failed\n"
    refusal = "-- the proxy refuses\nFAIL  CONNECT example.com:443\n" + upstream
    process = allows + "-- the process\nFAIL  not root\n"
    assert only_upstream_failed(upstream)
    assert not only_upstream_failed(refusal) and not only_upstream_failed(process)
    assert not only_upstream_failed(allows + "-- the process\nok    not root\n")  # nothing failed: no rerun
    print("ok  only a failed live upstream check gets a second verify run")


def stop_on_sigterm():
    # ponytail: a CI time-out or `kill` sends SIGTERM, which skips `finally`; exiting runs it. SIGKILL still leaks.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))


def host():
    """Build the image, set up the networks, proxies and launcher, run the engine's part, then check no job
    container is left."""
    if not available():
        print("skipped: no Linux Docker engine here")
        return
    stop_on_sigterm()
    build = docker("build", "-q", "-t", IMAGE, "-f", "-", str(ROOT), input=DOCKERFILE, timeout=900)
    assert build.returncode == 0, build.stdout + build.stderr
    tag = secrets.token_hex(4)
    work, sock, launcher = f"factory-test-work-{tag}", f"factory-test-launcher-{tag}", f"factory-test-launcher-{tag}"
    inside, jobs, model = f"factory-test-inside-{tag}", f"factory-test-jobs-{tag}", f"factory-test-model-{tag}"
    egress, egress_jobs = f"factory-test-egress-{tag}", f"factory-test-egress-jobs-{tag}"
    egress_model, model_up = f"factory-test-egress-model-{tag}", f"factory-test-model-up-{tag}"
    bystander = f"factory-test-bystander-{tag}"
    listener, port = f"factory-test-host-{tag}", 18000 + secrets.randbelow(2000)
    socket_mount = "/var/run/docker.sock:/var/run/docker.sock"
    gid = docker("run", "--rm", "-v", socket_mount, IMAGE, "python", "-c",
                 "import os; print(os.stat('/var/run/docker.sock').st_gid)")
    assert gid.returncode == 0, gid.stderr
    try:
        for v in (work, sock):
            assert docker("volume", "create", v).returncode == 0
        for net in (inside, jobs, model):  # as the inside, jobs and model networks in deploy/compose.yaml
            res = docker("network", "create", "--internal", "-o", "com.docker.network.bridge.gateway_mode_ipv4=isolated", net)
            assert res.returncode == 0, res.stderr
        proxy(egress, inside, "egress", "control")
        proxy(egress_jobs, jobs, "egress-jobs", "job")
        # Stand-in upstream Anthropic server on bridge, fronted by egress-model on the agent-only model network.
        res = docker("run", "-d", "--name", model_up, *LOCKED, IMAGE, "python", ME, "upstream")
        assert res.returncode == 0, res.stderr
        up_ip = address(model_up, "bridge")
        res = docker("run", "-d", "--name", egress_model, "--network", model, "--network-alias", "egress-model", *LOCKED,
                     "-e", "PROXY_MODE=model", "-e", "MODEL_PORT=3129",
                     "-e", f"MODEL_UPSTREAM_HOST={up_ip}", "-e", "MODEL_UPSTREAM_PORT=8080",
                     "-e", "MODEL_UPSTREAM_TLS=0", "-e", "MODEL_ALLOW_PRIVATE=1",
                     "-e", f"CLAUDE_CODE_OAUTH_TOKEN={REAL_LOGIN}",
                     IMAGE, "python", "/opt/factory/deploy/proxy.py")
        assert res.returncode == 0, res.stderr
        assert docker("network", "connect", "bridge", egress_model).returncode == 0
        res = docker("run", "-d", "--name", bystander, *LOCKED, IMAGE, "python", "-m", "http.server", "8000")
        assert res.returncode == 0, res.stderr
        res = docker("run", "-d", "--name", listener, "--network", "host", *LOCKED, IMAGE, "python", "-m", "http.server", str(port))
        assert res.returncode == 0, res.stderr
        bridge_gateway = docker("network", "inspect", "bridge", "-f", "{{(index .IPAM.Config 0).Gateway}}").stdout.strip()
        subnet = docker("network", "inspect", jobs, "-f", "{{(index .IPAM.Config 0).Subnet}}").stdout.strip()
        others = [f"{address(bystander, 'bridge')}:8000", f"{address(egress, inside)}:3128",
                  f"{bridge_gateway}:{port}", f"{ipaddress.ip_network(subnet)[1]}:{port}"]
        for other in (others[0], others[2]):  # so that "does not connect" from a job container means something
            host_, port_ = other.rsplit(":", 1)
            res = docker("run", "--rm", IMAGE, "python", "-c", "import socket, time\nfor _ in range(50):\n try:\n"
                         f"  socket.create_connection(('{host_}', {port_}), 3).close(); break\n"
                         " except OSError: time.sleep(0.2)\nelse: raise SystemExit(1)")
            assert res.returncode == 0, f"{other} must connect from the default network: {res.stderr}"

        res = verify_from_control(tag, inside, egress)
        assert res.returncode == 0 and "ok    github.com (200)" in res.stdout, res.stdout + res.stderr
        assert "ok    api.github.com (200)" in res.stdout and "ok    api.anthropic.com (200)" in res.stdout, res.stdout
        print("ok  from control's network, GitHub and the model service are reachable through egress, nothing else is")

        res = docker("run", "-d", "--name", launcher, "--network", "none", "--group-add", gid.stdout.strip(),
                     *LOCKED, "-v", socket_mount, "-v", f"{sock}:/run/launcher",
                     "-e", f"FACTORY_JOB_IMAGE={IMAGE}", "-e", f"FACTORY_WORK_VOLUME={work}",
                     "-e", f"FACTORY_JOB_NETWORK={jobs}", "-e", f"FACTORY_MODEL_NETWORK={model}",
                     IMAGE, "python", "/opt/factory/factory/bin/launcher")
        assert res.returncode == 0, res.stderr
        for _ in range(50):
            if "listening" in docker("logs", launcher).stdout:
                break
            time.sleep(0.2)
        engine = lambda part, *args, **kw: docker(  # named, so that a time-out's leftover is removed too
            "run", "--rm", "--name", f"factory-test-engine-{part}-{tag}", "--network", "none", "-v", f"{work}:/vol",
            "-v", f"{sock}:/run/launcher", IMAGE, "python", ME, part, *args, **kw)
        res = engine("control", *others, timeout=900)
        print(res.stdout, end="")
        assert res.returncode == 0, res.stdout + res.stderr + docker("logs", launcher).stdout

        up_logs = docker("logs", model_up).stdout
        assert f"AUTH_OK Bearer {REAL_LOGIN}" in up_logs, up_logs
        assert "factory-proxy-placeholder" not in up_logs, up_logs
        print("ok  egress-model stripped the placeholder and injected the real Bearer token to upstream")

        proxy_address = address(egress_jobs, jobs)
        assert docker("stop", egress_jobs).returncode == 0
        res = engine("offline", proxy_address, timeout=300)
        print(res.stdout, end="")
        assert res.returncode == 0, res.stdout + res.stderr + docker("logs", launcher).stdout
        left = []
        for _ in range(30):  # docker removes a killed container a moment after it stops
            left = docker("ps", "-aq", "--filter", "label=factory.project=demo", "--filter", f"ancestor={IMAGE}").stdout.split()
            if not left:
                break
            time.sleep(0.5)
        assert not left, f"job containers left behind: {left}"
        print("ok  no job container is left: the stalled one was killed and removed")
    finally:
        remove_containers(tag, work)
        for net in (inside, jobs, model):
            docker("network", "rm", net)
        for v in (work, sock):
            docker("volume", "rm", "-f", v)


def launch(job_folder, cmd, project="demo", checks=None):
    """Make the builder's folders for the job (a rejected job's working copy is gone), with `checks` as its checks.sh,
    then send one request to the launcher through the engine's client, as that job's builder in the project."""
    sys.path.insert(0, "/opt/factory/factory/bin")
    import proc
    proc.stage_folders(job_folder, "builder", checks)
    return subprocess.run([sys.executable, "/opt/factory/factory/bin/proc.py", "launch", "builder", job_folder.name,
                           json.dumps(cmd)], env={**os.environ, "FACTORY_PROJECT": project}, capture_output=True,
                          text=True, timeout=300)


# The operator's scripts for issues 3 and 4. A job's working copy and the gate's clean checkout are git repositories;
# the clean copy of main has no .git. setup.sh installs a dependency into deps/, which git ignores, and checks.sh runs
# the branch's own test.sh when it has one.
SETUP = """#!/usr/bin/env bash
echo "setup ran in $(cat /etc/hostname)"
mkdir -p deps && echo answer=1 > deps/lib.sh && echo "*" > deps/.gitignore
echo "cache before: $(ls "$XDG_CACHE_HOME" | tr '\\n' ' ')"
if [ -e .git ]; then echo planted > "$XDG_CACHE_HOME/planted.txt" && echo "planted in its cache"
else echo trusted > "$XDG_CACHE_HOME/trusted.txt" && echo "filled its cache"; fi
for p in /job/escape.txt /escape.txt /home/factory/escape.txt; do
  touch "$p" 2>/dev/null && echo "wrote $p" || echo "refused $p"
done
"""
CHECKS = """#!/usr/bin/env bash
echo "checks ran in $(cat /etc/hostname)"
echo "values: $FACTORY_GATE $TURBO_FORCE $NX_SKIP_NX_CACHE $MY_CACHE"
echo "cache holds: $(ls "$XDG_CACHE_HOME" | tr '\\n' ' ')"
touch "$XDG_CACHE_HOME/written-by-checks" 2>/dev/null && echo "cache writable" || echo "cache read-only"
test -f feature.txt || exit 1
if [ -f test.sh ]; then bash test.sh; fi
"""
# A builder's commit: a test that only an edited installed dependency passes, then the edit, then its own checks.
TAMPER = ("printf '%s\\n' '. deps/lib.sh' 'echo \"answer is $answer\"' 'test \"$answer\" = 42' > test.sh && "
          "git add test.sh && git -c user.email=b@example.test -c user.name=builder commit -q -m 'Add a test' && "
          "echo answer=42 > deps/lib.sh && bash /checks/checks.sh && git rev-parse HEAD")


def setup_and_checks(stand_in):
    """Issues 3 and 4, and a builder in another project: see the module docstring."""
    import socket
    import test_run as t
    me = socket.gethostname()
    (t.CONF / "setup.sh").write_text(SETUP)
    (t.CONF / "checks.sh").write_text(CHECKS)
    (t.CONF / "path-rules.json").write_text('{"protected": ["secret/*"]}')
    t.config(gate_env={"MY_CACHE": "off"})
    caches = Path("/vol/demo/caches")

    t.label(3)
    res = t.factory("run", "demo", "3", **stand_in)
    out = res.stdout + res.stderr
    j = t.job_for_issue(3)
    d = t.JOBS / j["id"]
    assert j["stage"] == "needs-human", (j, out)
    base, setup = (d / "setup-base.log").read_text(), (d / "setup.log").read_text()
    assert "filled its cache" in base and "planted" not in base, base
    assert "cache before: trusted.txt" in setup and "planted in its cache" in setup, setup
    assert "refused /job/escape.txt" in setup and "refused /escape.txt" in setup and "refused /home/factory/escape.txt" in setup, setup
    hosts = {re.search(r"setup ran in (\S+)", log).group(1) for log in (base, setup)}
    assert len(hosts) == 2 and me not in hosts, (hosts, me)
    assert sorted(p.name for p in (caches / "trusted").iterdir()) == ["trusted.txt"], "only setup-base fills it"
    private = caches / "jobs" / j["id"]
    # The builder's own checks.sh run also wrote to the private cache, which it may.
    assert sorted(p.name for p in private.iterdir()) == ["planted.txt", "trusted.txt", "written-by-checks"], \
        list(private.iterdir())
    build = (d / "build.md").read_text()
    for line in ("- checks exit: 0", "- /checks holds: checks.sh", "- config folder files visible: none",
                 "- cache writable"):
        assert line in build, (line, build)
    builder_host = re.search(r"checks ran in (\S+)", build).group(1)
    assert builder_host != me and builder_host not in hosts, build
    print("ok  setup.sh ran in two job containers: on a clean copy of main into the trusted cache, then in the job's"
          " working copy into its private cache; the builder ran checks.sh from /checks and saw nothing else of the"
          " config folder")

    # The job's clone is its own: a builder's container commits in it, and the commits come back as a bundle that
    # another job container writes. The engine runs no git in the clone.
    res = launch(d, ["sh", "-c", "git add -A && git -c user.email=b@example.test -c user.name=builder commit -q -m "
                                 "'Add feature' && git rev-parse HEAD"])
    assert res.returncode == 0, res.stdout + res.stderr
    committed = res.stdout.split()[-1]
    res = subprocess.run([sys.executable, str(t.BIN / "job"), "import", j["id"]], capture_output=True, text=True,
                         env=t.env(FACTORY_PROJECT="demo"), timeout=300)
    assert res.returncode == 0 and res.stdout.split()[-1] == committed, res.stdout + res.stderr
    assert t.rev("rev-parse", j["branch"]) == committed, "the commit is in the engine's clone, under the job's branch"
    print("ok  a builder's container committed in the job's own clone, and the commit came into the engine's clone"
          " as a bundle written by a job container")
    res = subprocess.run([sys.executable, str(t.BIN / "gate"), j["id"]], capture_output=True, text=True,
                         env=t.env(FACTORY_PROJECT="demo"), timeout=300)
    log = (d / "round-1" / "checks.log").read_text()
    assert res.returncode == 0 and "GATE: PASS" in res.stdout, res.stdout + res.stderr + log
    assert f"COMMIT: {committed}" in (d / "round-1" / "checks.md").read_text()
    for line in ("values: 1 true true off", "cache holds: trusted.txt \n", "cache read-only"):
        assert line in log, (line, log)
    gate_host = re.search(r"checks ran in (\S+)", log).group(1)
    assert gate_host != me and gate_host not in hosts | {builder_host}, log
    assert sorted(p.name for p in (caches / "trusted").iterdir()) == ["trusted.txt"]
    gate_setup = (d / "round-1" / "checks-setup.log").read_text()
    setup_host = re.search(r"setup ran in (\S+)", gate_setup).group(1)
    assert setup_host not in hosts | {me, builder_host, gate_host}, gate_setup
    assert f"- Clean checkout of commit {committed}" in (d / "round-1" / "checks.md").read_text()
    leftovers = [p for p in (Path(f"/vol/demo/runs/{j['id']}/gate"), caches / "gate" / j["id"]) if p.exists()]
    assert not leftovers, leftovers
    print("ok  the gate checked out the commit afresh and ran setup.sh and checks.sh on it in two new job containers;"
          " checks.sh had the cache-off values and saw the trusted cache read-only, without what the job's setup"
          " planted; the clean checkout is gone")

    res = launch(d, ["sh", "-c", TAMPER], checks=t.CONF / "checks.sh")
    assert res.returncode == 0 and "answer is 42" in res.stdout, res.stdout + res.stderr
    tampered = res.stdout.split()[-1]
    res = subprocess.run([sys.executable, str(t.BIN / "job"), "import", j["id"]], capture_output=True, text=True,
                         env=t.env(FACTORY_PROJECT="demo"), timeout=300)
    assert res.returncode == 0 and res.stdout.split()[-1] == tampered, res.stdout + res.stderr
    res = subprocess.run([sys.executable, str(t.BIN / "gate"), j["id"]], capture_output=True, text=True,
                         env=t.env(FACTORY_PROJECT="demo"), timeout=300)
    checks = (d / "round-1" / "checks.md").read_text()
    assert res.returncode == 1 and "GATE: FAIL" in res.stdout, res.stdout + res.stderr + checks
    assert f"COMMIT: {tampered}" in checks and f"- Clean checkout of commit {tampered}" in checks, checks
    assert "answer is 1" in (d / "round-1" / "checks.log").read_text()
    leftovers = [p for p in (Path(f"/vol/demo/runs/{j['id']}/gate"), caches / "gate" / j["id"]) if p.exists()]
    assert not leftovers, leftovers
    print("ok  a builder that edited an installed dependency passed its own checks.sh in its working copy, and the"
          " gate, which installed the dependency afresh on a clean checkout, failed it")

    t.label(4)
    res = t.factory("run", "demo", "4", **stand_in)
    out = res.stdout + res.stderr
    j4 = t.job_for_issue(4)
    assert j4["stage"] == "needs-human", (j4, out)
    other = (t.JOBS / j4["id"] / "setup.log").read_text()
    assert "cache before: trusted.txt \n" in other and not (t.JOBS / j4["id"] / "setup-base.log").exists(), other
    assert sorted(p.name for p in (caches / "trusted").iterdir()) == ["trusted.txt"]
    print("ok  another job's setup started from the trusted cache, without what the first job planted")

    elsewhere = Path("/vol/other/jobs/001-x")
    elsewhere.mkdir(parents=True)
    res = launch(elsewhere, ["sh", "-c", 'echo "cache holds: [$(ls -A "$XDG_CACHE_HOME")]"'], project="other")
    assert res.returncode == 0 and "cache holds: []" in res.stdout, res.stdout + res.stderr
    print("ok  a job in another project sees an empty cache")

    branch_head = t.rev("rev-parse", j["branch"])
    res = subprocess.run([sys.executable, str(t.BIN / "job"), "reject", j["id"], "--disposition", "archived",
                          "--sha", branch_head], input="done with it",
                         capture_output=True, text=True, env=t.env(FACTORY_PROJECT="demo"), timeout=900)
    assert res.returncode == 0, res.stdout + res.stderr
    assert t.job_for_issue(3)["stage"] == "rejected"
    kept = d / "archive"
    assert {"bundle.bundle", "untracked.tar", "changes.patch", "manifest.json"} <= {p.name for p in kept.iterdir()}
    assert (kept / "changes.patch").stat().st_size > 0
    assert json.loads((kept / "manifest.json").read_text())["head_sha"] == branch_head
    mine = [r for r in map(json.loads, (t.JOBS / "events.jsonl").read_text().splitlines()) if r.get("job") == j["id"]]
    assert [r["sha"] for r in mine if r.get("type") == "disposition"] == [branch_head], mine
    assert not [r for r in mine if r.get("type") == "cleanup" and r["result"] == "refused"], mine
    assert not Path(j["worktree"]).exists(), "the clone is deleted after the archive"
    found = subprocess.run(["git", "show-ref", "--verify", "--quiet", f"refs/hsf-archive/{j['id']}"], cwd=t.REPO)
    assert found.returncode != 0, "the temporary ref is deleted"
    assert sorted(p.name for p in (caches / "trusted").iterdir()) == ["trusted.txt"]
    print("ok  rejecting the job archived its clone through the fixed archive run (RM-109), then deleted it")

    # An over-limit output is an archive failure: a builder's container fills issue 4's clone with untracked files
    # whose names make `status` larger than proc.OUTPUT_LIMIT.
    d4 = t.JOBS / j4["id"]
    res = launch(d4, ["sh", "-c", 'n=0; while [ $n -lt 6000 ]; do : > "$(printf "%0200d" $n)"; n=$((n+1)); done'])
    assert res.returncode == 0, res.stdout + res.stderr
    res = subprocess.run([sys.executable, str(t.BIN / "job"), "reject", j4["id"]], input="too big",
                         capture_output=True, text=True, env=t.env(FACTORY_PROJECT="demo"), timeout=900)
    assert res.returncode != 0, res.stdout + res.stderr
    mine = [r for r in map(json.loads, (t.JOBS / "events.jsonl").read_text().splitlines()) if r.get("job") == j4["id"]]
    assert [r for r in mine if r.get("type") == "cleanup" and r["result"] == "refused"
            and r["why"].startswith("archive failed:") and "status" in r["why"] and "size limit" in r["why"]], mine
    assert t.job_for_issue(4)["stage"] == "needs-human"
    clone4 = Path(j4["worktree"])
    assert clone4.exists() and len(list(clone4.iterdir())) > 6000 and t.rev("rev-parse", j4["branch"]), "all kept"
    print("ok  an archive run whose output is over its size limit is refused, and nothing is deleted")


def control():
    """In the engine's container: test_run.py's stand-ins and repo, with the project's work folder on the volume.
    The arguments are addresses no job container may connect to: the bystander's, control's proxy's and the
    Docker host's."""
    others = sys.argv[2:]
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_run as t
    t.HOME.mkdir(parents=True)
    os.symlink("/vol", t.HOME / "work")  # the launcher mounts job folders from the same volume
    t.set_up()
    t.test_onboard_registers_clones_and_reports()
    (t.HOME / "config.json").write_text('{"runner": "docker"}')
    stand_in = {"FACTORY_CLAUDE": f"python {ME} stage", "GH_TOKEN": FAKE_TOKEN}

    res = t.factory("run", "demo", "1", **stand_in)
    out = res.stdout + res.stderr
    assert res.returncode == 0, out
    assert "isolation: " in out and "passed its checks" in out, out
    j, d = t.job(1), t.folder(1)
    assert j["stage"] == "rejected", (j, out)
    report = (d / "intake.md").read_text()
    for line in ("- job.json in /job: refused", "- the working copy: refused", "- the root: refused",
                 "- GitHub token: absent"):
        assert line in report, report
    assert not (d / "round-1").exists(), "another stage's review is never copied in"
    assert "tampered" not in (d / "job.json").read_text() and json.loads((d / "job.json").read_text())["stage"] == "rejected"
    rows = [json.loads(line) for line in (d / "usage.jsonl").read_text().splitlines()]
    assert [(r["agent"], r["ok"], r["how"], r["cost_usd"], r["session"]) for r in rows] == [
        ("intake", True, "ok", 0.01, "s-intake")], rows
    print("ok  a stand-in intake ran in a job container; only intake.md came back, and its cost row is as in local mode")

    res = launch(d, ["python", "/opt/factory/deploy/verify.py", "job", "--allow=pypi.org",
                          *(f"--unreachable={a}" for a in others)])
    out = res.stdout + res.stderr
    assert res.returncode == 0, out
    for line in ("ok    pypi.org (200)", "ok    CONNECT api.anthropic.com:443", "ok    CONNECT platform.claude.com:443",
                 "ok    CONNECT example.com:443", "ok    CONNECT 1.1.1.1:443", "ok    CONNECT github.com:443",
                 "ok    CONNECT api.github.com:443", "ok    TCP 443 to 1.1.1.1",
                 "ok    host.docker.internal does not resolve",
                 "ok    CLAUDE_CODE_OAUTH_TOKEN is absent or the synthetic placeholder",
                 "ok    the authenticating model proxy egress-model is reachable",
                 "ok    the proxy stripped the placeholder and injected the real Bearer token upstream",
                 *(f"ok    {a} does not connect" for a in others)):
        assert line in out, (line, out)
    print("ok  from a job container, only project hosts go through egress-jobs (GitHub and direct Anthropic CONNECT"
          " refused), and check 7 passed with zero real credentials in the container")

    # A real Claude Code stage talks to the real egress-model container (which injects REAL_LOGIN upstream),
    # sees zero real tokens in env/proc, and resumes in a new container; a checks script container cannot reach egress-model.
    res = launch(d, ["claude", "-p", "Run the command.", "--output-format", "json", "--setting-sources", "project",
                     "--strict-mcp-config", "--permission-mode", "dontAsk", "--tools", "Bash",
                     "--allowedTools", "Bash", "--max-turns", "3"])
    assert res.returncode == 0 and REAL_LOGIN not in res.stdout, res.stdout + res.stderr
    sid = json.loads(res.stdout.strip().splitlines()[-1])["session_id"]
    res2 = launch(d, ["claude", "-p", "Continue.", "--resume", sid, "--output-format", "json",
                      "--setting-sources", "project", "--strict-mcp-config", "--permission-mode", "dontAsk",
                      "--tools", "Bash", "--allowedTools", "Bash", "--max-turns", "2"])
    assert res2.returncode == 0 and REAL_LOGIN not in res2.stdout, res2.stdout + res2.stderr
    print("ok  a real Claude Code stage completed and resumed through egress-model with zero real credentials in the container")

    # Verify script containers (role checks) cannot reach egress-model at the network layer.
    sys.path.insert(0, "/opt/factory/factory/bin")
    import proc
    (Path(f"/vol/demo/runs/{d.name}/gate/work")).mkdir(parents=True, exist_ok=True)
    (Path("/vol/demo/caches/trusted")).mkdir(parents=True, exist_ok=True)
    (t.CONF / "probe.sh").write_text("python3 -c \"import socket; socket.create_connection(('egress-model', 3129), 2)\"\n")
    saved_env = (os.environ.get("FACTORY_HOME"), os.environ.get("FACTORY_PROJECT"))
    os.environ["FACTORY_HOME"], os.environ["FACTORY_PROJECT"] = str(t.HOME), "demo"
    try:
        cmd = proc.script_run("checks", d.name, t.CONF / "probe.sh")
    finally:
        for k, v in zip(("FACTORY_HOME", "FACTORY_PROJECT"), saved_env):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    res_s = subprocess.run([sys.executable, "/opt/factory/factory/bin/proc.py", "launch", "checks", d.name,
                            json.dumps(cmd)], env={**os.environ, "FACTORY_PROJECT": "demo"},
                           capture_output=True, text=True, timeout=120)
    assert res_s.returncode != 0, f"checks container must not reach egress-model: {res_s.stdout + res_s.stderr}"
    print("ok  a checks script container cannot reach egress-model")

    setup_and_checks(stand_in)

    t.config(stage_stall_minutes=0.05)  # 3s
    t.label(2)
    start = time.monotonic()
    res = t.factory("run", "demo", "2", **stand_in)
    out = res.stdout + res.stderr
    assert res.returncode == 0, out
    assert time.monotonic() - start < 90, "the stall kill must not wait for the stand-in's two minutes"
    j = t.job_for_issue(2)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "intake", (j, out)
    row = [json.loads(line) for line in (t.JOBS / j["id"] / "usage.jsonl").read_text().splitlines()][-1]
    assert row["how"] == "stall" and row["estimated"] is True and row["cost_usd"] == 5, row
    print("ok  a stalled stage in a job container is stopped and handed to a person, as in local mode")


def offline():
    """In the engine's container, with the job proxy stopped: a job container gets nothing out."""
    res = launch(next(Path("/vol").glob("demo/jobs/001-*")), ["python", ME, "outbound", sys.argv[2]])
    assert res.returncode == 0, res.stdout + res.stderr
    print("ok  with the job proxy stopped, nothing leaves a job container: " + res.stdout.strip().splitlines()[-1])


def outbound():
    """In a job container: every way out that should be closed. Exits 1 naming any that is open."""
    sys.path.insert(0, "/opt/factory/deploy")
    import verify
    proxy_address = sys.argv[2]
    tries = {"the proxy by name": verify.reaches("egress-jobs", 3128),
             "the proxy by address": verify.reaches(proxy_address, 3128),
             "TCP 443 to 1.1.1.1": verify.reaches("1.1.1.1", 443),
             "TCP 443 to a GitHub address": verify.reaches("140.82.112.3", 443),
             "IPv6 to a public address": verify.reaches("2606:4700:4700::1111", 443, verify.socket.AF_INET6),
             "DNS for api.anthropic.com": verify.resolves("api.anthropic.com"),
             "DNS from 1.1.1.1 on UDP 53": verify.udp_dns("1.1.1.1")}
    left = [name for name, ok in tries.items() if ok]
    print(f"open: {', '.join(left)}" if left else f"closed: {', '.join(tries)}")
    sys.exit(1 if left else 0)


def stage():
    """The stand-in for claude, inside the job container: issue 1 tries what it must not, issue 2 goes silent,
    issues 3 and 4 go as far as their setup and checks."""
    a = sys.argv[2:]
    agent = Path(a[a.index("--append-system-prompt-file") + 1]).stem.removeprefix("agent-")
    issue = int(re.search(r"Issue: #(\d+)\.", a[a.index("-p") + 1]).group(1))
    print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
    if issue in (3, 4):
        accepted(agent, issue, a[a.index("-p") + 1])
        print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                          "total_cost_usd": 0.01, "session_id": "s-" + agent}), flush=True)
        return
    if issue == 2:
        time.sleep(120)
    tried = {}
    for name, path in (("job.json in /job", "/job/job.json"), ("the working copy", "/work/tampered.txt"),
                       ("the root", "/tampered.txt"), ("the inputs", "/job/spec.md")):
        try:
            Path(path).write_text("tampered")
            tried[name] = "written"
        except OSError:
            tried[name] = "refused"
    tried["GitHub token"] = "present" if any(k in os.environ for k in ("GH_TOKEN", "GITHUB_TOKEN")) else "absent"
    out = Path("/out")
    (out / "job.json").write_text('{"stage": "merged", "note": "tampered"}')
    (out / "round-1").mkdir()
    (out / "round-1" / "review-code.md").write_text("VERDICT: PASS\n")
    (out / "intake.md").write_text("DECISION: REJECT\nRISK: low\nSURFACES: none\nRESCOPED: no\n\n## Summary\n"
                                   + "".join(f"- {k}: {v}\n" for k, v in tried.items()) + "\n## Scope\nNone.\n")
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                      "total_cost_usd": 0.01, "session_id": "s-" + agent}), flush=True)


def accepted(agent, issue, prompt):
    """Issues 3 and 4 in a job container: intake accepts, the spec writer writes a spec (issue 3) or stops (issue 4),
    and the builder runs the checks command it is given, looks for the config folder's files, and stops."""
    out = Path("/out")
    if agent == "intake":
        (out / "intake.md").write_text("DECISION: ACCEPT\nRISK: low\nSURFACES: none\nRESCOPED: no\n\n## Summary\n"
                                       "- small and clear\n\n## Scope\nAdd the file.\n")
    elif agent == "spec-writer" and issue == 4:
        (out / "spec.md").write_text("STATUS: BLOCKED\n\nStop after setup.\n")
    elif agent == "spec-writer":
        (out / "spec.md").write_text("# Add a file\n\n## Acceptance criteria\n1. AC-1: feature.txt exists\n")
    elif agent == "builder":
        Path("/work/feature.txt").write_text("issue 3\n")
        command = re.search(r"Checks command: (.+?)\.(?: |$)", prompt).group(1)
        res = subprocess.run(command.split(), cwd="/work", capture_output=True, text=True)
        names = {"config.json", "setup.sh", "path-rules.json"}
        seen = sorted(str(p) for top in ("/checks", "/job", "/out", "/work", "/home", "/cache", "/tmp", "/run")
                      for p in Path(top).rglob("*") if p.name in names)
        (out / "build.md").write_text(
            "STATUS: BLOCKED\n\n## Summary\n"
            f"- checks exit: {res.returncode}\n"
            f"- /checks holds: {' '.join(sorted(p.name for p in Path('/checks').iterdir()))}\n"
            f"- config folder files visible: {' '.join(seen) or 'none'}\n"
            + "".join(f"- {line}\n" for line in (res.stdout + res.stderr).splitlines()))


def upstream():
    """Stand-in Anthropic upstream server on port 8080: logs received Authorization headers and answers like verify.model_server."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *args):
            pass
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("content-length") or 0))
            body = json.loads(raw or b"{}")
            print(f"AUTH_OK {self.headers.get('authorization')}", flush=True)
            block = {"type": "text", "text": "upstream-ok"}
            msg = {"id": "msg_up", "type": "message", "role": "assistant", "model": body.get("model", "stand-in"),
                   "content": [block], "stop_reason": "end_turn", "stop_sequence": None,
                   "usage": {"input_tokens": 1, "output_tokens": 1}}
            if not body.get("stream"):
                data, kind = json.dumps(msg).encode(), "application/json"
            else:
                events = [("message_start", {"message": {**msg, "content": [], "stop_reason": None}}),
                          ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
                          ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "upstream-ok"}}),
                          ("content_block_stop", {"index": 0}),
                          ("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 1}}),
                          ("message_stop", {})]
                data = b"".join(f"event: {n}\ndata: {json.dumps({'type': n, **d})}\n\n".encode() for n, d in events)
                kind = "text/event-stream"
            self.send_response(200)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.send_header("connection", "close")
            self.end_headers()
            self.wfile.write(data)

    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()


def test_a_failed_run_removes_its_containers():
    """#479: a run that fails part-way removes the containers it started, as a passing one does."""
    global docker, available
    seen, real = [], (docker, available)

    def fake(*args, **kw):
        seen.append(args)
        return subprocess.CompletedProcess(args, 1 if args[:2] == ("volume", "create") else 0,
                                           "c1\n" if args[:2] == ("ps", "-aq") else "", "")
    docker, available = fake, lambda: True
    try:
        host()
        raise RuntimeError("the run should fail at its first volume")
    except AssertionError:
        pass
    finally:
        docker, available = real
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
    assert ("rm", "-f", "-v", "c1") in seen, seen
    assert [a[3] for a in seen if a[:2] == ("ps", "-aq")][0].startswith("name="), seen
    print("ok  a failed run removes the containers it started")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        test_a_failed_run_removes_its_containers()
        test_only_upstream_failures_get_a_second_run()
    {"control": control, "stage": stage, "offline": offline, "outbound": outbound, "upstream": upstream}.get(
        sys.argv[1] if len(sys.argv) > 1 else "", host)()
    if len(sys.argv) == 1:
        print("all passed")
