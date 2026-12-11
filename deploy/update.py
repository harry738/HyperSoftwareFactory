"""Move the docker-mode engine to the newest main in one step, without killing a run (RM-005). From the repo root:

  python deploy/update.py [--wait <seconds>]

Refuses, and changes nothing, on a dirty tree, a branch other than main, a main that is not a fast-forward of the
checkout, or a control service that is not running. Otherwise it holds every project's run.lock inside control (so
no new `factory run` or loop run starts, and one in progress finishes first), waits up to --wait seconds (default
3600) for that, then fast-forwards the checkout, builds the image stamped with the version and commit (RM-108),
recreates the services on it and checks that control reports the new identity. It never stops a run: if a run is
still going after --wait seconds, it gives up and builds nothing.

FACTORY_DOCKER replaces the docker command (tests use a stand-in). Host-side only: not copied into the image.
"""

import argparse
import os
import queue
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

DOCKER = shlex.split(os.environ.get("FACTORY_DOCKER", "docker"))
COMPOSE = [*DOCKER, "compose", "-f", "deploy/compose.yaml"]
IMAGE_BIN = "/opt/factory/factory/bin"  # deploy/Dockerfile copies factory/ to /opt/factory/factory
BUILD_SECONDS = 1800  # the holder's deadline is --wait plus this, so it can never outlive a stuck build for long

# Runs inside control as `python -c HOLDER <bin dir> <deadline seconds>`. Passed inline, so it works against an image
# built before this script existed. It takes every project's run.lock the way `factory run` does (factory/bin/factory),
# keeps each one it has while it waits for the rest, prints `held` once it has all of them, and ends, dropping every
# lock, when its stdin closes or the deadline passes. ponytail: stdin EOF is the release; docker exec passes no signals.
HOLDER = r'''
import sys
sys.path[0] = sys.argv[1]  # before any other import: -c puts the cwd (the writable home) first
import os, threading, time
from pathlib import Path
import proc
end = time.monotonic() + float(sys.argv[2])
def lifeline():
    sys.stdin.buffer.read()
    os._exit(0)
threading.Thread(target=lifeline, daemon=True).start()
home = Path(os.environ.get("FACTORY_HOME") or Path.home() / "factory-home")
files = {}
for p in sorted((home / "projects").glob("*")):
    if (p / "config.json").exists():
        folder = home / "work" / p.name
        folder.mkdir(parents=True, exist_ok=True)
        files[p.name] = (folder / "run.lock").open("w")
held, said = set(), None
while True:
    held |= {n for n, f in files.items() if n not in held and proc.try_lock(f)}
    left = sorted(set(files) - held)
    if not left:
        break
    if left != said:
        print("waiting " + " ".join(left), flush=True)
        said = left
    if time.monotonic() > end:
        os._exit(1)
    time.sleep(1)
print("held", flush=True)
while time.monotonic() < end:
    time.sleep(1)
os._exit(0)
'''


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True)


def refuse(msg):
    print(f"update: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def tree_moved():
    """Why the checkout cannot be built as is (dirty, or not on main), or None."""
    if git("status", "--porcelain").stdout.strip():
        return "the checkout has uncommitted or untracked files; commit or remove them first"
    if git("symbolic-ref", "--short", "-q", "HEAD").stdout.strip() != "main":
        return "the checkout is not on branch main; check out main first"
    return None


def control_version():
    """What `factory --version` prints in control, or None when control does not answer."""
    res = subprocess.run([*COMPOSE, "exec", "-T", "control", "factory", "--version"], capture_output=True, text=True,
                         stdin=subprocess.DEVNULL)
    return res.stdout.strip() if res.returncode == 0 else None


def expected():
    version = Path("factory/VERSION").read_text(encoding="utf-8").strip()
    return version, git("rev-parse", "--short=7", "HEAD").stdout.strip()


def release(holder):
    try:
        holder.stdin.close()
    except OSError:
        pass
    try:
        holder.wait(timeout=60)
    except subprocess.TimeoutExpired:
        holder.kill()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="deploy/update.py")
    ap.add_argument("--wait", type=int, default=3600, help="seconds to wait for runs in progress (default 3600)")
    wait = ap.parse_args(argv).wait
    if not Path("deploy/compose.yaml").is_file():  # compose, VERSION and git all act on the cwd
        refuse("run it from the repo root (deploy/compose.yaml not found here)")

    if tree_moved():
        refuse(tree_moved())
    if git("fetch", "origin", "main").returncode != 0:
        refuse("git fetch origin main failed")
    if git("merge-base", "--is-ancestor", "HEAD", "origin/main").returncode != 0:
        refuse("the update is not a fast-forward: main has commits that origin/main does not")
    old = control_version()
    if old is None:
        refuse("control is not running; start the services first (docker compose -f deploy/compose.yaml up -d)")
    version, head = expected()
    if git("rev-parse", "origin/main").stdout.strip() == git("rev-parse", "HEAD").stdout.strip() \
            and old == f"hsf {version}+{head}":
        print(f"already at {old}")
        return 0

    # Hold every project's run lock in control before anything moves: a run in progress finishes, none starts.
    holder = subprocess.Popen([*COMPOSE, "exec", "-T", "control", "python", "-c", HOLDER, IMAGE_BIN,
                               str(wait + BUILD_SECONDS)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(l.strip()) for l in holder.stdout] + [lines.put(None)],
                     daemon=True).start()
    end, busy, ok = time.monotonic() + wait, "a project", False
    while not ok:
        try:
            line = lines.get(timeout=max(0.0, end - time.monotonic()))
        except queue.Empty:
            break
        if line is None:  # the holder ended without taking the locks: not a run in progress
            release(holder)
            refuse(f"the lock holder in control ended without taking the locks (exit {holder.returncode}); "
                   "nothing was built or restarted")
        if line.startswith("waiting "):
            busy = line.split()[1]
        ok = line == "held"
    if not ok:
        release(holder)
        refuse(f"a run is still in progress for {busy} after {wait}s; nothing was built or restarted")

    # The wait can be long: the tree that is built must still be the clean main the RM-108 stamp claims.
    if tree_moved():
        release(holder)
        refuse("the checkout changed while waiting; nothing was built or restarted")
    if git("merge", "--ff-only", "origin/main").returncode != 0:
        release(holder)
        refuse("git merge --ff-only origin/main failed; nothing was built or restarted")
    if tree_moved():
        release(holder)
        refuse("the checkout changed while waiting; nothing was built or restarted")
    version, head = expected()
    env = {**os.environ, "HSF_VERSION": version, "HSF_REVISION": head}
    if subprocess.run([*COMPOSE, "build"], env=env, stdin=subprocess.DEVNULL).returncode != 0:
        release(holder)
        refuse(f"build failed; control still runs {old}")
    if holder.poll() is not None:  # past its deadline, or control restarted: a run may have started since
        release(holder)
        refuse(f"the run locks were released before the restart (holder ended); image built but nothing "
               f"restarted, control still runs {old}")
    # Recreating control ends the holder with the old container, and with it every lock it held.
    up = subprocess.run([*COMPOSE, "up", "-d", "--no-build", "--force-recreate"], stdin=subprocess.DEVNULL)
    release(holder)
    if up.returncode != 0:
        refuse("docker compose up failed; see docker compose -f deploy/compose.yaml ps")
    new, want = None, f"hsf {version}+{head}"
    for _ in range(10):  # control may take a moment to answer after the recreate
        new = control_version()
        if new is not None:
            break
        time.sleep(2)
    if new != want:
        refuse(f"control reports {new} after the update, expected {want}")
    print(f"updated {old} -> {new}")
    print("Loops listed in FACTORY_LOOP_PROJECTS start again with control. A loop started by hand with "
          "`dc exec -d` has ended: start it again (deploy/README.md, step 7).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
