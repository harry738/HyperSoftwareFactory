"""Checks that two `roadmap sync` processes never write at once: a sync, or an edit, waits while another holds
roadmap.lock, and writes through a temp file of its own, not a fixed <name>.tmp.

Run from anywhere: python factory/test_roadmap_lock.py
Needs Python only. `gh` is a stand-in; no GitHub access and no model calls.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bin"))
import proc  # noqa: E402
from test_roadmap_sync import FACTORY, PY, Home, item, roadmap  # noqa: E402


def test_a_sync_waits_for_the_lock():
    h = Home(roadmap(item("R1.1")))
    env = {**os.environ, "FACTORY_HOME": str(h.root), "PYTHONDONTWRITEBYTECODE": "1",
           "FACTORY_GH": f"{PY} {(h.stand / 'fake_gh.py').as_posix()}"}
    env.pop("FACTORY_PROJECT", None)
    with open(h.conf / "roadmap.lock", "w") as held:
        assert proc.lock(held, wait=False)
        p = subprocess.Popen([sys.executable, str(FACTORY), "roadmap", "project-alpha", "sync"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(3)
        assert p.poll() is None, ("the sync finished while another held roadmap.lock", p.communicate())
        assert not h.status.exists() and not h.runs()
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0, (out, err)
    assert h.runs()[-1]["outcome"] == "ok"


def test_a_sync_reads_the_roadmap_after_it_has_the_lock():
    h = Home(roadmap(item("R1.1")))
    env = {**os.environ, "FACTORY_HOME": str(h.root), "PYTHONDONTWRITEBYTECODE": "1",
           "FACTORY_GH": f"{PY} {(h.stand / 'fake_gh.py').as_posix()}"}
    env.pop("FACTORY_PROJECT", None)
    with open(h.conf / "roadmap.lock", "w") as held:
        assert proc.lock(held, wait=False)
        p = subprocess.Popen([sys.executable, str(FACTORY), "roadmap", "project-alpha", "sync"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(3)
        assert p.poll() is None, ("the sync finished while another held roadmap.lock", p.communicate())
        h.set_roadmap(roadmap({**item("R1.1"), "never_queue": True}))  # the edit the sync is waiting for
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0, (out, err)
    assert json.loads(h.status.read_text(encoding="utf-8"))["items"][0]["ready"] is False


def test_an_edit_waits_for_the_lock():
    h = Home(roadmap(item("R1.1")))
    env = {**os.environ, "FACTORY_HOME": str(h.root), "PYTHONDONTWRITEBYTECODE": "1",
           "FACTORY_GH": f"{PY} {(h.stand / 'fake_gh.py').as_posix()}"}
    env.pop("FACTORY_PROJECT", None)
    path, log = h.conf / "roadmap.json", h.conf / "roadmap.edits.jsonl"
    before = path.read_bytes()
    with open(h.conf / "roadmap.lock", "w") as held:
        assert proc.lock(held, wait=False)
        p = subprocess.Popen([sys.executable, str(FACTORY), "roadmap", "project-alpha", "pin", "R1.1"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(3)
        assert p.poll() is None, ("the edit finished while another held roadmap.lock", p.communicate())
        assert path.read_bytes() == before and not log.exists()
    out, err = p.communicate(timeout=60)
    assert p.returncode == 0, (out, err)
    assert json.loads(path.read_text(encoding="utf-8"))["items"][0]["pinned"] is True
    assert len(log.read_text(encoding="utf-8").splitlines()) == 1


def test_a_sync_does_not_use_a_fixed_tmp_name():
    h = Home(roadmap(item("R1.1")))
    (h.conf / "roadmap.status.json.tmp").mkdir()  # a fixed name is taken; a temp file of its own is not
    res = h.run()
    assert res.returncode == 0, (res.stdout, res.stderr)
    assert json.loads(h.status.read_text(encoding="utf-8"))["items"][0]["id"] == "R1.1"
    assert not [p for p in h.conf.iterdir() if p.name.endswith(".tmp") and p.is_file()]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok {name} ({time.monotonic() - start:.1f}s)")
