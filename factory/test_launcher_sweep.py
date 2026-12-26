"""The launcher's start-up sweep: every container an earlier launcher left on its work volume goes, a plain builder's
too, and nothing else does (RM-005).

Run from anywhere: python factory/test_launcher_sweep.py
Uses a stand-in for docker that applies label filters to a list of containers; needs no Docker, network or model.
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-launcher-sweep-test-"))
os.environ.update(FACTORY_DOCKER="docker", FACTORY_JOB_IMAGE="factory-image:test",
                  FACTORY_WORK_VOLUME="factory-work-test", FACTORY_HOME=str(TMP))
sys.path.insert(0, str(BIN))
loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
loader.exec_module(launcher)


class Docker:
    """Containers and networks by id, each with its labels. `stuck` ids cannot be removed, `vanishing` ones go between
    ps and rm, and `down` is an engine that answers nothing."""

    def __init__(self, containers, networks=(), stuck=(), vanishing=(), down=False):
        self.containers, self.networks = dict(containers), dict(networks)
        self.stuck, self.vanishing, self.down = stuck, vanishing, down

    def run(self, args, **_):
        args = args[1:]
        if self.down:
            return subprocess.CompletedProcess(args, 1, "", "Cannot connect to the Docker daemon")
        if args[0] == "ps" or args[:2] == ["network", "ls"]:
            wanted = [args[i + 1].removeprefix("label=") for i, a in enumerate(args) if a == "--filter"]
            found = [i for i, labels in (self.containers if args[0] == "ps" else self.networks).items()
                     if all(w in labels or w in [label.split("=")[0] for label in labels] for w in wanted)]
            return subprocess.CompletedProcess(args, 0, "\n".join(found), "")
        kind, ids = ((self.networks, args[2:]) if args[0] == "network" else
                     (self.containers, [a for a in args[1:] if not a.startswith("-")]))
        errors = []
        for i in ids:
            if i in self.vanishing:
                kind.pop(i, None)
            if i not in kind:
                errors.append(f"Error response from daemon: No such container: {i}")
            elif i in self.stuck:
                errors.append(f"Error response from daemon: cannot remove container {i}: device busy")
            else:
                del kind[i]
        return subprocess.CompletedProcess(args, int(bool(errors)), "", "\n".join(errors))


def swept(docker, start=launcher.sweep):
    """What the launcher printed while it swept against this stand-in."""
    real, out = launcher.subprocess, io.StringIO()
    launcher.subprocess = SimpleNamespace(run=docker.run)
    try:
        with contextlib.redirect_stdout(out):
            start()
    finally:
        launcher.subprocess = real
    return out.getvalue()


def builder():
    """The labels the launcher gives a builder of a project with no test services."""
    args, _, companions = launcher.plan({"project": "project-alpha", "job": "007-add-a-page", "role": "builder",
                                         "command": ["claude"], "env": {}})
    labels = [args[i + 1] for i, a in enumerate(args) if a == "--label"]
    assert not companions and not any(label.startswith("factory.run=") for label in labels), labels
    return labels


ELSEWHERE = ["factory.role=builder", "factory.run=x", "factory.volume=another-work-volume"]


def test_a_plain_job_container_goes_and_every_other_container_stays():
    docker = Docker({"job": builder(), "service": [*builder(), "factory.run=y"], "elsewhere": ELSEWHERE,
                     "unlabelled": []},
                    networks={"net": ["factory.run=y", "factory.volume=factory-work-test"], "other-net": ELSEWHERE,
                              "not-a-run": ["factory.volume=factory-work-test"]})
    assert swept(docker) == ""
    assert set(docker.containers) == {"elsewhere", "unlabelled"}, docker.containers
    assert set(docker.networks) == {"other-net", "not-a-run"}, docker.networks


def test_it_is_gone_before_the_launcher_takes_a_request():
    docker = Docker({"job": builder()})

    class Bound(Exception):
        pass

    def bind(*_):
        assert not docker.containers, "the socket opened with an earlier launcher's container still there"
        raise Bound

    real, launcher.socket = launcher.socket, SimpleNamespace(socket=bind, AF_UNIX=0, SOCK_STREAM=0)
    try:
        swept(docker, lambda: launcher.serve(str(TMP / "launcher.sock")))
    except Bound:
        pass
    else:
        raise AssertionError("serve never opened its socket")
    finally:
        launcher.socket = real


def test_a_docker_failure_is_named():
    out = swept(Docker({"job": builder()}, down=True))
    assert "could not list" in out and "Cannot connect to the Docker daemon" in out, out
    docker = Docker({"held": builder(), "job": builder()}, stuck=["held"])
    out = swept(docker)
    assert "could not remove" in out and "held" in out and "device busy" in out, out
    assert set(docker.containers) == {"held"}, docker.containers


def test_a_container_that_went_by_itself_is_not_called_a_leftover():
    docker = Docker({"gone": builder(), "job": builder()}, vanishing=["gone"])
    assert swept(docker) == ""
    assert not docker.containers, docker.containers
    out = swept(Docker({"gone": builder(), "held": builder()}, stuck=["held"], vanishing=["gone"]))
    assert "held" in out and "gone" not in out, out


def test_the_runbook_starts_the_launcher_again_after_a_failed_sweep():
    """Step 4 stops launcher and egress-model; only step 6's `dc up -d` starts them again."""
    runbook = (BIN.parents[1] / "docs" / "runbooks" / "emergency-stop.md").read_text(encoding="utf-8")
    step = runbook[runbook.index("\n6. "):runbook.index("\n7. ")]
    assert "could not list" in step and "could not remove" in step and "dc up -d" in step, step
    assert "run step 4 again, then this step again" in step, step


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
