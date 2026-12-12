"""Checks that the engine has one layout, the central factory home: without FACTORY_HOME and
FACTORY_PROJECT a script says how to set them and stops, touching nothing in the engine checkout.

Run from anywhere: python factory/test_central_only.py
Needs Python and git. No GitHub access and no model calls.
"""

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
SCRIPTS = [["job", "queue"], ["gate", "1"], ["route", "1"], ["frontier"], ["run"], ["roadmap", "check"], ["roadmap", "sync"]]
LEGACY = ["factory/jobs/", ".worktrees", "factory/checks.sh", "Legacy", "the factory inside the project's repo"]


def child_env(**set_vars):
    """The parent's environment without either variable, plus the ones given. No bytecode is
    written, so a fresh clone gets no factory/bin/__pycache__/ either."""
    env = {k: v for k, v in os.environ.items() if k not in ("FACTORY_HOME", "FACTORY_PROJECT")}
    return {**env, "PYTHONDONTWRITEBYTECODE": "1", **set_vars}


def status():
    return subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--ignored"],
                          stdout=subprocess.PIPE, text=True, check=True).stdout


def assert_stopped(res, what):
    assert res.returncode == 1, (what, res.returncode, res.stderr)
    for phrase in ("FACTORY_HOME", "FACTORY_PROJECT", "factory run", "projects/", "work/"):
        assert phrase in res.stderr, (what, phrase, res.stderr)
    assert re.search(r"FACTORY_HOME=\S+ FACTORY_PROJECT=\S+ python ", res.stderr), (what, res.stderr)


def test_scripts_stop_without_the_variables():
    before = status()
    for args in SCRIPTS:
        for set_vars in ({}, {"FACTORY_HOME": str(ROOT / "no-such-home")}, {"FACTORY_PROJECT": "project-alpha"}):
            res = subprocess.run([sys.executable, str(BIN / args[0]), *args[1:]], cwd=ROOT, env=child_env(**set_vars),
                                 capture_output=True, text=True, timeout=60)
            assert_stopped(res, (args, set_vars))
    assert status() == before, "a script changed the engine checkout"


def test_scripts_stop_for_a_project_name_that_is_not_a_folder_or_has_no_config():
    home = Path(tempfile.mkdtemp(prefix="factory-home-"))
    (home / "projects" / "real").mkdir(parents=True)
    (home / "projects" / "real" / "config.json").write_text("{}")
    (home / "outside").mkdir()
    (home / "outside" / "config.json").write_text("{}")  # what "../outside" would reach from projects/
    before = status()
    for args in SCRIPTS:
        for project, says in (("../outside", "not a plain folder name"), ("a/b", "not a plain folder name"),
                              ("demo.", "not a plain folder name"), ("missing", "onboard it first")):
            res = subprocess.run([sys.executable, str(BIN / args[0]), *args[1:]], cwd=ROOT, capture_output=True,
                                 text=True, timeout=60, env=child_env(FACTORY_HOME=str(home), FACTORY_PROJECT=project))
            assert res.returncode == 1 and says in res.stderr and project in res.stderr, (args, project, res.stderr)
            assert "Traceback" not in res.stderr, (args, project, res.stderr)
    assert sorted(p.relative_to(home).as_posix() for p in home.rglob("*")) == [
        "outside", "outside/config.json", "projects", "projects/real", "projects/real/config.json"]
    assert status() == before, "a script changed the engine checkout"


def test_stop_hook_without_the_variables_does_not_block():
    res = subprocess.run([sys.executable, str(BIN / "gate"), "--hook"], cwd=ROOT, env=child_env(), input="{}",
                         capture_output=True, text=True, timeout=60)
    assert_stopped(res, "gate --hook")


def test_no_script_names_the_legacy_layout():
    files = subprocess.run(["git", "-C", str(ROOT), "ls-files", "factory/bin/"],
                           stdout=subprocess.PIPE, text=True, check=True).stdout.split()
    assert files, "git lists no files under factory/bin/"
    for name in files:
        text = (ROOT / name).read_text(encoding="utf-8")
        for phrase in LEGACY:
            assert phrase not in text, f"{name} names {phrase!r}"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print("all passed")
