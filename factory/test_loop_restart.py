"""Issue #307: `factory loop` detects engine changes in factory/bin between runs,
replaces itself with a fresh process (`os.execv` on POSIX) while keeping its run
counter, never restarts mid-run, and still stops on the stop file.

Run from anywhere: python factory/test_loop_restart.py
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402


def sandbox(run_body):
    tmp = Path(tempfile.mkdtemp(prefix="factory-loop-restart-"))
    home = tmp / "home"
    (home / "projects" / "demo").mkdir(parents=True)
    (home / "projects" / "demo" / "config.json").write_text(json.dumps({"repo": "example/demo"}), encoding="utf-8")
    (home / "work" / "demo").mkdir(parents=True)
    copy_bin = tmp / "bin"
    shutil.copytree(BIN, copy_bin, ignore=shutil.ignore_patterns("__pycache__"))
    (copy_bin / "run").write_text(run_body, encoding="utf-8", newline="\n")
    env = {
        **{k: v for k, v in os.environ.items()
           if k not in ("GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "FACTORY_LOOP_RUN")},
        "FACTORY_HOME": str(home),
        "PYTHONUTF8": "1",
    }
    return tmp, copy_bin, home, env


def run_loop(copy_bin, env, every=1, timeout=60):
    return subprocess.run(
        [sys.executable, str(copy_bin / "factory"), "loop", "demo", "--every", str(every)],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )


def load_factory_module():
    loader = importlib.machinery.SourceFileLoader("factory_cli_mod", str(BIN / "factory"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_engine_change_between_runs_restarts_with_new_code_and_keeps_counter():
    tmp = None
    try:
        run_body = (
            "import os\n"
            "from pathlib import Path\n"
            "bin_dir = Path(__file__).resolve().parent\n"
            "tmp = bin_dir.parent\n"
            "stop = Path(os.environ['FACTORY_HOME']) / 'work' / 'demo' / 'stop'\n"
            "marker = tmp / 'edited'\n"
            "if not marker.exists():\n"
            "    marker.write_text('1', encoding='utf-8')\n"
            "    (tmp / 'pid1').write_text(str(os.getppid()), encoding='utf-8')\n"
            "    src = (bin_dir / 'factory').read_text(encoding='utf-8')\n"
            "    old = 'say(f\"run {n} started {utc()}\")'\n"
            "    assert old in src, 'expected loop start log line'\n"
            "    (bin_dir / 'factory').write_text(src.replace(old, 'say(f\"reloaded run {n} started {utc()}\")', 1), encoding='utf-8', newline='\\n')\n"
            "else:\n"
            "    (tmp / 'pid2').write_text(str(os.getppid()), encoding='utf-8')\n"
            "    stop.touch()\n"
        )
        tmp, copy_bin, _, env = sandbox(run_body)
        res = run_loop(copy_bin, env)
        out = res.stdout + res.stderr
        assert res.returncode == 0, out
        assert "loop: run 1 started " in out and "loop: run 1 ended " in out, out
        assert "loop: engine changed" in out and "restarting before run 2" in out, out
        assert "loop: reloaded run 2 started " in out and "loop: run 2 ended " in out, out
        assert "loop: stop file found, stopping" in out, out
        assert out.count("loop: run 1 started ") == 1, out
        if not proc.WINDOWS:
            assert (tmp / "pid1").read_text() == (tmp / "pid2").read_text(), "os.execv should keep the same PID on POSIX"
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def test_no_engine_change_does_not_restart():
    tmp = None
    try:
        run_body = (
            "import os, sys\n"
            "from pathlib import Path\n"
            "bin_dir = Path(__file__).resolve().parent\n"
            "sys.path.insert(0, str(bin_dir))\n"
            "import proc  # generates __pycache__ inside bin_dir\n"
            "tmp = bin_dir.parent\n"
            "counter = tmp / 'runs'\n"
            "n = int(counter.read_text()) + 1 if counter.exists() else 1\n"
            "counter.write_text(str(n), encoding='utf-8')\n"
            "if n >= 2:\n"
            "    (Path(os.environ['FACTORY_HOME']) / 'work' / 'demo' / 'stop').touch()\n"
        )
        tmp, copy_bin, _, env = sandbox(run_body)
        res = run_loop(copy_bin, env)
        out = res.stdout + res.stderr
        assert res.returncode == 0, out
        assert "loop: run 1 started " in out and "loop: run 1 ended " in out, out
        assert "loop: run 2 started " in out and "loop: run 2 ended " in out, out
        assert "loop: stop file found, stopping" in out, out
        assert "engine changed" not in out and "restarting" not in out, out
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def test_stop_file_stops_loop_even_if_engine_changed():
    tmp = None
    try:
        run_body = (
            "import os\n"
            "from pathlib import Path\n"
            "bin_dir = Path(__file__).resolve().parent\n"
            "with (bin_dir / 'factory').open('a', encoding='utf-8', newline='\\n') as f:\n"
            "    f.write('\\n# touched during run 1\\n')\n"
            "(Path(os.environ['FACTORY_HOME']) / 'work' / 'demo' / 'stop').touch()\n"
        )
        tmp, copy_bin, _, env = sandbox(run_body)
        res = run_loop(copy_bin, env)
        out = res.stdout + res.stderr
        assert res.returncode == 0, out
        assert "loop: run 1 ended " in out and "loop: stop file found, stopping" in out, out
        assert "restarting" not in out and "run 2" not in out, out
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def test_restart_uses_os_execv_on_posix_and_digest_ignores_pycache():
    mod = load_factory_module()
    tmp = Path(tempfile.mkdtemp(prefix="factory-digest-"))
    try:
        (tmp / "a").write_text("v1\n", encoding="utf-8", newline="\n")
        d1 = mod.engine_digest(tmp)
        assert d1 and len(d1) == 64, d1
        (tmp / "__pycache__").mkdir()
        (tmp / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"\x00\x01\x02")
        assert mod.engine_digest(tmp) == d1, "__pycache__ must not change engine_digest"
        (tmp / "a").write_text("v2\n", encoding="utf-8", newline="\n")
        d2 = mod.engine_digest(tmp)
        assert d2 and d2 != d1, (d1, d2)
        assert mod.engine_digest(tmp / "missing") is None

        with mock.patch.object(mod.proc, "WINDOWS", False), mock.patch.object(mod.os, "execv") as m_execv:
            prev = os.environ.get("FACTORY_LOOP_RUN")
            try:
                mod.restart_loop("demo", 60, 3)
                assert os.environ.get("FACTORY_LOOP_RUN") == "3"
                m_execv.assert_called_once_with(
                    sys.executable,
                    [sys.executable, str(mod.BIN / "factory"), "loop", "demo", "--every", "60"],
                )
            finally:
                if prev is None:
                    os.environ.pop("FACTORY_LOOP_RUN", None)
                else:
                    os.environ["FACTORY_LOOP_RUN"] = prev
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_failed_startup_digest_restarts_once_digest_succeeds():
    mod = load_factory_module()
    tmp = Path(tempfile.mkdtemp(prefix="factory-startup-digest-"))
    try:
        home = tmp / "home"
        (home / "projects" / "demo").mkdir(parents=True)
        (home / "projects" / "demo" / "config.json").write_text(json.dumps({"repo": "example/demo"}), encoding="utf-8")
        (home / "work" / "demo").mkdir(parents=True)
        stop = home / "work" / "demo" / "stop"

        class Restarted(Exception):
            pass

        calls = []

        def fake_run(_name):
            calls.append(1)
            if len(calls) >= 2:
                stop.touch()
            return 0

        def fake_restart(name, every, next_run):
            raise Restarted((name, every, next_run))

        buf = io.StringIO()
        new_digest = "abcdef123456" + "0" * 52
        with (
            mock.patch.object(mod, "HOME", home),
            mock.patch.object(mod, "run", side_effect=fake_run),
            mock.patch.object(mod, "engine_digest", side_effect=[None, new_digest]),
            mock.patch.object(mod, "restart_loop", side_effect=fake_restart),
            mock.patch.object(mod.time, "sleep"),
            contextlib.redirect_stdout(buf),
        ):
            try:
                mod.loop("demo", 0)
            except Restarted as e:
                assert e.args[0] == ("demo", 0, 2), e.args
            else:
                raise AssertionError("expected restart once engine_digest succeeded after startup failure:\n" + buf.getvalue())
        out = buf.getvalue()
        assert "loop: engine changed (unknown -> abcdef123456), restarting before run 2" in out, out

        # If engine_digest stays unreadable (None -> None), do not restart.
        calls.clear()
        stop.unlink(missing_ok=True)
        buf2 = io.StringIO()
        with (
            mock.patch.object(mod, "HOME", home),
            mock.patch.object(mod, "run", side_effect=fake_run),
            mock.patch.object(mod, "engine_digest", side_effect=[None, None, None]),
            mock.patch.object(mod, "restart_loop", side_effect=fake_restart),
            mock.patch.object(mod.time, "sleep"),
            contextlib.redirect_stdout(buf2),
        ):
            mod.loop("demo", 0)
        assert "restarting" not in buf2.getvalue(), buf2.getvalue()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
