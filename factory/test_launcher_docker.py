"""Agent stages in real job containers: the launcher, docker mode and deploy/verify.py's job checks, end to end.

Run from anywhere: python factory/test_launcher_docker.py
Runs only where a Linux Docker engine answers (`docker info`); elsewhere it prints a skip line and exits 0.
It builds a small image with the engine in it, starts the launcher in one container and the engine in another
(no network for either), and has `factory run` take two issues through intake with test_run.py's stand-in
for gh and a stand-in for claude that runs inside the job container:

  issue 1  the stand-in tries to write job.json, the working copy, the root and another stage's review, then
           rejects the issue; only its intake.md is copied in, and its cost row is as in local mode
  issue 2  the stand-in goes silent; the stall kill hangs up, and the launcher kills and removes the container

The same file is the engine's script (`control`) and the stand-in (`stage`) inside the containers.
"""

import json
import os
import re
import secrets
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
FROM python:3.14-slim
COPY --from=docker /usr/local/bin/docker /usr/local/bin/docker
RUN apt-get update && apt-get install -y --no-install-recommends git lsof && rm -rf /var/lib/apt/lists/*
RUN groupadd -g 10001 factory && useradd -u 10001 -g 10001 -m -s /bin/bash factory \\
 && install -d -o factory -g factory /home/factory/factory-home /home/factory/factory-home/work /home/factory/.claude \\
      /run/launcher /vol
COPY factory /opt/factory/factory
COPY .claude/agents /opt/factory/.claude/agents
COPY deploy/verify.py /opt/factory/deploy/verify.py
ENV FACTORY_HOME=/home/factory/factory-home CLAUDE_CONFIG_DIR=/home/factory/.claude PYTHONDONTWRITEBYTECODE=1
USER factory
WORKDIR /home/factory
"""
FAKE_TOKEN = "ghp_" + "A1b2C3d4" * 5  # shaped like a GitHub token, so verify.py's file scan would find a leak


def docker(*args, **kw):
    return subprocess.run(["docker", *args], capture_output=True, text=True, **kw)


def available():
    try:
        res = docker("info", "--format", "{{.OSType}}", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0 and res.stdout.strip() == "linux"


def host():
    """Build the image, start the launcher, run the engine's part, then check no job container is left."""
    if not available():
        print("skipped: no Linux Docker engine here")
        return
    build = docker("build", "-q", "-t", IMAGE, "-f", "-", str(ROOT), input=DOCKERFILE, timeout=900)
    assert build.returncode == 0, build.stdout + build.stderr
    tag = secrets.token_hex(4)
    work, sock, launcher = f"factory-test-work-{tag}", f"factory-test-launcher-{tag}", f"factory-test-launcher-{tag}"
    socket_mount = "/var/run/docker.sock:/var/run/docker.sock"
    gid = docker("run", "--rm", "-v", socket_mount, IMAGE, "python", "-c",
                 "import os; print(os.stat('/var/run/docker.sock').st_gid)")
    assert gid.returncode == 0, gid.stderr
    try:
        for v in (work, sock):
            assert docker("volume", "create", v).returncode == 0
        res = docker("run", "-d", "--name", launcher, "--network", "none", "--user", "10001:10001",
                     "--group-add", gid.stdout.strip(), "--read-only", "--cap-drop", "ALL",
                     "--security-opt", "no-new-privileges:true", "--init", "-v", socket_mount, "-v", f"{sock}:/run/launcher",
                     "-e", f"FACTORY_JOB_IMAGE={IMAGE}", "-e", f"FACTORY_WORK_VOLUME={work}",
                     IMAGE, "python", "/opt/factory/factory/bin/launcher")
        assert res.returncode == 0, res.stderr
        for _ in range(50):
            if "listening" in docker("logs", launcher).stdout:
                break
            time.sleep(0.2)
        res = docker("run", "--rm", "--network", "none", "-v", f"{work}:/vol", "-v", f"{sock}:/run/launcher",
                     IMAGE, "python", ME, "control", timeout=900)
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
        docker("rm", "-f", launcher)
        for v in (work, sock):
            docker("volume", "rm", "-f", v)


def control():
    """In the engine's container: test_run.py's stand-ins and repo, with the project's work folder on the volume."""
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

    t.config(stage_stall_minutes=0.05)  # 3s
    t.label(2)
    start = time.monotonic()
    res = t.factory("run", "demo", "2", **stand_in)
    out = res.stdout + res.stderr
    assert res.returncode == 0, out
    assert time.monotonic() - start < 90, "the stall kill must not wait for the stand-in's two minutes"
    j = t.job(2)
    assert j["stage"] == "needs-human" and j["stopped_in"] == "intake", (j, out)
    row = [json.loads(line) for line in (t.folder(2) / "usage.jsonl").read_text().splitlines()][-1]
    assert row["how"] == "stall" and row["estimated"] is True and row["cost_usd"] == 5, row
    print("ok  a stalled stage in a job container is stopped and handed to a person, as in local mode")


def stage():
    """The stand-in for claude, inside the job container: issue 1 tries what it must not, issue 2 goes silent."""
    a = sys.argv[2:]
    agent = Path(a[a.index("--append-system-prompt-file") + 1]).stem.removeprefix("agent-")
    issue = int(re.search(r"Issue: #(\d+)\.", a[a.index("-p") + 1]).group(1))
    print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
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


if __name__ == "__main__":
    {"control": control, "stage": stage}.get(sys.argv[1] if len(sys.argv) > 1 else "", host)()
    if len(sys.argv) == 1:
        print("all passed")
