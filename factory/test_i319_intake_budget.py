"""Alert intake budget reservation under the shared budget lock (RM-073, #319): intake reserves and settles its
$0.10 cap through jobs/budget.lock and jobs/reservations.json so overlapping factory run stages and intake cannot
exceed daily_budget_usd.

Run from anywhere: python factory/test_i319_intake_budget.py
"""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import proc  # noqa: E402


def setup_env(tmp, daily_budget=0.15, claude_script=None):
    home, drop, log = tmp / "home", tmp / "drop", tmp / "calls.jsonl"
    conf = home / "projects" / "demo"
    jobs = home / "work" / "demo" / "jobs"
    conf.mkdir(parents=True)
    drop.mkdir()
    jobs.mkdir(parents=True)
    (conf / "config.json").write_text(
        json.dumps({"repo": "example/demo", "daily_budget_usd": daily_budget}), encoding="utf-8")
    stub = tmp / "stub.py"
    if claude_script is None:
        claude_script = (
            f"import json, os, sys\n"
            f"inp = sys.stdin.read()\n"
            f"with open({str(log)!r}, 'a', encoding='utf-8') as f:\n"
            f"    f.write(json.dumps({{'argv': sys.argv[1:], 'inp': inp}}) + '\\n')\n"
            f"if sys.argv[1] == 'claude':\n"
            f"    print(json.dumps({{'result': 'Alert title\\n\\nAlert body.', 'total_cost_usd': 0.02}}))\n"
            f"else:\n"
            f"    print('https://github.com/example/demo/issues/1')\n"
        )
    stub.write_text(claude_script, encoding="utf-8")
    stand = lambda who: shlex.join([Path(sys.executable).as_posix(), stub.as_posix(), who])  # noqa: E731
    env = {
        **os.environ,
        "FACTORY_HOME": str(home),
        "FACTORY_PROJECT": "demo",
        "GH_TOKEN": "stand-in",
        "FACTORY_CLAUDE": stand("claude"),
        "FACTORY_GH": stand("gh"),
        "PYTHONUTF8": "1",
    }
    return home, drop, jobs, log, env


def test_intake_waits_for_budget_lock_and_respects_concurrent_stage_reservation():
    with tempfile.TemporaryDirectory(prefix="i319-lock-") as d:
        tmp = Path(d)
        _, drop, jobs, log, env = setup_env(tmp, daily_budget=0.15)
        (drop / "alert.txt").write_text("high cpu on worker-1", encoding="utf-8")
        res_file = jobs / "reservations.json"
        with (jobs / "budget.lock").open("w") as held:
            proc.lock(held)
            p = subprocess.Popen(
                [sys.executable, str(BIN / "intake"), str(drop)],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            # While we hold budget.lock, intake must NOT have invoked claude yet.
            time.sleep(0.5)
            assert not log.exists(), "intake bypassed budget.lock and started claude while lock was held"
            # Simulate a concurrent factory run stage reserving $0.10 under budget.lock.
            res_file.write_text(json.dumps(
                {"stage-1": {"job": "001-x", "agent": "builder", "usd": 0.10, "at": time.time()}}
            ), encoding="utf-8")
        out, err = p.communicate(timeout=30)
        assert p.returncode == 1 and "daily budget" in err, (p.returncode, out, err)
        assert not log.exists(), "intake ran claude despite remaining daily budget ($0.05) < $0.10"


def test_intake_holds_reservation_during_summarise_and_settles_after():
    with tempfile.TemporaryDirectory(prefix="i319-settle-") as d:
        tmp = Path(d)
        jobs_dir = tmp / "home" / "work" / "demo" / "jobs"
        seen_res = tmp / "seen-reservations.json"
        claude_script = (
            f"import json, sys\n"
            f"from pathlib import Path\n"
            f"sys.stdin.read()\n"
            f"if sys.argv[1] == 'claude':\n"
            f"    res_path = Path({str(jobs_dir / 'reservations.json')!r})\n"
            f"    Path({str(seen_res)!r}).write_text(res_path.read_text(encoding='utf-8') if res_path.exists() else '{{}}', encoding='utf-8')\n"
            f"    print(json.dumps({{'result': 'Disk alert\\n\\nDetails.', 'total_cost_usd': 0.03}}))\n"
            f"else:\n"
            f"    print('https://github.com/example/demo/issues/2')\n"
        )
        _, drop, jobs, _, env = setup_env(tmp, daily_budget=0.15, claude_script=claude_script)
        (drop / "alert.txt").write_text("disk almost full", encoding="utf-8")
        res = subprocess.run([sys.executable, str(BIN / "intake"), str(drop)], env=env, capture_output=True, text=True)
        assert res.returncode == 0, res.stdout + res.stderr
        during = json.loads(seen_res.read_text(encoding="utf-8"))
        assert len(during) == 1, during
        entry = next(iter(during.values()))
        assert entry["job"] == "alert-intake" and entry["agent"] == "alert-intake" and entry["usd"] == 0.10, entry
        after = json.loads((jobs / "reservations.json").read_text(encoding="utf-8"))
        assert after == {}, f"reservation was not settled: {after}"
        usage = [json.loads(line) for line in (jobs / "alert-intake" / "usage.jsonl").read_text(encoding="utf-8").splitlines()]
        assert len(usage) == 1 and usage[0]["cost_usd"] == 0.03, usage


def test_failed_summarise_still_settles_reservation():
    with tempfile.TemporaryDirectory(prefix="i319-fail-") as d:
        tmp = Path(d)
        claude_script = (
            "import sys\n"
            "sys.stdin.read()\n"
            "sys.exit(2)\n"
        )
        _, drop, jobs, _, env = setup_env(tmp, daily_budget=0.20, claude_script=claude_script)
        (drop / "bad.txt").write_text("failing alert", encoding="utf-8")
        res = subprocess.run([sys.executable, str(BIN / "intake"), str(drop)], env=env, capture_output=True, text=True)
        assert res.returncode == 1, res.stdout + res.stderr
        after = json.loads((jobs / "reservations.json").read_text(encoding="utf-8"))
        assert after == {}, f"reservation leaked after failed summarise: {after}"
        usage = [json.loads(line) for line in (jobs / "alert-intake" / "usage.jsonl").read_text(encoding="utf-8").splitlines()]
        assert len(usage) == 1 and usage[0]["cost_usd"] == 0.10 and usage[0]["class"] == "failed", usage


def test_failed_record_retains_reservation_while_pre_invoke_error_releases_it():
    with tempfile.TemporaryDirectory(prefix="i319-rec-err-") as d:
        tmp = Path(d)
        usage_path = tmp / "home" / "work" / "demo" / "jobs" / "alert-intake" / "usage.jsonl"
        claude_script = (
            f"import json, sys\n"
            f"from pathlib import Path\n"
            f"sys.stdin.read()\n"
            f"Path({str(usage_path)!r}).mkdir(parents=True, exist_ok=True)\n"
            f"print(json.dumps({{'result': 'Alert\\n\\nBody.', 'total_cost_usd': 0.02}}))\n"
        )
        _, drop, jobs, _, env = setup_env(tmp, daily_budget=0.20, claude_script=claude_script)
        (drop / "a.txt").write_text("alert a", encoding="utf-8")
        res = subprocess.run([sys.executable, str(BIN / "intake"), str(drop)], env=env, capture_output=True, text=True)
        assert res.returncode != 0, (res.returncode, res.stdout, res.stderr)
        retained = json.loads((jobs / "reservations.json").read_text(encoding="utf-8"))
        assert len(retained) == 1, f"reservation must be retained when record() fails after model run: {retained}"

    with tempfile.TemporaryDirectory(prefix="i319-pre-err-") as d:
        tmp = Path(d)
        _, drop, jobs, _, env = setup_env(tmp, daily_budget=0.20)
        (drop / "b.txt").write_text("alert b", encoding="utf-8")
        env["FACTORY_CLAUDE"] = str(tmp / "missing-claude-binary")
        res = subprocess.run([sys.executable, str(BIN / "intake"), str(drop)], env=env, capture_output=True, text=True)
        assert res.returncode != 0, (res.returncode, res.stdout, res.stderr)
        after = json.loads((jobs / "reservations.json").read_text(encoding="utf-8"))
        assert after == {}, f"reservation must be released when claude failed before invocation: {after}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}", flush=True)
    print("all passed")
