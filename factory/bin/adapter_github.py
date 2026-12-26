"""The github-actions deploy adapter (RM-016): starts and reads a project's own deploy workflow through gh, so HSF
holds no deploy credential. Not wired: nothing calls it yet. Contract: reference/design/rm016-release.md, 4.4.

Usage: adapter_github.Adapter(repo, workflow, base), where repo is the absolute path of the project's clone, then
deploy(), status(), current() and rollback(). Each returns a plain dict or raises AdapterError with the reason. Nothing
is retried here; the caller decides.

A limit of the contract: a release's deploy, its rollback and its next environment all share one release id, and only
dispatched_at tells their runs apart. When an earlier run of the release was created at or after dispatched_at, status()
reports that run, or `duplicate` once both are listed.

The project's workflow must:
- take the inputs sha, environment, release_id and action (deploy or rollback), and have release_id in its run-name;
- make a GitHub deployment of the sha input in its deploy job, as the environment's newest. The one GitHub makes by
  itself for a job with an environment names the base branch's tip, which a rollback never deploys;
- optionally set that deployment's payload.digest to the artifact's sha256:<64 hex>. The payload is an object.
"""

import json
import os
import re
import shlex
import subprocess
import tempfile
import time
from pathlib import Path

import proc

GH = shlex.split(os.environ.get("FACTORY_GH", "")) or ["gh"]  # tests point this at a stand-in
TIMEOUT = 60  # seconds, for each gh call
CAP = 64 * 1024  # bytes: the most one gh reply may hold
RUNS = 200  # the most runs one status() lists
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


class Adapter:
    def __init__(self, repo, workflow, base):
        # Absolute, and a clone itself: from None, "" or a plain folder, gh would use whatever clone it finds there.
        if not (isinstance(repo, (str, Path)) and Path(repo).is_absolute() and (Path(repo) / ".git").exists()):
            raise AdapterError("bad repo")
        self.repo, self.workflow, self.base = Path(repo), shaped("workflow", workflow), shaped("base", base)

    def _gh(self, *args):
        """What one gh call printed, as bytes. It runs in the clone, so {owner}/{repo} is the clone's origin."""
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

        ends = time.monotonic() + TIMEOUT
        p = subprocess.Popen([*GH, *args], cwd=self.repo, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                             start_new_session=not proc.WINDOWS)  # kill_tree's POSIX condition
        try:
            while (running := p.poll() is None) and not full() and time.monotonic() < ends:
                time.sleep(0.05)
        finally:
            if p.poll() is None:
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
        shaped("time", dispatched_at)  # the caller records it first: without it status() cannot find the run
        self._gh("workflow", "run", self.workflow, "--ref", self.base, "-f", f"sha={shaped('sha', sha)}",
                 "-f", f"environment={shaped('environment', env)}",
                 "-f", f"release_id={shaped('release id', release_id)}", "-f", f"action={action}")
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
        """Where the run dispatched for release_id at or after dispatched_at is: pending (not listed yet), running,
        success or failure. On success, sha and digest are what the run deployed, from current(); until then None. The
        run's own head commit is no evidence of that: it is the base branch's tip, whatever the sha input was."""
        shaped("environment", env)
        shaped("release id", release_id)
        shaped("time", dispatched_at)
        runs = self._rows("run", "list", "--workflow", self.workflow, "--event", "workflow_dispatch",
                          "--created", f">={dispatched_at}", "--limit", str(RUNS),
                          "--json", "databaseId,displayTitle,status,conclusion,createdAt")
        if len(runs) >= RUNS:  # the list may be cut short, so a missing or second run would not show
            raise AdapterError(f"{RUNS} runs or more since {dispatched_at}")
        if not all(isinstance(r.get("displayTitle"), str) for r in runs):
            raise AdapterError("bad title")
        mine = [r for r in runs if re.search(rf"(?<![0-9]){release_id}(?![0-9a-f])", r["displayTitle"])
                and shaped("time", r.get("createdAt")) >= dispatched_at]
        if len(mine) > 1:
            raise AdapterError("duplicate")
        if not mine:
            return {"state": "pending", "run_id": None, "sha": None, "digest": None}
        run, conclusion = mine[0], mine[0].get("conclusion")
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
