"""job.json is saved although Windows holds the file for a moment (RM-014), and one that stays held still fails.

Run from anywhere: python factory/test_job_save_retry.py
"""

import json
import os
import tempfile
import threading
import time
from pathlib import Path

from test_i323_always_stop import load_job, make_approved_job


def attempt(hold=None, winerror=32, limit=None):
    """Save a cost change while the replace is refused for `hold` seconds (None: for good). Without `winerror` the
    refusal has no Windows code. Returns the error, the saved cost, the number of tries and the seconds it took."""
    with tempfile.TemporaryDirectory(prefix="factory-save-retry-") as td:
        mod = load_job(Path(td))
        job = make_approved_job(mod, Path(td), "014-held")
        job["cost_usd"] = 1
        mod.save(job)
        real, tries, start = Path.replace, [], time.monotonic()

        def held(self, target):
            if Path(target).name == "job.json":
                tries.append(target)
                if hold is None or time.monotonic() - start < hold:
                    e = PermissionError(13, "in use by another process")
                    if winerror:
                        e.winerror = winerror
                    raise e
            return real(self, target)

        if limit is not None:
            mod.proc.BUSY_SECONDS = limit
        Path.replace, failed = held, None
        try:
            mod.save({**job, "cost_usd": 2})
        except PermissionError as e:
            failed = e
        finally:
            Path.replace, mod.proc.BUSY_SECONDS = real, 2
        took = time.monotonic() - start
        return failed, json.loads((mod.JOBS / job["id"] / "job.json").read_text())["cost_usd"], len(tries), took


def test_a_file_held_for_a_moment_is_saved():
    for winerror in (5, 32):
        failed, cost, tries, _ = attempt(hold=0.2, winerror=winerror)
        assert failed is None and cost == 2 and tries > 1, (winerror, failed, cost, tries)


def test_a_file_that_stays_held_raises_after_a_bounded_wait():
    failed, cost, tries, took = attempt(limit=0.2)
    assert failed is not None and failed.winerror == 32, failed
    assert cost == 1, "the old job.json is whole"
    assert tries > 1 and 0.2 <= took < 5, (tries, took)


def test_any_other_refusal_raises_at_once():
    failed, cost, tries, _ = attempt(winerror=None)
    assert failed is not None and cost == 1 and tries == 1, (failed, cost, tries)


def test_a_real_open_handle_on_windows():
    if os.name != "nt":  # Windows: only there does an open file refuse a replace
        return
    with tempfile.TemporaryDirectory(prefix="factory-save-retry-") as td:
        mod = load_job(Path(td))
        job = make_approved_job(mod, Path(td), "014-open")
        mod.save(job)
        path = mod.JOBS / job["id"] / "job.json"
        reader = path.open()
        release = threading.Timer(0.3, reader.close)
        release.start()
        try:
            mod.save({**job, "cost_usd": 2})
        finally:
            release.join()
        assert json.loads(path.read_text())["cost_usd"] == 2
        mod.proc.BUSY_SECONDS = 0.2
        with path.open():
            try:
                mod.save({**job, "cost_usd": 3})
            except PermissionError:
                pass
            else:
                raise AssertionError("a save over a file that stays open must raise")
        assert json.loads(path.read_text())["cost_usd"] == 2


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
