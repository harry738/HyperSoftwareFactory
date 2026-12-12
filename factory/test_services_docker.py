"""Test services in real containers: the launcher starts a project's services and a page reviewer's dev server on a
network private to each run, and removes them with it.

Run from anywhere: python factory/test_services_docker.py
Runs only where a Linux Docker engine answers (`docker info`); elsewhere it prints a skip line and exits 0.
It builds factory/test_launcher_docker.py's image and, from it, a small service image that answers HTTP with the
value of GREETING. It sets up the job network, a launcher and the engine's container as that test does, without the
proxies: nothing here leaves the engine. A bystander on the default network stands for a service already running on
the machine and another container named db on a network of its own for a service a job did not start; new
containers on the job network stand for another job's, and on a network of their own for control. Then, in the engine's container:

  pass     the gate in docker mode on a stand-in project whose checks.sh needs the service db: checks.sh reaches
           its own db by name, with the declared value, while the other job's container and control cannot reach
           it, and it cannot reach the bystander or the other db
  fail     the gate on a commit whose checks.sh fails after reaching db
  killed   a builder's run that the engine kills while its services run
  pages    two jobs' page reviewers at once, each with its own job's dev server: each reaches its own by name, and
           not the other's by address; and a job's two page reviewers at once share its one dev server, which, as
           `next dev` does, marks the working copy and refuses to start where another already runs, and which stays
           up until the last of them ends

Afterwards no container or network of the project is left: the services and their networks went with each run.
"""

import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

import test_launcher_docker as td

ROOT = Path(__file__).resolve().parents[1]
ME = "/opt/factory/factory/test_services_docker.py"
SERVICE_IMAGE = "software-factory:service-test"
SERVICE = """
FROM %s
CMD ["python", "-c", "import http.server, os\\nclass H(http.server.BaseHTTPRequestHandler):\\n def do_GET(self):\\n  self.send_response(200); self.end_headers(); self.wfile.write(os.environ['GREETING'].encode())\\nhttp.server.HTTPServer(('', 8080), H).serve_forever()"]
""" % td.IMAGE
GREETING = "hello from the declared value"
JOB, FAILING, KILLED, PAGE, OTHER_PAGE = "001-svc", "002-svc", "003-svc", "004-page", "005-page"
# The project's checks.sh: reach db by name, then, unless the commit has fail.txt, say where db is, wait for the
# host's go with the addresses this job did not start, and fail if any of them connects.
CHECKS = r"""#!/usr/bin/env bash
python3 - <<'PY'
import os, socket, sys, time, urllib.request
for _ in range(300):
    try:
        said = urllib.request.urlopen("http://db:8080/", timeout=3).read().decode()
        break
    except OSError:
        time.sleep(0.2)
else:
    sys.exit("db never answered")
print(f"db said: {said}")
if said != "hello from the declared value":
    sys.exit("not this job's db")
if os.path.exists("fail.txt"):
    sys.exit("failing on purpose, after reaching db")
open("ready", "w").write(socket.gethostbyname("db"))
for _ in range(900):
    if os.path.exists("go"):
        break
    time.sleep(0.2)
else:
    sys.exit("no go from the host")
opened = []
for other in open("go").read().split():
    host, port = other.rsplit(":", 1)
    try:
        socket.create_connection((host, int(port)), 3).close()
        opened.append(other)
    except OSError:
        print(f"does not connect: {other}")
sys.exit(f"connected to what this job did not start: {opened}" if opened else 0)
PY
"""


def docker(*args, **kw):
    return td.docker(*args, **kw)


def probe(network, address, *extra):
    """Whether a new container on `network` connects to address (host:port) within a few seconds."""
    host, port = address.rsplit(":", 1)
    res = docker("run", "--rm", "--network", network, *extra, *td.LOCKED, td.IMAGE, "python", "-c",
                 f"import socket\ntry:\n socket.create_connection(('{host}', {port}), 3).close(); print('connects')\n"
                 "except OSError as e: print('refused', e)", timeout=120)
    assert res.returncode == 0, res.stderr
    return res.stdout.startswith("connects")


def in_volume(volume, *command):
    return docker("run", "--rm", "-v", f"{volume}:/vol", td.IMAGE, *command)


def host():
    if not td.available():
        print("skipped: no Linux Docker engine here")
        return
    build = docker("build", "-q", "-t", td.IMAGE, "-f", "-", str(ROOT), input=td.DOCKERFILE, timeout=900)
    assert build.returncode == 0, build.stdout + build.stderr
    build = docker("build", "-q", "-t", SERVICE_IMAGE, "-", input=SERVICE, timeout=300)
    assert build.returncode == 0, build.stdout + build.stderr
    tag = secrets.token_hex(4)
    work, sock, launcher = f"factory-test-work-{tag}", f"factory-test-sock-{tag}", f"factory-test-launcher-{tag}"
    jobs, model, inside, apart = (f"factory-test-jobs-{tag}", f"factory-test-model-{tag}",
                                  f"factory-test-inside-{tag}", f"factory-test-apart-{tag}")
    bystander, old_db = f"factory-test-bystander-{tag}", f"factory-test-old-db-{tag}"
    mine = f"label=factory.volume={work}"  # this run's launcher's, not another test run's on the same Docker host
    socket_mount = "/var/run/docker.sock:/var/run/docker.sock"
    gid = docker("run", "--rm", "-v", socket_mount, td.IMAGE, "python", "-c",
                 "import os; print(os.stat('/var/run/docker.sock').st_gid)")
    assert gid.returncode == 0, gid.stderr
    engine = None
    td.stop_on_sigterm()
    try:
        for v in (work, sock):
            assert docker("volume", "create", v).returncode == 0
        for net in (jobs, model, inside, apart):
            res = docker("network", "create", "--internal", "-o", "com.docker.network.bridge.gateway_mode_ipv4=isolated", net)
            assert res.returncode == 0, res.stderr
        for name, network in ((bystander, "bridge"), (old_db, apart)):
            res = docker("run", "-d", "--name", name, "--network", network,
                         *(["--network-alias", "db"] if network != "bridge" else []),
                         "-e", "GREETING=already running", *td.LOCKED, SERVICE_IMAGE)
            assert res.returncode == 0, res.stderr
        bystander_at = f"{td.address(bystander, 'bridge')}:8080"
        old_db_at = f"{td.address(old_db, apart)}:8080"
        assert probe("bridge", bystander_at), "the bystander must answer, so that not connecting means something"

        res = docker("run", "-d", "--name", launcher, "--network", "none", "--group-add", gid.stdout.strip(),
                     *td.LOCKED, "-v", socket_mount, "-v", f"{sock}:/run/launcher",
                     "-e", f"FACTORY_JOB_IMAGE={td.IMAGE}", "-e", f"FACTORY_WORK_VOLUME={work}",
                     "-e", f"FACTORY_JOB_NETWORK={jobs}", "-e", f"FACTORY_MODEL_NETWORK={model}",
                     "-e", "FACTORY_HOME=/vol/factory-home",
                     "-v", f"{work}:/vol:ro", td.IMAGE, "python", "/opt/factory/factory/bin/launcher")
        assert res.returncode == 0, res.stderr
        for _ in range(50):
            if "listening" in docker("logs", launcher).stdout:
                break
            time.sleep(0.2)
        engine = subprocess.Popen(["docker", "run", "--rm", "--name", f"factory-test-engine-{tag}", "--network", "none",
                                   "-v", f"{work}:/vol", "-v", f"{sock}:/run/launcher", td.IMAGE, "python", ME, "control"],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        ready = f"/vol/demo/runs/{JOB}/gate/work/ready"
        for _ in range(600):
            res = in_volume(work, "cat", ready)
            if res.returncode == 0 and res.stdout.strip():
                break
            assert engine.poll() is None, engine.stdout.read()
            time.sleep(0.5)
        else:
            raise AssertionError("the gate's checks.sh never reached db")
        db_at = f"{res.stdout.strip()}:8080"
        found = docker("ps", "-q", "--filter", mine, "--filter", f"label=factory.job={JOB}",
                       "--filter", "label=factory.service=db").stdout.split()
        assert len(found) == 1, found
        networks = json.loads(docker("inspect", "-f", "{{json .NetworkSettings.Networks}}", found[0]).stdout)
        assert jobs not in networks and len(networks) == 1, networks
        mounts = json.loads(docker("inspect", "-f", "{{json .Mounts}}", found[0]).stdout)
        assert not [m for m in mounts if m["Type"] == "bind"], f"no volume from the host: {mounts}"
        assert not probe(jobs, db_at), "another job's container reaches this job's service"
        assert not probe(jobs, "db:8080"), "another job's container reaches this job's service by name"
        assert not probe(inside, db_at) and not probe("bridge", db_at), "control reaches a job's service"
        print(f"ok  the job's db ({db_at}) is on a network of its own, with no host volume; another job's container"
              " and control cannot reach it")
        res = in_volume(work, "sh", "-c", f"echo '{bystander_at} {old_db_at}' > /vol/demo/runs/{JOB}/gate/work/go")
        assert res.returncode == 0, res.stderr
        out, _ = engine.communicate(timeout=900)
        print(out, end="")
        assert engine.returncode == 0, out + docker("logs", launcher).stdout
        engine = None

        left = []
        for _ in range(30):
            left = (docker("ps", "-aq", "--filter", mine).stdout.split()
                    + docker("network", "ls", "-q", "--filter", mine).stdout.split())
            if not left:
                break
            time.sleep(0.5)
        assert not left, f"left behind: {left}"
        print("ok  no service, dev server, job container or network of the project is left after runs that passed,"
              " failed and were killed")
    finally:
        if engine:
            engine.kill()
        td.remove_containers(tag, work)  # with the engine's, which killing its `docker run` leaves running
        for net in (*docker("network", "ls", "-q", "--filter", mine).stdout.split(), jobs, model, inside, apart):
            docker("network", "rm", net)
        for v in (work, sock):
            docker("volume", "rm", "-f", v)


def git(*args, env=None):
    import test_run as t
    res = subprocess.run(["git", *args], cwd=t.REPO, capture_output=True, text=True, env={**os.environ, **(env or {})})
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def job_on(job_id, commit):
    """A job in its first round whose branch in the engine's clone is at commit, as `job` would leave it."""
    import test_run as t
    git("branch", "-f", f"factory/{job_id}", commit)
    (t.JOBS / job_id / "round-1").mkdir(parents=True)
    (t.JOBS / job_id / "job.json").write_text(json.dumps({
        "id": job_id, "issue": 0, "round": 1, "branch": f"factory/{job_id}", "stage": "build",
        "worktree": str(t.HOME / "work" / "demo" / "worktrees" / job_id)}))
    return t.JOBS / job_id


def gate(job_id):
    import test_run as t
    return subprocess.run([sys.executable, str(t.BIN / "gate"), job_id], capture_output=True, text=True,
                          env=t.env(FACTORY_PROJECT="demo"), timeout=600)


def launch(role, job_folder, cmd, **popen):
    import test_run as t
    sys.path.insert(0, str(t.BIN))
    import proc
    proc.stage_folders(job_folder, role)
    return subprocess.Popen([sys.executable, str(t.BIN / "proc.py"), "launch", role, job_folder.name, json.dumps(cmd)],
                            env={**os.environ, "FACTORY_PROJECT": "demo"}, text=True, **popen)


def control():
    """In the engine's container: the stand-in project, then the gate and the runs in the module docstring."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_run as t
    t.HOME.mkdir(parents=True)
    os.symlink("/vol", t.HOME / "work")  # the launcher mounts job folders from the same volume
    t.set_up()
    t.test_onboard_registers_clones_and_reports()
    # The launcher reads the factory home from the volume, as compose mounts it read-only from the real one.
    home = Path("/vol/factory-home")
    (home / "projects").mkdir(parents=True)
    (t.HOME / "config.json").write_text(json.dumps({"runner": "docker", "containers": {"service_images": [SERVICE_IMAGE]}}))
    (home / "config.json").write_text((t.HOME / "config.json").read_text())
    (t.CONF / "setup.sh").unlink(missing_ok=True)
    (t.CONF / "checks.sh").write_text(CHECKS)
    c = t.config(containers={"services": [{"name": "db", "image": SERVICE_IMAGE, "env": {"GREETING": GREETING}}]},
                 # As `next dev`: one per working copy, so a second one there would fail and leave its reviewer no page.
                 dev_server=["sh", "-c", "set -C && : > .dev-server.lock && exec python -m http.server {port}"])
    (home / "projects" / "demo").mkdir()
    (home / "projects" / "demo" / "config.json").write_text(json.dumps(c))
    main = git("rev-parse", f"origin/{c['base_branch']}")

    d = job_on(JOB, main)
    res = gate(JOB)
    checks, log = (d / "round-1" / "checks.md").read_text(), (d / "round-1" / "checks.log").read_text()
    assert res.returncode == 0 and "GATE: PASS" in res.stdout, res.stdout + res.stderr + log
    assert f"db said: {GREETING}" in log, log
    assert log.count("does not connect: ") == 2, log
    assert f"- Test services: db ({SERVICE_IMAGE}), started fresh" in checks, checks
    print("ok  the gate passed in docker mode: checks.sh reached db by its declared name, with the declared value, and"
          " not the bystander or the other db")

    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=t.REPO, input="fail\n", capture_output=True,
                          text=True).stdout.strip()
    index = {"GIT_INDEX_FILE": str(t.TMP / "fail-index")}
    git("read-tree", main, env=index)
    git("update-index", "--add", "--cacheinfo", f"100644,{blob},fail.txt", env=index)
    tree = git("write-tree", env=index)
    failing = git("-c", "user.name=t", "-c", "user.email=t@example.test", "commit-tree", tree, "-p", main, "-m", "Fail")
    d = job_on(FAILING, failing)
    res = gate(FAILING)
    log = (d / "round-1" / "checks.log").read_text()
    assert res.returncode == 1 and "GATE: FAIL" in res.stdout, res.stdout + res.stderr + log
    assert f"db said: {GREETING}" in log and "failing on purpose" in log, log
    print("ok  the gate failed on a commit whose checks.sh fails after reaching db")

    d = job_on(KILLED, main)
    p = launch("builder", d, ["python", "-c", (
        "import time, urllib.request\n"
        "for _ in range(300):\n"
        "  try:\n"
        "    print(urllib.request.urlopen('http://db:8080/', timeout=3).read().decode(), flush=True); break\n"
        "  except OSError: time.sleep(0.2)\n"
        "time.sleep(300)\n")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    first = p.stdout.readline()
    assert GREETING in first, first
    p.kill()
    p.wait()
    print("ok  a builder reached db, then its run was killed")

    pages = {}
    for job_id in (PAGE, OTHER_PAGE):  # each job's working copy says whose it is, and its dev server serves it
        pages[job_id] = (job_on(job_id, main), c["ports"]["base"] + c["ports"]["step"] * int(job_id[:3]) + 1)
        (t.HOME / "work" / "demo" / "worktrees" / job_id).mkdir(parents=True, exist_ok=True)
        (t.HOME / "work" / "demo" / "worktrees" / job_id / "whoami.txt").write_text(job_id)
    def waiter(role, job_id):
        """A page reviewer that waits for its job's dev server, says where it is, waits to be told to stop, and then
        reaches the dev server once more. Returns the process, its output folder and what it said: whose page it got
        and the dev server's address."""
        at = pages[job_id][1]
        out = Path(f"/vol/demo/runs/{job_id}/{role}/out")
        p = launch(role, pages[job_id][0], ["python", "-c", (
            "import os, socket, time, urllib.request\n"
            "for _ in range(600):\n"
            "  try:\n"
            f"    said = urllib.request.urlopen('http://dev-server:{at}/whoami.txt', timeout=3).read().decode(); break\n"
            "  except OSError: time.sleep(0.2)\n"
            "open('/out/up', 'w').write(said + ' ' + socket.gethostbyname('dev-server'))\n"
            "while not os.path.exists('/out/stop'): time.sleep(0.2)\n"
            f"print('still:', urllib.request.urlopen('http://dev-server:{at}/whoami.txt', timeout=3).read().decode())\n")],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(600):
            if (out / "up").exists() and (out / "up").read_text():
                break
            assert p.poll() is None, p.stdout.read()
            time.sleep(0.2)
        return p, out, (out / "up").read_text().split()

    other_port = pages[OTHER_PAGE][1]
    waiting, other_out, (said, other_address) = waiter("reviewer-ux", OTHER_PAGE)
    assert said == OTHER_PAGE, said
    # This job's ui reviewer: already running when its ux reviewer starts, and still running when that one ends.
    beside, beside_out, (said, beside_address) = waiter("reviewer-ui", PAGE)
    assert said == PAGE, said
    folder, port = pages[PAGE]
    res = launch("reviewer-ux", folder, ["python", "-c", (
        "import socket, time, urllib.request\n"
        "for _ in range(600):\n"
        "  try:\n"
        f"    print('own:', urllib.request.urlopen('http://dev-server:{port}/whoami.txt', timeout=3).read().decode()); break\n"
        "  except OSError: time.sleep(0.2)\n"
        "try:\n"
        f"  socket.create_connection(('{other_address}', {other_port}), 3).close(); print('other: connects')\n"
        "except OSError: print('other: does not connect')\n"
        "print('at:', socket.gethostbyname('dev-server'))\n")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out, _ = res.communicate(timeout=300)
    (other_out / "stop").write_text("")
    waiting.communicate(timeout=120)
    assert res.returncode == 0 and f"own: {PAGE}" in out and "other: does not connect" in out, out
    assert waiting.returncode == 0
    print("ok  each page reviewer reached its own job's dev server by name, and not the other job's by address")
    assert f"at: {beside_address}" in out, f"the job's page reviewers reach one dev server: {out} / {beside_address}"
    (beside_out / "stop").write_text("")
    said, _ = beside.communicate(timeout=120)
    assert beside.returncode == 0 and f"still: {PAGE}" in said, said
    print("ok  a job's two page reviewers at once shared its one dev server, which writes in the working copy, and it"
          " stayed up until the last of them ended")


if __name__ == "__main__":
    {"control": control}.get(sys.argv[1] if len(sys.argv) > 1 else "", host)()
    if len(sys.argv) == 1:
        print("all passed")
