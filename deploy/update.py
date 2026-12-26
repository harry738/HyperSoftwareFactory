"""Move the docker-mode engine to the newest main in one step, without killing a run (RM-005). From the repo root:

  python deploy/update.py [--wait <seconds>]

Refuses, and changes nothing, on a dirty tree, a branch other than main, a main that is not a fast-forward of the
checkout, or a control service that is not running. Otherwise it holds every project's run.lock inside control (so
no new `factory run` or loop run starts, and one in progress finishes first), waits up to --wait seconds (default
3600) for that, then fast-forwards the checkout, builds the image stamped with the version and commit (RM-108),
recreates the services on it and checks that control reports the new identity. It never stops a run: if a run is
still going after --wait seconds, it gives up and builds nothing.

A loop on the host is covered too: when FACTORY_HOME is set and is a folder, it first takes the run.lock of every
project there the way `factory run` does, within the same --wait, and keeps them until it ends. Only one update runs
per checkout: a lock in its git directory (hsf-update.lock, the holder's PID in hsf-update.pid) makes a second one
refuse at once, naming that PID. Every lock goes when it ends, however it ends.

It rebuilds the base image only. After an update it names each other image in the central containers.images that was
not built from the new commit; that is a warning, and it rebuilds none of them.

FACTORY_DOCKER replaces the docker command (tests use a stand-in). Host-side only: not copied into the image.
"""

import argparse
import json
import os
import queue
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "factory" / "bin"))
import proc  # noqa: E402  this checkout's lock code, imported before the checkout moves

DOCKER = shlex.split(os.environ.get("FACTORY_DOCKER", "docker"))
COMPOSE = [*DOCKER, "compose", "-f", "deploy/compose.yaml"]
BUILT = "software-factory:local"  # the image deploy/compose.yaml builds
IMAGE_BIN = "/opt/factory/factory/bin"  # deploy/Dockerfile copies factory/ to /opt/factory/factory
BUILD_SECONDS = 1800  # the holder's deadline is --wait plus this, so it can never outlive a stuck build for long

# Runs inside control as `python -c HOLDER <bin dir> <deadline seconds>`. Passed inline, so it works against an image
# built before this script existed. It takes every project's run.lock the way `factory run` does (factory/bin/factory),
# keeps each one it has while it waits for the rest, prints `images <json>` when the central config.json lists any
# (null when it cannot be read) and `held` once it has all of them, and ends, dropping every lock, when its stdin
# closes or the deadline passes. ponytail: stdin EOF is the release; docker exec passes no signals.
HOLDER = r'''
import sys
sys.path[0] = sys.argv[1]  # before any other import: -c puts the cwd (the writable home) first
import json, os, threading, time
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
try:
    images = json.loads((home / "config.json").read_text(encoding="utf-8")).get("containers", {}).get("images", [])
except FileNotFoundError:
    images = []
except Exception:
    images = None
if images != []:
    print("images " + json.dumps(images), flush=True)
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


def control_running():
    res = subprocess.run([*COMPOSE, "ps", "-q", "--status", "running", "control"], capture_output=True, text=True,
                         stdin=subprocess.DEVNULL)
    return res.returncode == 0 and bool(res.stdout.strip())


def name_stale_images(images, version, head):
    """Name each image in the central containers.images, but the one just built, that was not built from this commit."""
    if not (isinstance(images, list) and all(isinstance(i, str) for i in images)):
        print("The central containers.images could not be read: project images were not checked.")
        return
    sys.stdout.reconfigure(errors="backslashreplace")  # Windows: a name or docker message outside the console's codepage
    commit, stale = git("rev-parse", "HEAD").stdout.strip(), False
    for image in dict.fromkeys(i for i in images if i != BUILT):
        res = subprocess.run([*DOCKER, "image", "inspect", "--format", "{{json .Config.Labels}}", image],
                             capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        try:
            if res.returncode != 0:
                raise ValueError((res.stderr.strip().splitlines() or [f"exit {res.returncode}"])[-1])
            built = (json.loads(res.stdout) or {}).get("org.opencontainers.image.revision")
            what = f"built from {built}" if built else "build none recorded"
        except (ValueError, AttributeError) as e:
            built, what = None, f"missing or cannot be inspected ({e})"
        if built and len(built) >= 7 and commit.startswith(built):
            continue
        stale = True
        print(f"project image {image}: {what}; the engine is now {head}")
    if stale:
        print("This update did not rebuild them. To rebuild one, from the repo root:\n"
              f"  docker build --build-arg HSF_VERSION={version} --build-arg HSF_REVISION={head} "
              "-f deploy/Dockerfile -t <image> .\n"
              "Add the project's own build arguments (its python and node pins, for example): the image does not "
              "record them.")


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


def single_instance(keep):
    """Take this checkout's update lock, in its git directory, or refuse naming the update that holds it."""
    res = git("rev-parse", "--git-path", "hsf-update.lock")
    if res.returncode != 0:
        refuse("the checkout is not a git repository")
    path = Path(res.stdout.strip())
    f = path.open("a+")  # never "w": that would truncate a file another update holds
    keep.append(f)
    f.seek(0)  # Windows: msvcrt locks the byte at the position, so every update must lock the same one
    pid = path.with_name("hsf-update.pid")
    if proc.try_lock(f):
        pid.write_text(f"{os.getpid()}\n", encoding="utf-8")
        return
    for _ in range(10):  # the holder writes its PID just after it takes the lock
        try:
            holder = pid.read_text(encoding="utf-8").strip()
        except OSError:
            holder = ""
        if holder:
            break
        time.sleep(0.1)
    refuse(f"another update is already running (pid {holder or 'unknown'}); nothing was changed")


def host_locks(end, wait, keep):
    """Take the run.lock of every project in the host's FACTORY_HOME the way `factory run` does, keeping each one while
    it retries the rest until `end`. No FACTORY_HOME, or one that is not a folder: nothing to take."""
    home = os.environ.get("FACTORY_HOME")
    if not home or not Path(home).is_dir():
        return
    files = {}
    for p in sorted((Path(home) / "projects").glob("*")):
        if (p / "config.json").exists():
            try:
                folder = Path(home) / "work" / p.name
                folder.mkdir(parents=True, exist_ok=True)
                files[p.name] = (folder / "run.lock").open("w")
            except OSError as e:
                refuse(f"cannot open the host run lock for {p.name} ({e}); nothing was built or restarted")
            keep.append(files[p.name])
    held = set()
    while True:
        held |= {n for n, f in files.items() if n not in held and proc.try_lock(f)}
        left = sorted(set(files) - held)
        if not left:
            return
        if time.monotonic() > end:
            refuse(f"a run on the host is still in progress for {left[0]} after {wait}s; "
                   "nothing was built or restarted")
        time.sleep(1)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="deploy/update.py")
    ap.add_argument("--wait", type=int, default=3600, help="seconds to wait for runs in progress (default 3600)")
    wait = ap.parse_args(argv).wait
    if not Path("deploy/compose.yaml").is_file():  # compose, VERSION and git all act on the cwd
        refuse("run it from the repo root (deploy/compose.yaml not found here)")
    keep = []  # every lock file and the control holder; released here on every way out, refuse included
    try:
        single_instance(keep)
        return update(wait, keep)
    finally:
        for item in reversed(keep):  # the holder first, the single-instance lock last
            release(item) if isinstance(item, subprocess.Popen) else item.close()


def update(wait, keep):
    if tree_moved():
        refuse(tree_moved())
    if git("fetch", "origin", "main").returncode != 0:
        refuse("git fetch origin main failed")
    if git("merge-base", "--is-ancestor", "HEAD", "origin/main").returncode != 0:
        refuse("the update is not a fast-forward: main has commits that origin/main does not")
    old = control_version()
    if old is None and control_running():
        refuse("control is running but cannot report its version; nothing was changed: see \"Updating by hand\" in "
               "deploy/README.md")
    if old is None:
        refuse("control is not running; start the services first (docker compose -f deploy/compose.yaml up -d)")
    version, head = expected()
    if git("rev-parse", "origin/main").stdout.strip() == git("rev-parse", "HEAD").stdout.strip() \
            and old == f"hsf {version}+{head}":
        print(f"already at {old}")
        return 0

    # One --wait deadline covers the host locks and the holder's: a host run is waited for before control is asked.
    end = time.monotonic() + wait
    host_locks(end, wait, keep)
    # Hold every project's run lock in control before anything moves: a run in progress finishes, none starts.
    holder = subprocess.Popen([*COMPOSE, "exec", "-T", "control", "python", "-c", HOLDER, IMAGE_BIN,
                               str(wait + BUILD_SECONDS)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    keep.append(holder)
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(l.strip()) for l in holder.stdout] + [lines.put(None)],
                     daemon=True).start()
    busy, ok, images = "a project", False, []
    while not ok:
        try:
            line = lines.get(timeout=max(0.0, end - time.monotonic()))
        except queue.Empty:
            break
        if line is None:  # the holder ended without taking the locks: not a run in progress
            holder.wait(timeout=60)
            refuse(f"the lock holder in control ended without taking the locks (exit {holder.returncode}); "
                   "nothing was built or restarted")
        if line.startswith("waiting "):
            busy = line.split()[1]
        if line.startswith("images "):
            images = json.loads(line[len("images "):])
        ok = line == "held"
    if not ok:
        refuse(f"a run is still in progress for {busy} after {wait}s; nothing was built or restarted")

    # The wait can be long: the tree that is built must still be the clean main the RM-108 stamp claims.
    if tree_moved():
        refuse("the checkout changed while waiting; nothing was built or restarted")
    if git("merge", "--ff-only", "origin/main").returncode != 0:
        refuse("git merge --ff-only origin/main failed; nothing was built or restarted")
    if tree_moved():
        refuse("the checkout changed while waiting; nothing was built or restarted")
    version, head = expected()
    env = {**os.environ, "HSF_VERSION": version, "HSF_REVISION": head}
    if subprocess.run([*COMPOSE, "build"], env=env, stdin=subprocess.DEVNULL).returncode != 0:
        refuse(f"build failed; control still runs {old}")
    if holder.poll() is not None:  # past its deadline, or control restarted: a run may have started since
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
    name_stale_images(images, version, head)
    return 0


if __name__ == "__main__":
    sys.exit(main())
