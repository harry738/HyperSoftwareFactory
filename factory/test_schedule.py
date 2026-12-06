"""RM-015 schedule windows: a project with a schedule block starts or resumes jobs only inside one of its windows,
by the local clock (FACTORY_NOW stands in for it here). test_run.py covers the run stopping before each job and stage.

Run from anywhere: python factory/test_schedule.py
Needs nothing but Python.
"""

import os
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402

WEEKEND = {"schedule": {"windows": [{"start_day": "fri", "start": "22:00", "end_day": "mon", "end": "05:00"}]}}


def open_at(config, now):
    os.environ["FACTORY_NOW"] = now
    try:
        return proc.schedule_open(config)
    finally:
        del os.environ["FACTORY_NOW"]


def test_no_schedule_block_always_open():
    assert open_at({}, "wed 12:00")


def test_window_that_wraps_the_week():
    assert not open_at(WEEKEND, "fri 21:59")
    assert open_at(WEEKEND, "fri 22:00")
    assert open_at(WEEKEND, "sun 12:00")
    assert open_at(WEEKEND, "mon 04:59")
    assert not open_at(WEEKEND, "mon 05:00")  # the end is outside: the run stops before its next job
    assert not open_at(WEEKEND, "wed 12:00")


def test_window_inside_one_day():
    night = {"schedule": {"windows": [{"start_day": "tue", "start": "01:00", "end_day": "tue", "end": "06:30"}]}}
    assert open_at(night, "tue 01:00") and not open_at(night, "tue 06:30") and not open_at(night, "wed 02:00")


def test_fails_closed():
    assert not open_at({"schedule": {}}, "sat 12:00")  # a block with no windows never opens
    assert not open_at({"schedule": {"windows": []}}, "sat 12:00")
    bad = {"schedule": {"windows": [{"start_day": "fri", "start": "25:00", "end_day": "mon", "end": "05:00"}]}}
    assert not open_at(bad, "sat 12:00")
    assert not open_at(WEEKEND, "saturday noon")


def test_a_clock_file_is_read_at_each_check():  # test_run.py closes a window mid-run this way
    clock = Path(tempfile.mkdtemp()) / "clock.txt"
    clock.write_text("sat 12:00")
    assert open_at(WEEKEND, f"@{clock}")
    clock.write_text("mon 05:00")
    assert not open_at(WEEKEND, f"@{clock}")
    assert not open_at(WEEKEND, f"@{clock}.missing")  # an unreadable clock file fails closed


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
