"""A state file Windows holds for a moment is still replaced, wherever a refusal would stop a job (RM-014): the evidence
bundle and signing files, the job claim, the base and stopped-check records, the budget and MCP tool records. One that
stays held, or any other refusal, still fails. job.json has its own test, factory/test_job_save_retry.py.

Run from anywhere: python factory/test_replace_when_free.py
Needs ssh-keygen (OpenSSH 8.1 or later).
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from test_i323_always_stop import BIN, load_job

import claim
import evidence
import proc

ENTRIES = [{"kind": "commit", "job": "014-x", "commit": "a" * 40}, {"kind": "criteria", "map": {}}]


@contextmanager
def refused(name, times, winerror=32):
    """os.replace onto a file called `name` is refused `times` times. Yields the list of its tries."""
    real, tries = os.replace, []

    def replace(src, dst, **kw):
        if Path(dst).name == name:
            tries.append(dst)
            if len(tries) <= times:
                e = PermissionError(13, "in use by another process")
                e.winerror = winerror
                raise e
        return real(src, dst, **kw)

    os.replace = replace
    try:
        yield tries
    finally:
        os.replace = real


@contextmanager
def wait_limit(seconds):
    was, proc.BUSY_SECONDS = proc.BUSY_SECONDS, seconds
    try:
        yield
    finally:
        proc.BUSY_SECONDS = was


def digest(folder):
    return json.loads((folder / evidence.BUNDLE).read_text(encoding="utf-8"))["digest"]


def fails(call):
    try:
        call()
    except PermissionError:
        return True
    return False


def test_the_bundle_and_the_signing_files_are_written_after_a_short_refusal():
    for name in (evidence.BUNDLE, evidence.ALLOWED, evidence.SIGNING_KEY + ".pub"):
        for winerror in (5, 32):
            with tempfile.TemporaryDirectory(prefix="factory-replace-") as td:
                with refused(name, times=2, winerror=winerror) as tries:
                    written = evidence.write(Path(td) / "home", td, ENTRIES)
                assert digest(Path(td)) == written and len(tries) == 3, (name, winerror, tries)


def test_a_bundle_that_stays_held_or_is_refused_for_another_reason_raises():
    with tempfile.TemporaryDirectory(prefix="factory-replace-") as td:
        folder, home = Path(td), Path(td) / "home"
        old = evidence.write(home, folder, ENTRIES)
        with refused(evidence.BUNDLE, times=10**6, winerror=None) as tries:
            assert fails(lambda: evidence.write(home, folder, ENTRIES[1:])) and len(tries) == 1, tries
        with wait_limit(0.1), refused(evidence.BUNDLE, times=10**6) as tries:
            assert fails(lambda: evidence.write(home, folder, ENTRIES[1:])) and len(tries) > 1, tries
        assert digest(folder) == old, "the old bundle is whole"


def test_a_bundle_really_held_open_on_windows():
    if os.name != "nt":  # Windows: only there does an open file refuse a replace
        return
    with tempfile.TemporaryDirectory(prefix="factory-replace-") as td:
        folder, home = Path(td), Path(td) / "home"
        evidence.write(home, folder, ENTRIES)
        reader = (folder / evidence.BUNDLE).open()
        real, timers = proc.time.sleep, []

        def close_soon(seconds):  # the first wait means the replace was refused: only then let go of the file
            if not timers:
                timers.append(threading.Timer(0.1, reader.close))
                timers[0].start()
            real(seconds)

        proc.time.sleep = close_soon
        try:
            written = evidence.write(home, folder, ENTRIES[1:])
        finally:
            proc.time.sleep = real
            reader.close()
        assert timers and digest(folder) == written


def test_the_job_state_files_are_replaced_after_a_short_refusal():
    with tempfile.TemporaryDirectory(prefix="factory-replace-") as td:
        job = load_job(Path(td))
        job.STOPPED, job.RED_BASE = job.JOBS / "stopped-checks.json", job.JOBS / "red-base.json"
        job.commit_checks = lambda ref: [("test", "completed", "failure")]
        loader = importlib.machinery.SourceFileLoader("run_mod", str(BIN / "run"))
        run = importlib.util.module_from_spec(importlib.util.spec_from_loader("run_mod", loader))
        loader.exec_module(run)
        run.JOBS = job.JOBS
        run.RESERVATIONS, run.MCP_RECORD = job.JOBS / "reservations.json", job.JOBS / "mcp-tools.json"
        run.CONFIG = {"mcp": {"docs": {"stages": ["builder"]}}}
        for name, write in {
            "stopped-checks.json": lambda: job.save_stopped({"test": [1]}),
            "red-base.json": job.base_red,
            "claims/014-x.json": lambda: claim.claim(job.JOBS, "014-x", "me", 60),
            "reservations.json": lambda: run.save({"r": {"job": "014-x"}}),
            "mcp-tools.json": lambda: run.record_mcp_tools({"id": "014-x", "issue": 1}, "builder", ["docs"],
                                                          ["mcp__docs__read"]),
        }.items():
            path = job.JOBS / name
            with refused(path.name, times=2) as tries:
                assert not fails(write), f"{name}: a short refusal was not waited out"
            assert path.exists() and len(tries) == 3, (name, tries)


if __name__ == "__main__":
    proc.setup()  # Windows: restarts this file in UTF-8 now, not halfway when run loads
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
