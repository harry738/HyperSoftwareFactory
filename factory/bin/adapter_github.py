"""The github-actions deploy adapter (RM-016): starts and reads a project's own deploy workflow through gh, so HSF
holds no deploy credential. Not wired: nothing calls it yet. Contract: reference/design/rm016-release.md, 4.4.

Usage: adapter_github.Adapter(repo, workflow, base), where repo is the absolute path of the project's clone, then
deploy(), status(), current() and rollback(). Each returns a plain dict or raises AdapterError with the reason. Nothing
is retried here; the caller decides.

The release_id input is `<release id>.<environment>.<dispatched_at, digits, T and Z only>.<action>`. A release's deploy,
its rollback and its next environment share one release id, and a run's title is all status() can know it by. So give
each dispatch a dispatched_at of its own.

The project's workflow must:
- take the inputs sha, environment, release_id and action (deploy or rollback), and have all of release_id in its
  run-name, with no letter, digit, `_` or `-` right after it;
- make a GitHub deployment of the sha input in its deploy job, as the environment's newest. The one GitHub makes by
  itself for a job with an environment names the base branch's tip, which a rollback never deploys;
- optionally set that deployment's payload.digest to the artifact's sha256:<64 hex>. The payload is an object.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import proc

GH = shlex.split(os.environ.get("FACTORY_GH", "")) or ["gh"]  # tests point this at a stand-in
TIMEOUT = 60  # seconds, for each gh call
CAP = 64 * 1024  # bytes: the most one gh reply may hold
RUNS = 200  # the most runs one status() lists
ELSEWHERE = ("GH_REPO", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")  # see _run()
UNFINISHED = ("queued", "requested", "waiting", "pending", "in_progress")
SHAPES = {
    "base": r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*",  # as the launcher's branch names
    "digest": r"sha256:[0-9a-f]{64}",
    "environment": r"[a-z0-9-]{1,40}",
    "release id": r"[0-9]{14}-[0-9a-f]{12}",
    "sha": r"[0-9a-f]{40}",
    "time": r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",  # fixed width, so times compare as text
    "workflow": r"[A-Za-z0-9._-]+\.ya?ml",
}


class AdapterError(Exception):
    """GitHub could not be asked or its answer cannot be trusted. Never a deploy result."""


def shaped(kind, value):
    """value, when it is a string of that kind's exact shape. The message leaves out the value: it may be the CI's."""
    if not isinstance(value, str) or not re.fullmatch(SHAPES[kind], value):
        raise AdapterError(f"bad {kind}")
    return value


def number(kind, value):
    if type(value) is not int or value < 1:  # not isinstance: True is an int
        raise AdapterError(f"bad {kind}")
    return value


def stamp(at):
    """A time as the release_id input holds it: without the colons, which a file or image name may not have."""
    return re.sub("[-:]", "", shaped("time", at))


class Adapter:
    def __init__(self, repo, workflow, base):
        # Absolute, and a folder with a .git of its own: from None or "", gh would run in the engine's own folder.
        if not (isinstance(repo, (str, Path)) and Path(repo).is_absolute() and (Path(repo) / ".git").exists()):
            raise AdapterError("bad repo")
        self.repo, self.workflow, self.base = Path(repo), shaped("workflow", workflow), shaped("base", base)

    def _gh(self, *args):
        """What one gh call printed, as bytes. {owner}/{repo} is the repository gh picks from the clone's remotes, as it
        does for every other gh call HSF makes there."""
        if proc.WINDOWS and GH[0].lower().endswith((".bat", ".cmd")):
            raise AdapterError("gh is a batch file: cmd.exe would read the & and > in its arguments")
        try:
            # Files, not pipes: a child of gh can hold a pipe open for as long as it runs, whatever happened to gh.
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                return self._run(args, out, err)
        except OSError as e:
            raise AdapterError(f"gh did not start ({type(e).__name__})") from None

    def _run(self, args, out, err):
        def full():  # ponytail: asked every 0.05 s, so the disk can hold more than CAP for a moment; memory never does
            return max(os.fstat(f.fileno()).st_size for f in (out, err)) > CAP

        def ended():  # POSIX: p is not reaped yet, so the number that kill_tree gets cannot be another group's by then
            if proc.WINDOWS:
                return p.poll() is not None
            return os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None

        # gh asks git for the remotes. GIT_DIR makes git read this clone or fail: without it git tries the folders above
        # a .git that is no repository. The variables in ELSEWHERE would name or add another repository.
        env = {**{k: v for k, v in os.environ.items() if k not in ELSEWHERE}, "GIT_DIR": str(self.repo / ".git")}
        ends = time.monotonic() + TIMEOUT
        p = subprocess.Popen([sys.executable, "-X", "utf8", __file__, str(self.repo), *GH, *args], env=env,
                             stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                             start_new_session=not proc.WINDOWS)  # kill_tree's POSIX condition
        try:
            while (running := not ended()) and not full() and time.monotonic() < ends:
                time.sleep(0.05)
        finally:  # What an ended gh left running goes too: here on POSIX, with p on Windows (see the end of this file).
            # ponytail: not a child that left gh's session (POSIX) or its job object (Windows) on purpose
            if not proc.WINDOWS or p.poll() is None:
                proc.kill_tree(p.pid)
            p.kill()
        if full():
            raise AdapterError("a gh reply over 64 KB")
        if running:
            raise AdapterError("timeout")
        out.seek(0)
        err.seek(0)
        if p.returncode:
            why = "".join(c if c.isprintable() else " " for c in err.read(CAP).decode("utf-8", "replace"))
            raise AdapterError(f"`gh {args[0]} {args[1]}` exited {p.returncode}: {' '.join(why.split())[:200]}")
        return out.read(CAP)

    def _rows(self, *args):
        """The JSON list of objects one gh call printed."""
        try:
            rows = json.loads(self._gh(*args).decode("utf-8"))
        except (ValueError, RecursionError):  # not UTF-8, not JSON, or a payload nested too deep to read
            raise AdapterError(f"`gh {args[0]}` did not print JSON") from None
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise AdapterError(f"`gh {args[0]}` did not print a list of objects")
        return rows

    def _dispatch(self, action, env, sha, release_id, dispatched_at):
        # The caller records dispatched_at first: without it status() cannot find the run.
        tag = f"{shaped('release id', release_id)}.{shaped('environment', env)}.{stamp(dispatched_at)}.{action}"
        self._gh("workflow", "run", self.workflow, "--ref", self.base, "-f", f"sha={shaped('sha', sha)}",
                 "-f", f"environment={env}", "-f", f"release_id={tag}", "-f", f"action={action}")
        return {"run_id": None}  # the run takes seconds to appear; status() finds it

    def deploy(self, env, sha, release_id, dispatched_at):
        """Start deploying commit sha to env. After an AdapterError the run may still have started: ask status()."""
        return self._dispatch("deploy", env, sha, release_id, dispatched_at)

    def rollback(self, env, sha, release_id, dispatched_at):
        """Start deploying the known-good commit sha to env again. Otherwise the same as deploy()."""
        return self._dispatch("rollback", env, sha, release_id, dispatched_at)

    def current(self, env):
        """What is deployed in env now, by GitHub's record: its newest deployment, once that one succeeded. digest is
        None when the workflow set none."""
        path = "repos/{owner}/{repo}/deployments"
        found = self._rows("api", f"{path}?environment={shaped('environment', env)}&per_page=1")
        if not found:
            raise AdapterError(f"no deployment to {env}")
        live = found[0]
        states = self._rows("api", f"{path}/{number('deployment id', live.get('id'))}/statuses?per_page=1")
        if not states or states[0].get("state") != "success":
            raise AdapterError(f"the newest deployment to {env} is not a success")
        payload = live.get("payload")
        if payload in (None, ""):
            payload = {}
        if not isinstance(payload, dict):
            raise AdapterError("bad payload")
        digest = payload.get("digest")
        return {"sha": shaped("sha", live.get("sha")), "digest": None if digest is None else shaped("digest", digest),
                "at": shaped("time", live.get("created_at"))}

    def status(self, env, release_id, dispatched_at):
        """Where the run is that deploy() or rollback() started with these arguments: pending (not listed yet), running,
        success or failure. On success, sha and digest are what the run deployed, from current(); until then None. The
        run's own head commit is no evidence of that: it is the base branch's tip, whatever the sha input was."""
        asked = shaped("environment", env), stamp(dispatched_at)
        tag = (rf"(?<![0-9]){shaped('release id', release_id)}(?![0-9a-f])"
               rf"(?:\.({SHAPES['environment']})\.([0-9]{{8}}T[0-9]{{6}}Z)\.(deploy|rollback)(?![\w-]))?")
        runs = self._rows("run", "list", "--workflow", self.workflow, "--event", "workflow_dispatch",
                          "--created", f">={dispatched_at}", "--limit", str(RUNS),
                          "--json", "databaseId,displayTitle,status,conclusion,createdAt")
        if len(runs) >= RUNS:  # the list may be cut short, so a missing or second run would not show
            raise AdapterError(f"{RUNS} runs or more since {dispatched_at}")
        if not all(isinstance(r.get("displayTitle"), str) for r in runs):
            raise AdapterError("bad title")
        found = [(r, m.groups()) for r in runs if (m := re.search(tag, r["displayTitle"]))
                 and shaped("time", r.get("createdAt")) >= dispatched_at]
        actions = [action for _, (to, at, action) in found if (to, at) == asked]
        # The run asked about, and any that does or may do the same: sent again, or started by hand.
        same = [r for r, (to, _, action) in found if action is None or to == env and action in actions]
        if len(same) > 1:
            raise AdapterError("duplicate")
        if not same:
            return {"state": "pending", "run_id": None, "sha": None, "digest": None}
        if not actions:
            raise AdapterError("a run of this release does not say which: its title lacks the whole release_id input")
        run, conclusion = same[0], same[0].get("conclusion")
        if run.get("status") not in (*UNFINISHED, "completed"):
            raise AdapterError("bad run status")
        if not isinstance(conclusion, (str, type(None))):
            raise AdapterError("bad conclusion")
        state = "running" if run["status"] in UNFINISHED else "success" if conclusion == "success" else "failure"
        there = {"state": state, "run_id": number("run id", run.get("databaseId")), "sha": None, "digest": None}
        if state != "success":
            return there
        live = self.current(env)
        if live["at"] < run["createdAt"]:  # an earlier deploy's: this run deployed nothing
            raise AdapterError("the run succeeded but made no deployment")
        return {**there, "sha": live["sha"], "digest": live["digest"]}


if __name__ == "__main__":  # _run() starts gh through this: python adapter_github.py <clone> <gh> <arguments>
    proc.setup()  # Windows: a job object that ends with this process, and with it all that gh started and left
    try:
        sys.exit(subprocess.call(sys.argv[2:], cwd=sys.argv[1]))
    except OSError as e:
        sys.exit(f"gh did not start ({type(e).__name__})")
